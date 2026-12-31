import asyncio
import hmac
import os
import threading
import time
import secrets
from fastapi import Request, Response
import config
from modules.errors.errors import AuthError
from modules.database.core import is_db_available
from modules.utils import metrics as _metrics

_JWT_SECRET_ENV = os.environ.get('JWT_SECRET') or ''
# 会话密钥的兜底值不再只活在内存里：未配置 JWT_SECRET 时自动生成一次并落到
# `data/session_secret`，重启后读回同一份，登录态（含「保持登录」）才不会每次重启就失效。
# 写盘失败（如 Vercel 只读文件系统）才退回进程内随机值，此时会话本也只在实例存活期内有意义。
_SECRET_FILE_NAME = 'session_secret'
_secret_lock = threading.Lock()
_jwt_secret_cache = None
JWT_ALGORITHM = 'HS256'
JWT_EXPIRY_HOURS = int(os.environ.get('JWT_EXPIRY_HOURS', '24'))
SESSION_COOKIE_NAME = 'ink_session'
# 「保持登录」且设置天数为 0（永久）时给 Cookie 的寿命：浏览器自身会把它钳到上限
# （Chrome 为 400 天），真正「无限」由 JWT 不带 exp 保证
_FOREVER_COOKIE_SECONDS = 10 * 365 * 24 * 3600


def _secret_file_path():
    """会话密钥文件路径；数据库不可用（Vercel）时返回空串，不解析路径也不建目录"""
    from modules.database.core import db_path
    path = db_path()
    return os.path.join(os.path.dirname(path), _SECRET_FILE_NAME) if path else ''


def _jwt_secret():
    """会话签名密钥：环境变量优先，其次 data/session_secret（首次自动生成并落盘）"""
    global _jwt_secret_cache
    if _JWT_SECRET_ENV:
        return _JWT_SECRET_ENV
    if _jwt_secret_cache:
        return _jwt_secret_cache
    with _secret_lock:
        if _jwt_secret_cache:
            return _jwt_secret_cache
        path = _secret_file_path()
        if path:
            try:
                with open(path, 'r', encoding='utf-8') as fh:
                    saved = fh.read().strip()
                if saved:
                    _jwt_secret_cache = saved
                    return saved
            except OSError:
                pass
            try:
                generated = secrets.token_hex(32)
                try:
                    # O_EXCL + 0600：多进程同时首次启动时只有一个能创建，其余读它写好的
                    # 那份；各写各的会让另一边签发的会话全部解不开。Windows 会忽略权限位
                    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                except FileExistsError:
                    with open(path, 'r', encoding='utf-8') as fh:
                        saved = fh.read().strip()
                    if not saved:
                        raise OSError('会话密钥文件为空')
                    _jwt_secret_cache = saved
                    return saved
                try:
                    os.write(fd, generated.encode('utf-8'))
                finally:
                    os.close(fd)
                _jwt_secret_cache = generated
                return generated
            except OSError:
                pass
        _jwt_secret_cache = secrets.token_hex(32)
        return _jwt_secret_cache


def _remember_days():
    """「保持登录」的会话天数（面板可改）；0 = 永久。非法值按 30 天处理"""
    try:
        days = int(getattr(config, 'JWT_REMEMBER_DAYS', 30))
    except (TypeError, ValueError):
        days = 30
    return max(days, 0)


_auth_cache = None
_has_users_cache = None
_has_users_cache_ts = 0

# 下面几个缓存会被 worker 线程读写：查库那一步经 asyncio.to_thread 下放，
# 同一时刻可能有多个线程在补缓存，而 cachetools 的 Cache 本身不是线程安全的。
# RLock 是因为 _cached_get_* 会先取锁、内部再调同样取锁的 _get_auth_cache()。
_cache_lock = threading.RLock()


def _get_auth_cache():
    """鉴权缓存。AUTH_CACHE_TTL / AUTH_CACHE_MAXSIZE 是面板可改项，
    导入期烙进 TTLCache 会导致面板改完不生效，所以每次比对一次、变了就重建。"""
    global _auth_cache
    # TTLCache 延迟导入：鉴权缓存只在数据库可用时才用得上（Vercel 无库、走 EVKEY
    # 环境变量比对，从不建缓存），所以 Vercel 侧不装 cachetools 也跑得起来。
    from cachetools import TTLCache
    try:
        ttl = int(getattr(config, 'AUTH_CACHE_TTL', 60))
    except (TypeError, ValueError):
        ttl = 60
    try:
        maxsize = int(getattr(config, 'AUTH_CACHE_MAXSIZE', 100))
    except (TypeError, ValueError):
        maxsize = 100
    with _cache_lock:
        if _auth_cache is None or _auth_cache.ttl != ttl or _auth_cache.maxsize != maxsize:
            _auth_cache = TTLCache(maxsize=maxsize, ttl=ttl)
        return _auth_cache


def create_session_token(user_id, remember=False, epoch=0):
    # PyJWT 只在会话 Cookie 上用（本地/单实例才有面板登录），所以延迟到函数内导入：
    # Vercel 侧走 evkey 鉴权、从不发会话，把 import 放模块级会让它白装一个包
    # （app.py 的导入链会经过本模块，模块级导入即 ImportError）。
    import jwt
    now = int(time.time())
    payload = {
        'user_id': user_id,
        # 账号的会话代次：改密 / 管理员重置密码时自增，旧令牌的 se 对不上即失效。
        # 不带这个声明，JWT 一旦签发就无法吊销（保持登录 30 天甚至永久）。
        'se': int(epoch or 0),
        'iat': now,
    }
    days = _remember_days() if remember else 0
    if not remember:
        payload['exp'] = now + JWT_EXPIRY_HOURS * 3600
    elif days > 0:
        payload['exp'] = now + days * 86400
    # remember 且 days == 0：不写 exp 即「永久有效」，与设置里的 0 = 无限保持一致
    return jwt.encode(payload, _jwt_secret(), algorithm=JWT_ALGORITHM)


def decode_session_token(token):
    payload = decode_session_payload(token)
    return payload.get('user_id') if payload else None


def decode_session_payload(token):
    """校验签名与有效期，返回完整载荷；无效返回 None"""
    import jwt
    try:
        return jwt.decode(token, _jwt_secret(), algorithms=[JWT_ALGORITHM])
    except (jwt.ExpiredSignatureError, jwt.InvalidTokenError):
        return None


def session_user_from_token(token):
    """会话令牌 → 账号行（同步查库，调用方负责放线程）

    令牌有效还不够：账号必须仍存在且启用、且令牌里的会话代次与库里一致。
    改密 / 管理员重置密码会把代次 +1，此前签发的所有 Cookie 立即作废。
    """
    payload = decode_session_payload(token)
    if not payload:
        return None
    user_id = payload.get('user_id')
    if user_id is None:
        return None
    user = _cached_get_account(user_id)
    if user is None:
        return None
    if int(payload.get('se', 0) or 0) != int(user.get('session_epoch', 0) or 0):
        return None
    return user


def _is_local_peer(host):
    """直连对端是否回环/私网地址（本机 nginx / caddy 反代属于这种情况）"""
    try:
        import ipaddress
        ip = ipaddress.ip_address(str(host or '').strip('[]'))
        return ip.is_loopback or ip.is_private or ip.is_link_local
    except ValueError:
        return False


def is_https_request(request):
    """请求是否经由 HTTPS（直连或反向代理转发）。

    会话 Cookie 只在 HTTPS 下加 Secure：自托管 prod 常以 http://ip:5000 直连，
    带 Secure 的 Cookie 浏览器根本不会回传，登录后立刻又是未登录状态。

    代理头只在两种情况下采信：显式打开 TRUST_PROXY_HEADERS，或直连对端本身就是
    回环/私网（本机反代）。否则外部客户端可以伪造 X-Forwarded-Proto: https
    让服务端误发 Secure Cookie / HSTS。
    """
    host = getattr(getattr(request, 'client', None), 'host', '') or ''
    if bool(getattr(config, 'TRUST_PROXY_HEADERS', False)) or _is_local_peer(host):
        proto = request.headers.get('x-forwarded-proto')
        if proto:
            return proto.split(',')[0].strip().lower() == 'https'
    return request.url.scheme == 'https'


def session_cookie_max_age(remember=False):
    """会话 Cookie 的 Max-Age（秒）；None = 浏览器会话 Cookie（关闭浏览器即失效）

    不勾「保持登录」时不写 Max-Age：这正是复选框语义——保持登录才跨浏览器重启保留。
    勾选且天数为 0 时用一个足够大的值（浏览器会自行钳制），永久由 JWT 不写 exp 保证。
    """
    if not remember:
        return None
    days = _remember_days()
    return days * 86400 if days > 0 else _FOREVER_COOKIE_SECONDS


def set_session_cookie(response: Response, token: str, secure=False, remember=False):
    kwargs = dict(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=secure,
        samesite='lax',
        path='/',
    )
    max_age = session_cookie_max_age(remember)
    if max_age is not None:
        kwargs['max_age'] = max_age
    response.set_cookie(**kwargs)


def clear_session_cookie(response: Response):
    response.delete_cookie(SESSION_COOKIE_NAME, path='/')


def _dev_user():
    """dev 模式下使用的默认用户对象（id=1 即内置管理组的兜底主管理员）"""
    return {
        'id': 1,
        'name': 'dev',
        'group_id': 1,
        'group_name': 'admin',
        'group_category': 'admin',
        'group_builtin': 1,
        'enabled': 1,
    }


async def check_auth(request: Request):
    """
    鉴权流程:
    1. 尝试验证 Session Cookie (admin 登录态) —— 只对控制台路径 /admin 生效
    2. dev 模式: 注入默认 dev 用户, 跳过鉴权
    3. 白名单路径免鉴权
    4. evkey 校验 (数据库用户 > 环境变量)
    """
    path = request.url.path

    # 会话 Cookie 只代表「控制台登录态」，只对 /admin 与 /account（个人中心）这两处
    # 控制台页面与接口生效。
    # 内容面（/random/views、插件视图 /<插件>/view/<种类> 等）一律凭 evkey —— 否则任何
    # 能在 /login 登录的账号（含普通用户组）只要会话没过期，就能不凭 evkey 直接拉内容。
    console_scope = (path == '/admin' or path.startswith('/admin/')
                     or path == '/account' or path.startswith('/account/'))
    session_token = request.cookies.get(SESSION_COOKIE_NAME) if console_scope else None
    if session_token and is_db_available():
        try:
            user = await asyncio.to_thread(session_user_from_token, session_token)
            if user is not None:
                request.state.user = user
                request.state.user_group_id = user['group_id']
                request.state.user_group_name = user['group_name']
                request.state.auth_source = 'session'
                return
        except Exception:
            pass

    if not config.AUTH_ENABLE:
        if not hasattr(request.state, 'user') or request.state.user is None:
            request.state.user = _dev_user()
        request.state.user_group_id = request.state.user.get('group_id', 1)
        request.state.user_group_name = request.state.user.get('group_name', 'admin')
        request.state.auth_source = 'dev'
        return

    for prefix in config.AUTH_WHITELIST:
        # 白名单按「路径段」匹配：`/admin` 只放行 `/admin` 与 `/admin/...`，不能连带放行
        # `/adminxyz` 这类只是字符串前缀相同的路径（插件可注册任意首段路径）。
        # '/' 只做精确匹配，否则会放行所有路径。
        if path == prefix or (prefix != '/' and path.startswith(prefix + '/')):
            return

    # 请求头优先，URL 查询参数兜底：老客户端、浏览器地址栏和部分固件仍直接拼
    # `?evkey=...`，禁掉会让它们全部 401。两处同时出现时以请求头为准，行为不随
    # 参数顺序变化。
    evkey = request.headers.get('evkey') or request.query_params.get('evkey')
    if not evkey:
        raise AuthError('api.err_evkey_missing')

    try:
        # Vercel 模式无数据库，直接跳过用户表查询，回落到 EVKEY 环境变量比对。
        # 查库是同步 SQLite（单连接 + 全局锁），一律下放到 worker 线程：鉴权中间件在
        # 事件循环里跑，直接调用会把所有并发请求一起卡住。
        if is_db_available() and await asyncio.to_thread(_cached_has_users):
            user = await asyncio.to_thread(_cached_get_user, evkey)
            if user is None:
                # 降级后被锁定的 evkey：明确返回「已锁定」，不要混成普通无效 key
                from modules.database.accounts import is_evkey_locked
                if await asyncio.to_thread(is_evkey_locked, evkey):
                    raise AuthError('api.err_evkey_locked')
                raise AuthError('api.err_evkey_invalid')
            request.state.user = user
            request.state.user_group_id = user['group_id']
            request.state.user_group_name = user['group_name']
            request.state.auth_source = 'evkey'
            return
    except AuthError:
        raise
    except Exception:
        pass

    env_key = os.environ.get('EVKEY')
    if not env_key:
        raise AuthError('api.err_evkey_unset')
    # 定长比较：`!=` 会在第一个不同字符处短路，逐字节泄露密钥前缀信息。
    # 先编成 bytes：compare_digest 对含非 ASCII 的 str 会抛 TypeError，而请求头/查询
    # 参数的值是调用方可控的，直接比会把一次非法输入变成 500。
    if not hmac.compare_digest(evkey.encode('utf-8'), env_key.encode('utf-8')):
        raise AuthError('api.err_evkey_invalid')
    # 环境变量 EVKEY 同样算 evkey 来源（没有账号身份，account_id 记 NULL）
    request.state.auth_source = 'evkey'


def _cached_has_users():
    global _has_users_cache, _has_users_cache_ts
    with _cache_lock:
        now = time.time()
        if _has_users_cache is not None and now - _has_users_cache_ts < 60:
            return _has_users_cache
    from modules.database.accounts import has_accounts
    result = has_accounts()
    with _cache_lock:
        _has_users_cache = result
        _has_users_cache_ts = now
    return result


def _cached_get_user(evkey):
    # 计数器在锁外累加：_cache_lock 与 metrics 自身的锁若互相嵌套，会多出一组
    # 需要维护的加锁顺序（缓存里存 None 表示「查过、不存在」，因此不能用 get 的默认值）
    cache = _get_auth_cache()
    with _cache_lock:
        found = evkey in cache
        user = cache[evkey] if found else None
    if found:
        _metrics.incr('auth_cache_hits')
        return user
    _metrics.incr('auth_cache_misses')
    from modules.database.accounts import get_account_by_evkey
    user = get_account_by_evkey(evkey)
    with _cache_lock:
        cache[evkey] = user
    return user


def _cached_get_account(user_id):
    """按账号 id 取用户（面板 Session 鉴权用），与 evkey 分支共用同一个缓存。

    key 加 `user:` 前缀与 evkey（32 位十六进制）区分开，避免命名空间相撞。
    账号被禁用/改密时由 invalidate_auth_cache() 清掉，旧会话立即失效。
    """
    cache = _get_auth_cache()
    key = f'user:{user_id}'
    with _cache_lock:
        found = key in cache
        user = cache[key] if found else None
    if found:
        _metrics.incr('auth_cache_hits')
        return user
    _metrics.incr('auth_cache_misses')
    from modules.database.accounts import get_account_by_id
    user = get_account_by_id(user_id)
    with _cache_lock:
        cache[key] = user
    return user


def auth_cache_stats():
    """鉴权缓存的条目 / 上限 / 命中情况（/metrics 用）。

    命中率骤降即「容量小于在线设备数」的信号：每个请求都在回落到查库（过全局数据库锁），
    面板上把 AUTH_CACHE_MAXSIZE 调大即可。
    """
    cache = _get_auth_cache()
    with _cache_lock:
        entries, maxsize, ttl = len(cache), cache.maxsize, cache.ttl
    return {
        'entries': entries,
        'maxsize': maxsize,
        'ttl': ttl,
        'hits': _metrics.counter('auth_cache_hits'),
        'misses': _metrics.counter('auth_cache_misses'),
    }


def invalidate_auth_cache(evkey=None):
    cache = _get_auth_cache()
    global _has_users_cache, _has_users_cache_ts
    with _cache_lock:
        if evkey:
            cache.pop(evkey, None)
        else:
            cache.clear()
        _has_users_cache = None
        _has_users_cache_ts = 0
    # 多实例：只清本进程的话，别的实例会继续按旧结果放行（改密/禁用账号后仍能用）
    from modules.shared import events
    events.notify(events.AUTH)