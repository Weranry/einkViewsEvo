import asyncio
import secrets
import threading
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from modules.admin.common import _body, _client_ip, is_super_admin
from modules.i18n.registry import t_req
from modules.auth.auth import (
    create_session_token, set_session_cookie, clear_session_cookie,
    is_https_request,
)
from modules.errors.errors import error_response

router = APIRouter()

# 自助激活核销失败的原因文案。必须逐条分开：把「你用过了」笼统说成「无效」，
# 用户只会以为码坏了去反复试；更不能再返回成功。
_CODE_ERRORS = {
    'used': 'account.code_used',
    'exhausted': 'account.code_exhausted',
    'expired': 'account.code_expired',
    'disabled': 'account.code_disabled',
    'invalid': 'account.code_invalid',
}

_LOGIN_METHOD_SPECS = (
    ('name', 'LOGIN_BY_NAME', 'login_by_name'),
    ('uid', 'LOGIN_BY_UID', 'login_by_uid'),
    ('email', 'LOGIN_BY_EMAIL', 'login_by_email'),
)


def _login_methods_for(user):
    """管理员总开关过滤后的个人登录方式列表：关闭的全局通道直接隐藏。"""
    import config
    out = []
    for key, flag, col in _LOGIN_METHOD_SPECS:
        if not getattr(config, flag, True):
            continue
        out.append({'key': key, 'enabled': bool(user.get(col, 1))})
    return out

# ---- Auth ----

@router.post('/api/auth/login')
async def auth_login(request: Request):
    body = await _body(request)
    if body is None: return error_response(t_req(request, 'msg.bad_json'), 400)
    username = body.get('username', '').strip()
    password = body.get('password', '')
    if not username: return error_response(t_req(request, 'login.need_username'), 400)
    if not password: return error_response(t_req(request, 'login.need_password'), 400)

    # 凭据通道按输入形态分派：纯数字 → UID，含 @ → 邮箱，其余 → 账号名。
    # 对应开关在「设置 → 访问 → 登录凭据」；关掉的通道直接按凭据错误处理：
    # 校验密码前就返回，不泄露账号是否存在，也不计入防撞库。
    from modules.database.accounts import verify_account_login, is_numeric_identifier
    channel = 'uid' if is_numeric_identifier(username) else ('email' if '@' in username else 'name')
    import config
    channel_flag = {'name': 'LOGIN_BY_NAME', 'uid': 'LOGIN_BY_UID', 'email': 'LOGIN_BY_EMAIL'}[channel]
    if not getattr(config, channel_flag, True):
        return error_response(t_req(request, 'login.bad_credentials'), 401)

    # 防撞库：账号与来源 IP 两个维度分别计数，校验密码前先看是否还在锁定期。
    # 账号名统一小写后再入键：名字本身不区分大小写，`Admin` 与 `admin` 是同一个账号，
    # 不折叠的话换一下大小写就能把锁定计数清零。
    from modules.utils import login_guard
    guard_keys = [f'user:{username.lower()}', f'ip:{_client_ip(request)}']
    locked = await login_guard.check(guard_keys)
    if locked:
        return error_response(
            t_req(request, 'login.locked', locked=locked), 429, headers={'Retry-After': str(locked)}
        )

    # 密码校验是同步 pbkdf2（10 万轮，本机约 35ms）：直接在协程里跑会把所有并发请求
    # 一起卡住，必须下放 worker 线程（与 auth.py 查库同一条理由）
    acct = await asyncio.to_thread(verify_account_login, username, password, channel)
    if not acct:
        await login_guard.record_failure(guard_keys)
        return error_response(t_req(request, 'login.bad_credentials'), 401)
    await login_guard.record_success(guard_keys)
    # 「保持登录」勾选与否决定会话寿命：不勾 = 浏览器会话 Cookie（24 小时 JWT 上限）；
    # 勾选 = 按面板设置的 JWT_REMEMBER_DAYS 持久化，0 表示永久
    remember = bool(body.get('remember'))
    token = create_session_token(acct['id'], remember=remember, epoch=acct.get('session_epoch') or 0)
    from modules.database.groups import is_admin_user
    is_admin = is_admin_user(acct)
    resp = JSONResponse({'success': True, 'is_admin': is_admin, 'account_name': acct['name'], 'group_name': acct['group_name'], 'must_change_password': bool(acct.get('must_change_password', 0))})
    set_session_cookie(resp, token, secure=is_https_request(request), remember=remember)
    return resp

@router.post('/api/auth/register')
async def auth_register(request: Request):
    import config
    # 总开关：关闭后全站禁止注册（首页/登录页入口、注册页、本接口三处一起拦）
    if not getattr(config, 'REGISTRATION_ENABLED', True):
        return error_response(t_req(request, 'register.disabled'), 403)
    # 注册是公开写入口，而 /admin 前缀在全局限流白名单里（面板接口不做 evkey 限流）。
    # 这里按来源 IP 单独限频，避免被批量刷账号（即使落进待审核，也会占库与通知资源）。
    if not _allow_ip(_client_ip(request), 'register', 10, 3600):
        return error_response(t_req(request, 'register.too_many'), 429)
    body = await _body(request)
    if body is None: return error_response(t_req(request, 'msg.bad_json'), 400)
    username = body.get('username', '').strip()
    password = body.get('password', '')
    email = (body.get('email') or '').strip()
    code = (body.get('code') or '').strip()
    if not username: return error_response(t_req(request, 'login.need_username'), 400)
    if not email or '@' not in email: return error_response(t_req(request, 'user.need_valid_email'), 400)
    if not password or len(password) < 6: return error_response(t_req(request, 'auth.pw_short'), 400)
    from modules.database.accounts import (
        create_account, account_name_exists, account_email_exists, is_valid_account_name)
    from modules.database.groups import ensure_register_group, group_is_admin_category
    # 账号名规则：英文字母开头，之后只能跟英文字母或数字（见 accounts.is_valid_account_name）
    if not is_valid_account_name(username):
        return error_response(t_req(request, 'register.name_invalid'), 400)
    if account_name_exists(username):
        return error_response(t_req(request, 'register.name_taken'), 409)
    # 一个邮箱只能绑定一个账号：注册 / 管理员建号 / 管理员改邮箱三处同一口径
    if await asyncio.to_thread(account_email_exists, email):
        return error_response(t_req(request, 'user.email_taken'), 409)

    from modules.database.activations import redeem, refund, expiry_after, purge_if_exhausted
    expires_on, fallback_group_id, code_id = '', 0, 0
    if code:
        # 有激活码：落组、账号有效期、到期回落组全部以该码为准
        row = redeem(code)
        if row is None:
            return error_response(t_req(request, 'register.bad_code'), 400)
        if group_is_admin_category(int(row['group_id'])):
            # 用管理组的码注册等于当场拿到全部管理权限，与自助激活同一条硬约束
            refund(code)
            return error_response(t_req(request, 'register.code_admin_forbidden'), 400)
        code_id = int(row['id'])
        group_id = row['group_id']
        days = int(row.get('duration_days') or 0)
        if days > 0:
            expires_on = expiry_after(days)
        fallback_group_id = int(row.get('fallback_group_id') or 0)
    else:
        # 落组必须现取现建：用户组可被删除，写死 id/组名缺失时会让注册撞 FOREIGN KEY constraint failed
        group_id = ensure_register_group()
    if not group_id:
        return error_response(t_req(request, 'register.group_create_failed'), 400)
    # 「允许自助注册」关闭时，未用激活码的新账号进入待审核：以禁用状态落库，
    # 管理员在「用户 → 账号」启用（= 审核通过）后才能登录。激活码是管理员发放的，
    # 视为已授权，直接启用，不进入待审核。
    pending = not getattr(config, 'EVKEY_REGISTRATION_ENABLED', True) and not code
    try:
        # 建号要算一次 pbkdf2，同样下放线程，别让注册把事件循环占住
        aid = await asyncio.to_thread(
            create_account, username, password, group_id, '', expires_on,
            fallback_group_id, email, 1 if pending else 0)
    except Exception as e:
        # 建号失败要把激活码名额还回去，否则用户白扣一次
        if code:
            refund(code)
        return error_response(str(e), 400)
    if code_id:
        # 用完即销毁：有限次的码在最后一次核销后立即从面板消失，不留历史
        purge_if_exhausted(code_id)
        # 权限记录：新账号的会员属性完全来自这张码（old 为空快照）
        from modules.database.membership import get_membership, log_change
        log_change(aid, 'activate', None, get_membership(aid), '注册时使用激活码开通', '')
    # 待审核账号：发一封「申请已收到」，并把提示语换成「结果会通过邮件告知」。
    # 邮件开关关闭时保持原来的提示，不承诺发信。
    mail_review = False
    if pending:
        from modules.mail.settings import feature_enabled
        mail_review = await asyncio.to_thread(
            feature_enabled, 'MAIL_FEATURE_REGISTER_REVIEW')
        if mail_review:
            from modules.mail.service import notify_registration_pending
            await asyncio.to_thread(
                notify_registration_pending,
                {'id': aid, 'name': username, 'email': email})
    msg_key = ('register.pending_mail' if mail_review else 'register.pending') if pending \
        else 'register.done'
    return JSONResponse({
        'success': True,
        'id': aid,
        'pending_review': bool(pending),
        'message': t_req(request, msg_key),
    })

@router.post('/api/auth/reset-request')
async def auth_reset_request(request: Request):
    """忘记密码：提交申请，由管理员核实后发放一次性临时密码。

    只填绑定邮箱（邮箱全局唯一，一条邮箱对应一个账号），因此不再需要账号名。
    这里不再接受新口令：只证明「申请人能收到该邮箱」不足以在无人核实的情况下直接接管账号。
    因此只登记待审批申请，真正的新口令由管理员在面板里批准时随机生成，见
    modules/database/password_resets.py。

    响应刻意统一为成功：无论邮箱是否已注册、是否处于限流锁定，
    调用方都得到同一句话，避免把这里变成「查某个邮箱是否注册过」的探测接口。
    失败仍计入防撞库（独立 resetreq 维度），否则邮箱可以拿来慢慢试。
    """
    body = await _body(request)
    if body is None: return error_response(t_req(request, 'msg.bad_json'), 400)
    email = (body.get('email') or '').strip()
    if not email or '@' not in email:
        return error_response(t_req(request, 'reset.need_registered_email'), 400)

    ok_message = JSONResponse({'success': True, 'message': t_req(request, 'reset.requested')})
    from modules.utils import login_guard
    guard_keys = [f'resetreq:{email.lower()}', f'ip:{_client_ip(request)}']
    if await login_guard.check(guard_keys):
        # 锁定期间静默丢弃：不建申请，也不告诉调用方「你被限流了」
        return ok_message

    from modules.database.accounts import get_account_by_email
    # 查库是同步 IO，照 login 的做法下放线程
    acct = await asyncio.to_thread(get_account_by_email, email)
    if not acct:
        await login_guard.record_failure(guard_keys)
        return ok_message
    # 匹配成功同时清掉账号与来源 IP 两个维度的计数（与 login 成功后同一口径）
    await login_guard.record_success(guard_keys)
    from modules.database.password_resets import create_request
    await asyncio.to_thread(create_request, acct['id'])
    # 顺手解掉登录维度的锁定：能证明是本人，就不该再被旧的失败计数挡在门外
    await login_guard.record_success([f'user:{(acct.get("name") or "").lower()}'])
    return ok_message

# ---- 邮件自助找回：验证码 ----

_RESET_PURPOSE = 'reset_password'
# 简单的按 IP 频次限制：邮件轰炸的主要入口是「换不同邮箱反复触发」，
# 邮箱维度的冷却挡不住，所以再加一层进程内计数。多实例各自计数，够用且零依赖。
_ip_hits = {}
_ip_lock = threading.Lock()


def _allow_ip(ip, bucket, limit, window_seconds):
    now = time.time()
    key = (bucket, ip or '')
    with _ip_lock:
        hits = [t for t in _ip_hits.get(key, []) if now - t < window_seconds]
        if len(hits) >= limit:
            _ip_hits[key] = hits
            return False
        hits.append(now)
        _ip_hits[key] = hits
        # 顺手清掉过老的键，避免长时间运行后字典只增不减
        if len(_ip_hits) > 2000:
            for k in [k for k, v in _ip_hits.items() if not v or now - v[-1] > 3600]:
                _ip_hits.pop(k, None)
    return True


def _recent_utc(value, seconds):
    """库里的 UTC 字符串是否在最近 N 秒内。"""
    if not value:
        return False
    import datetime
    try:
        stamp = datetime.datetime.strptime(str(value), '%Y-%m-%d %H:%M:%S')
    except ValueError:
        return False
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    return now - stamp < datetime.timedelta(seconds=max(1, int(seconds)))


@router.get('/api/auth/mail-options')
async def auth_mail_options():
    """找回页据此决定显示「验证码自助」还是「管理员审批」表单。"""
    from modules.mail.settings import feature_enabled
    return JSONResponse({
        'reset_code': await asyncio.to_thread(feature_enabled, 'MAIL_FEATURE_RESET_CODE'),
    })


@router.post('/api/auth/reset-code/request')
async def auth_reset_code_request(request: Request):
    """发送找回密码验证码（只填绑定邮箱）。响应统一，不暴露邮箱是否注册过。"""
    body = await _body(request)
    if not isinstance(body, dict):
        return error_response(t_req(request, 'msg.bad_json'), 400)
    email = (body.get('email') or '').strip()
    if not email or '@' not in email:
        return error_response(t_req(request, 'reset.need_registered_email'), 400)
    ok_message = JSONResponse({'success': True, 'message': t_req(request, 'reset.code_requested')})

    from modules.mail.settings import feature_enabled, get_settings
    if not await asyncio.to_thread(feature_enabled, 'MAIL_FEATURE_RESET_CODE'):
        return ok_message
    if not _allow_ip(_client_ip(request), 'reset-code', 20, 3600):
        return ok_message

    from modules.database.accounts import get_account_by_email
    acct = await asyncio.to_thread(get_account_by_email, email)
    if not acct:
        return ok_message

    from modules.mail import store
    settings = get_settings()
    try:
        cooldown = int(settings.get('MAIL_RESET_CODE_COOLDOWN_SECONDS') or 60)
    except (TypeError, ValueError):
        cooldown = 60
    last = await asyncio.to_thread(store.last_code_at, acct['id'], _RESET_PURPOSE)
    if _recent_utc(last, cooldown):
        return ok_message
    if await asyncio.to_thread(store.count_recent_codes, acct['id'], _RESET_PURPOSE, 24) >= 10:
        return ok_message

    try:
        ttl = int(settings.get('MAIL_RESET_CODE_TTL_MINUTES') or 10)
    except (TypeError, ValueError):
        ttl = 10
    code = f'{secrets.randbelow(1000000):06d}'
    await asyncio.to_thread(
        store.create_code, acct['id'], acct.get('email'), _RESET_PURPOSE,
        store.hash_code(code), store.expiry_str(ttl), _client_ip(request))
    from modules.mail.service import notify_reset_code
    await asyncio.to_thread(notify_reset_code, acct, code, ttl)
    return ok_message


@router.post('/api/auth/reset-code/confirm')
async def auth_reset_code_confirm(request: Request):
    """邮箱 + 验证码 + 新密码：邮箱唯一，直接按邮箱定位账号，验证码与账号绑定。"""
    body = await _body(request)
    if not isinstance(body, dict):
        return error_response(t_req(request, 'msg.bad_json'), 400)
    email = (body.get('email') or '').strip()
    code = (body.get('code') or '').strip()
    password = body.get('password') or ''
    if not email or '@' not in email:
        return error_response(t_req(request, 'reset.need_registered_email'), 400)
    if not code:
        return error_response(t_req(request, 'reset.need_code'), 400)
    if len(password) < 6:
        return error_response(t_req(request, 'auth.pw_short'), 400)

    from modules.database.accounts import get_account_by_email, set_account_password
    from modules.mail import store
    from modules.mail.settings import get_settings

    acct = await asyncio.to_thread(get_account_by_email, email)
    if not acct:
        return error_response(t_req(request, 'reset.code_invalid'), 400)
    row = await asyncio.to_thread(store.latest_code, acct['id'], _RESET_PURPOSE)
    if not row:
        return error_response(t_req(request, 'reset.code_invalid'), 400)
    if row.get('expires_at') and row['expires_at'] <= store.utc_now_str():
        await asyncio.to_thread(store.consume_code, row['id'])
        return error_response(t_req(request, 'reset.code_expired'), 400)
    try:
        max_attempts = int(get_settings().get('MAIL_RESET_CODE_MAX_ATTEMPTS') or 5)
    except (TypeError, ValueError):
        max_attempts = 5
    if int(row.get('attempts') or 0) >= max_attempts:
        await asyncio.to_thread(store.consume_code, row['id'])
        return error_response(t_req(request, 'reset.code_invalid'), 400)
    if not store.verify_code_hash(code, row.get('code_hash')):
        await asyncio.to_thread(store.increment_code_attempts, row['id'])
        return error_response(t_req(request, 'reset.code_invalid'), 400)
    if not await asyncio.to_thread(store.consume_code, row['id']):
        return error_response(t_req(request, 'reset.code_invalid'), 400)

    await asyncio.to_thread(set_account_password, acct['id'], password)
    try:
        from modules.database.password_resets import cancel_pending_for_account
        await asyncio.to_thread(cancel_pending_for_account, acct['id'])
    except Exception:
        pass
    from modules.auth.auth import invalidate_auth_cache
    invalidate_auth_cache()
    return JSONResponse({'success': True, 'message': t_req(request, 'account.pw_updated')})


@router.post('/api/auth/logout')
async def auth_logout():
    resp = JSONResponse({'success': True})
    clear_session_cookie(resp)
    return resp

@router.post('/api/auth/change-password')
async def auth_change_password(request: Request):
    user = getattr(request.state, 'user', None)
    if not user: return error_response(t_req(request, 'msg.need_login'), 401)
    body = await _body(request)
    if body is None: return error_response(t_req(request, 'msg.bad_json'), 400)
    new_password = body.get('password', '')
    if not new_password or len(new_password) < 6:
        return error_response(t_req(request, 'auth.pw_short'), 400)

    # 已经是本人登录态，仍然要求旧密码：会话可能被 XSS/共享设备拿去，改密是接管账号的
    # 最后一步，不该只凭一个 Cookie 就能完成。首次强制改密（内置账号还是初始口令）除外，
    # 那条链路刚用初始口令登录过，再要求一遍旧密码只是多余摩擦。
    if not user.get('must_change_password'):
        old_password = body.get('old_password', '')
        if not old_password:
            return error_response(t_req(request, 'chpass.need_old'), 400)
        from modules.database.accounts import verify_account_password
        # pbkdf2 是同步计算，照登录/改密的做法下放线程
        ok = await asyncio.to_thread(verify_account_password, user['id'], old_password)
        if not ok:
            return error_response(t_req(request, 'chpass.old_mismatch'), 400)

    from modules.database.accounts import set_account_password, is_setup_required
    from modules.auth.auth import invalidate_auth_cache, create_session_token, set_session_cookie, is_https_request
    # 与新密码的 pbkdf2 同理：下放线程，避免改密请求卡住其它并发请求
    new_epoch = await asyncio.to_thread(set_account_password, user['id'], new_password)
    # 初始化门禁：内置管理账号改掉公开初始口令后当场解除，无需重启（见 app_core 的 setup 门禁）。
    # 重新判定而不是直接置 False——改密的可能是普通用户，此时门禁应当照旧。
    try:
        request.app.state.setup_required = await asyncio.to_thread(is_setup_required)
    except Exception:
        pass
    # 改密后立即失效缓存，否则旧缓存里的账号信息会继续沿用到期
    invalidate_auth_cache()
    resp = JSONResponse({'success': True, 'message': t_req(request, 'account.pw_updated')})
    # 会话代次已 +1，手上这张旧 Cookie 也随之失效。给当前设备补签一张新令牌，
    # 否则刚改完密码就被踢回登录页（强制改密链路尤其明显）。
    set_session_cookie(resp, create_session_token(user['id'], remember=False, epoch=new_epoch),
                       secure=is_https_request(request), remember=False)
    return resp

@router.get('/api/auth/me')
async def admin_me(request: Request):
    user = getattr(request.state, 'user', None)
    if user is None: return JSONResponse({'authenticated': False})

    from modules.database.groups import is_admin_user
    group = {}
    plugins = []
    routes = []
    # 设备名额与已绑定台数：「我的」页额度区要展示「设备数 / 上限」。口径直接问 device store
    # （管理组折算成不限、按 account_id 计数），不另算一套，免得与限额判定对不上
    from modules.device import store as device_store
    device_count = device_store.count_devices_for_account(user['id'])
    # 会员信息（激活码开通）：到期日 + 到期后转入的用户组名，个人控制台要展示
    membership = {
        'group_name': user.get('group_name') or '',
        'expires_on': user.get('expires_on') or '',
        'fallback_group_id': int(user.get('fallback_group_id') or 0),
        'fallback_group_name': '',
    }
    try:
        from modules.database.groups import get_group, get_group_permissions, is_admin_category
        g = get_group(user['group_id'])
        if g:
            membership['group_name'] = g['name']
            # 管理组的两项限额在服务端被折算成「不限」（evkey 走 group_max_evkeys、
            # 并发走 app_core 的信号量），这里必须报同一份口径：库里存的值对它已不生效，
            # 照原值显示会让管理员以为自己被卡住了。evkey 用 -1、并发用 0 表示不限
            admin_grp = is_admin_category(g.get('category'))
            group = {
                'name': g['name'],
                'description': g.get('description') or '',
                'max_evkeys': -1 if admin_grp else int(g.get('max_evkeys') or 0),
                'max_concurrent_renders': 0 if admin_grp else int(g.get('max_concurrent_renders') or 0),
                'rate_limit_per_minute': int(g.get('rate_limit_per_minute') or 0),
                'quota_limit': int(g.get('quota_limit') or 0),
                'quota_period': g.get('quota_period') or 'day',
                'max_devices': device_store.group_max_devices(user['group_id']),
            }
        perms = get_group_permissions(user['group_id'])
        # 未显式配置 = 默认允许；显式配置为 False 才是禁用
        for p in getattr(request.app.state, 'plugin_result', {}).get('plugins', []):
            name = p['name']
            plugins.append({'name': name, 'enabled': perms['plugins'].get(name, True)})
        for path in sorted(perms['routes']):
            routes.append({'path': path, 'enabled': perms['routes'][path]})
        if membership['fallback_group_id']:
            fb = get_group(membership['fallback_group_id'])
            if fb:
                membership['fallback_group_name'] = fb['name']
    except Exception:
        pass

    return JSONResponse({
        'authenticated': True,
        'is_admin': is_admin_user(user),
        # 系统主管理员 = 内置管理组的兜底账号：面板据此隐藏恢复备份 / 恢复出厂等
        # 整库级入口；真正的拦截在后端，前端只是不摆出按下去必然 403 的按钮
        'is_super': is_super_admin(request),
        'user': {
            'id': user['id'], 'uid': user.get('uid'), 'name': user.get('name', ''),
            'group_id': user['group_id'], 'group_name': user['group_name'],
            'description': user.get('description', ''),
        },
        'group': group,
        'device_count': device_count,
        'membership': membership,
        'login_methods': _login_methods_for(user),
        'permissions': {'plugins': plugins, 'routes': routes},
    })

# ---- User self-service ----

@router.get('/api/my/login-methods')
async def my_login_methods(request: Request):
    """当前账号可用的登录凭据及自己的开关（管理员关闭的通道不返回）。"""
    user = getattr(request.state, 'user', None)
    if not user:
        return error_response(t_req(request, 'msg.need_login'), 401)
    return JSONResponse({'success': True, 'methods': _login_methods_for(user)})


@router.put('/api/my/login-methods')
async def my_update_login_methods(request: Request):
    """单独开关自己的登录凭据；不能开启管理员已关闭的通道，且至少保留一种。"""
    user = getattr(request.state, 'user', None)
    if not user:
        return error_response(t_req(request, 'msg.need_login'), 401)
    body = await _body(request)
    if body is None:
        return error_response(t_req(request, 'msg.bad_json'), 400)

    current = {m['key']: m['enabled'] for m in _login_methods_for(user)}
    updates = {}
    for key, value in body.items():
        if key not in ('name', 'uid', 'email'):
            return error_response(t_req(request, 'msg.bad_json'), 400)
        if key not in current:
            return error_response(t_req(request, 'account.login_method_unavailable'), 400)
        if not isinstance(value, bool):
            return error_response(t_req(request, 'msg.bad_json'), 400)
        updates[key] = value
    if not updates:
        return error_response(t_req(request, 'msg.bad_json'), 400)

    merged = dict(current)
    merged.update(updates)
    if not any(merged.values()):
        return error_response(t_req(request, 'account.login_method_keep_one'), 400)

    from modules.database.accounts import set_account_login_methods, get_account_by_id
    # 数据库里保留管理员关闭通道的用户原偏好：全局重新打开时按原设置恢复
    await asyncio.to_thread(set_account_login_methods, user['id'], updates)
    from modules.auth.auth import invalidate_auth_cache
    invalidate_auth_cache()
    fresh = await asyncio.to_thread(get_account_by_id, user['id']) or user
    return JSONResponse({
        'success': True,
        'methods': _login_methods_for(fresh),
        'message': t_req(request, 'account.login_methods_saved'),
    })


@router.post('/api/my/activation')
async def my_redeem_activation(request: Request):
    """注册后自助输入激活码（相当于开通/续期会员）。

    与注册时的核销共用同一套语义与原子核销：落组、到期日、到期回落组全部以码为准。
    """
    user = getattr(request.state, 'user', None)
    if not user: return error_response(t_req(request, 'msg.need_login'), 401)
    body = await _body(request)
    if body is None: return error_response(t_req(request, 'msg.bad_json'), 400)
    code = (body.get('code') or '').strip()
    if not code: return error_response(t_req(request, 'account.need_code'), 400)

    from modules.database.groups import get_group, group_is_admin_category, is_admin_user
    # 管理员账号已经是最高权限，再核销只会把自己踢出管理组
    if is_admin_user(user):
        return error_response(t_req(request, 'account.admin_no_code'), 400)

    from modules.database.activations import (
        redeem_for_account, refund, expiry_after, extend_expiry, purge_if_exhausted,
    )
    # 按账号去重且区分失败原因：同账号重复用同一张码要说「已用过」，
    # 而不是笼统的「无效」——更不能再提示一次激活成功
    row, reason = redeem_for_account(code, user['id'])
    if row is None:
        return error_response(t_req(request, _CODE_ERRORS.get(reason, 'account.code_invalid')), 400)
    group_id = int(row['group_id'])
    if group_is_admin_category(group_id):
        # 自助激活不允许进管理组：那等于把管理权限交给任何拿到码的人
        refund(code, user['id'])
        return error_response(t_req(request, 'account.code_self_forbidden'), 400)
    if not get_group(group_id):
        refund(code, user['id'])
        return error_response(t_req(request, 'account.code_group_missing'), 400)

    days = int(row.get('duration_days') or 0)
    fallback_group_id = int(row.get('fallback_group_id') or 0)
    if int(row.get('allow_repeat') or 0):
        # 允许反复激活的码：续期语义，在现有到期日上叠加，未用完的天数不丢
        expires_on = extend_expiry(user.get('expires_on'), days)
    else:
        expires_on = expiry_after(days) if days > 0 else ''
    old_group_id = user['group_id']
    from modules.database.membership import get_membership, log_change
    before_membership = get_membership(user['id'])
    try:
        from modules.database.accounts import set_account_membership
        set_account_membership(user['id'], group_id, expires_on, fallback_group_id)
    except Exception as e:
        refund(code, user['id'])
        return error_response(str(e), 400)

    # 用完即销毁：有限次的码在最后一次核销后立即从面板消失，不留历史
    purge_if_exhausted(int(row['id']))

    # 权限记录：激活 = 用户自己的权限变动，也要能在他自己的「权限记录」里看到
    log_change(user['id'], 'activate', before_membership, get_membership(user['id']),
               '激活码自助开通', user.get('name', ''))

    # 用户组变了：鉴权缓存与并发信号量都要立即失效，否则 60 秒内仍按旧组放行
    from modules.auth.auth import invalidate_auth_cache
    from modules.admin.common import _drop_group_semaphores
    invalidate_auth_cache()
    _drop_group_semaphores(request.app.state, old_group_id, group_id)

    group_name = get_group(group_id)['name']
    fb = get_group(fallback_group_id) if fallback_group_id else None
    return JSONResponse({
        'success': True,
        'message': t_req(request, 'account.redeem_group_done', group=group_name),
        'group_name': group_name,
        'expires_on': expires_on,
        'fallback_group_name': (fb['name'] if fb else ''),
    })

@router.get('/api/my/evkeys')
async def my_evkeys(request: Request):
    user = getattr(request.state, 'user', None)
    if not user: return error_response(t_req(request, 'msg.need_login'), 401)
    from modules.database.accounts import get_evkeys_for_account, count_evkeys_for_account
    from modules.database.applications import (
        count_pending_applications, group_max_evkeys, list_applications_for_account,
    )
    evkeys = get_evkeys_for_account(user['id'])
    max_evkeys = group_max_evkeys(user['group_id'])
    current = count_evkeys_for_account(user['id'])
    pending = count_pending_applications(user['id'])
    # pending 一并返回：前端要靠 current + pending 判断还能不能再申请；
    # applications 是审批中申请的明细——只给个数字的话，用户提交完在列表里看不到任何东西，
    # 会以为申请丢了而反复提交（每次提交都占一个名额）
    return JSONResponse({'evkeys': evkeys, 'current': current, 'pending': pending, 'max': max_evkeys,
                         'applications': list_applications_for_account(user['id'])})

@router.get('/api/my/quota')
async def my_quota(request: Request):
    """个人控制台的实时额度用量（只读，不消耗额度）"""
    user = getattr(request.state, 'user', None)
    if not user: return error_response(t_req(request, 'msg.need_login'), 401)
    try:
        from modules.utils.rate_limiter import quota_usage
        return JSONResponse(await quota_usage(request))
    except Exception as e:
        return error_response(str(e), 500)

@router.get('/api/my/quota/logs')
async def my_quota_logs(request: Request):
    """我的额度变动记录（管理员发放 / 手动重置）。到期自动重置不记录，只记人为操作"""
    user = getattr(request.state, 'user', None)
    if not user: return error_response(t_req(request, 'msg.need_login'), 401)
    try:
        from modules.database.quotas import count_logs, list_logs
        limit = min(max(int(request.query_params.get('limit', 50)), 1), 200)
        offset = max(int(request.query_params.get('offset', 0)), 0)
        return {'items': list_logs(user['id'], limit=limit, offset=offset),
                'total': count_logs(user['id'])}
    except Exception as e:
        return error_response(str(e), 500)

@router.get('/api/my/membership-logs')
async def my_membership_logs(request: Request):
    """我的权限记录（只读）：用户组升降、到期日增减、到期回落，含管理员的操作与原因"""
    user = getattr(request.state, 'user', None)
    if not user: return error_response(t_req(request, 'msg.need_login'), 401)
    try:
        from modules.database.membership import count_logs, list_logs
        limit = min(max(int(request.query_params.get('limit', 50)), 1), 200)
        offset = max(int(request.query_params.get('offset', 0)), 0)
        return {'items': list_logs(user['id'], limit=limit, offset=offset),
                'total': count_logs(user['id'])}
    except Exception as e:
        return error_response(str(e), 500)

@router.get('/api/my/announcements')
async def my_announcements(request: Request):
    """当前用户可见的站内信：全体可见 + 点名本用户组的"""
    user = getattr(request.state, 'user', None)
    if not user: return error_response(t_req(request, 'msg.need_login'), 401)
    try:
        from modules.database.announcements import get_announcements_for_group
        return {'items': get_announcements_for_group(user.get('group_id'))}
    except Exception as e:
        return error_response(str(e), 500)

@router.get('/api/my/notifications')
async def my_notifications(request: Request):
    """我的通知：分页列表 + 总数 + 未读数（read_at 为空即未读）。"""
    user = getattr(request.state, 'user', None)
    if not user: return error_response(t_req(request, 'msg.need_login'), 401)
    try:
        from modules.database import notifications
        limit = min(max(int(request.query_params.get('limit', 20)), 1), 200)
        offset = max(int(request.query_params.get('offset', 0)), 0)
        uid = user['id']
        items, total, unread = await asyncio.to_thread(
            lambda: (notifications.list_notifications(uid, limit, offset),
                     notifications.count_notifications(uid),
                     notifications.count_unread(uid)))
        return {'items': items, 'total': total, 'unread': unread}
    except Exception as e:
        return error_response(str(e), 500)

@router.post('/api/my/notifications/read')
async def my_notifications_read(request: Request):
    """标记为已读：`{ids:[…]}` 或 `{all:true}`；返回剩余未读数。"""
    user = getattr(request.state, 'user', None)
    if not user: return error_response(t_req(request, 'msg.need_login'), 401)
    body = await _body(request)
    if body is None: return error_response(t_req(request, 'msg.bad_json'), 400)
    from modules.database import notifications
    uid = user['id']
    if body.get('all'):
        await asyncio.to_thread(notifications.mark_read, uid, None, True)
    else:
        ids = body.get('ids')
        if not isinstance(ids, list):
            return error_response(t_req(request, 'user.ids_not_list'), 400)
        await asyncio.to_thread(notifications.mark_read, uid, ids)
    unread = await asyncio.to_thread(notifications.count_unread, uid)
    return {'success': True, 'unread': unread}

@router.delete('/api/my/notifications/{notif_id}')
async def my_notification_delete(notif_id: str, request: Request):
    """删一条自己的通知；不属于本人（或不存在）一律 404。"""
    user = getattr(request.state, 'user', None)
    if not user: return error_response(t_req(request, 'msg.need_login'), 401)
    try:
        nid = int(notif_id)
    except (TypeError, ValueError):
        return error_response(t_req(request, 'notif.not_found'), 404)
    from modules.database import notifications
    uid = user['id']
    rows = await asyncio.to_thread(notifications.delete_notification, uid, nid)
    if not rows:
        return error_response(t_req(request, 'notif.not_found'), 404)
    unread = await asyncio.to_thread(notifications.count_unread, uid)
    return {'success': True, 'unread': unread}

@router.post('/api/my/evkeys/apply')
async def my_apply_evkey(request: Request):
    user = getattr(request.state, 'user', None)
    if not user: return error_response(t_req(request, 'msg.need_login'), 401)
    body = await _body(request) or {}
    from modules.database.accounts import count_evkeys_for_account, create_evkey, new_evkey
    from modules.database.applications import (
        create_evkey_application, count_pending_applications, group_max_evkeys, evkey_quota,
    )
    max_evkeys = group_max_evkeys(user['group_id'])
    current = count_evkeys_for_account(user['id'])
    pending = count_pending_applications(user['id'])
    # 上限按「已持有 + 审批中」算；-1 = 不限，0 = 该组禁止创建
    if evkey_quota(max_evkeys, current, pending) == 0:
        reason = t_req(request, 'account.evkey_no_create') if max_evkeys == 0 \
            else t_req(request, 'account.evkey_limit_detail', cur=current, pending=pending, max=max_evkeys)
        return error_response(reason, 400)

    import config as cfg
    # 管理员在自己的控制台建 Key 不需要等自己审批，直接发放
    from modules.database.groups import is_admin_user
    is_admin = is_admin_user(user)
    if is_admin or not cfg.EVKEY_APPROVAL_REQUIRED:
        new_key = new_evkey()
        create_evkey(user['id'], new_key, body.get('description', ''))
        return JSONResponse({'success': True, 'message': t_req(request, 'account.evkey_created'), 'evkey': new_key})

    create_evkey_application(user['id'], user['name'], body.get('description', ''), user['group_id'])
    return JSONResponse({'success': True, 'message': t_req(request, 'account.key_pending_msg')})

@router.put('/api/my/evkeys/{evkey_id}')
async def my_toggle_evkey(evkey_id: int, request: Request):
    user = getattr(request.state, 'user', None)
    if not user: return error_response(t_req(request, 'msg.need_login'), 401)
    body = await _body(request)
    # 原先用 `await _body(request) or {}`：请求体解析失败会被当成空字典，
    # 再走 `body.get('enabled', True)` 缺省值 True，把用户原本禁用的 key 悄悄启用回来。
    # 与本文件的其它写接口一致：解析不出来就报 400。
    if body is None: return error_response(t_req(request, 'msg.bad_json'), 400)
    from modules.database.accounts import get_evkeys_for_account, toggle_evkey
    if not any(e['id'] == evkey_id for e in get_evkeys_for_account(user['id'])):
        return error_response(t_req(request, 'msg.forbidden'), 403)
    toggle_evkey(evkey_id, body.get('enabled', True))
    return JSONResponse({'success': True})

@router.delete('/api/my/evkeys/{evkey_id}')
async def my_delete_evkey(evkey_id: int, request: Request):
    user = getattr(request.state, 'user', None)
    if not user: return error_response(t_req(request, 'msg.need_login'), 401)
    from modules.database.accounts import get_evkeys_for_account, delete_evkey
    mine = get_evkeys_for_account(user['id'])
    if not any(e['id'] == evkey_id for e in mine):
        return error_response(t_req(request, 'msg.forbidden'), 403)
    await asyncio.to_thread(delete_evkey, evkey_id)
    # 删除未锁定 key 会释放名额并解锁最早被锁定的 key，鉴权缓存同步作废
    from modules.auth.auth import invalidate_auth_cache
    invalidate_auth_cache()
    return JSONResponse({'success': True})