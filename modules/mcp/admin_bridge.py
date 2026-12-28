"""MCP → 现有后台接口的薄桥接层。

不复制后台业务逻辑：按方法和路径匹配 `modules/admin_routes.py` 里的真实路由，
构造一个带调用方身份的内部 Request 直接调用原处理器。调用前按与后台中间件同一套
规则校验管理组与分页权限（`is_admin_user` + `allowed_admin_tabs` + `can_access_path`），
因此 MCP 不会绕过网页后台已有的授权边界。
"""
import inspect
import json
import re
from urllib.parse import urlencode, urlsplit

from fastapi import Request

from modules.errors.errors import (
    AccessDeniedError, ApiError, AuthError, NotFoundError, ParamError,
)

_ROUTES = None


def _compile_template(template):
    names = []
    parts = []
    for part in re.split(r'(\{[^}]+\})', template):
        if part.startswith('{') and part.endswith('}'):
            name = part[1:-1].split(':')[0]
            names.append(name)
            parts.append(r'(?P<' + name + r'>[^/]+)')
        else:
            parts.append(re.escape(part))
    return re.compile('^' + ''.join(parts) + '$'), tuple(names)


def _iter_router_routes(router, prefix=''):
    """展开 APIRouter 的懒加载 `_IncludedRouter`，得到带完整路径的叶子路由。"""
    for route in router.routes:
        original = getattr(route, 'original_router', None)
        if original is not None:
            inc = getattr(route, 'include_context', None)
            inc_prefix = getattr(inc, 'prefix', '') or ''
            yield from _iter_router_routes(original, prefix + inc_prefix)
            continue
        methods = getattr(route, 'methods', None)
        endpoint = getattr(route, 'endpoint', None)
        path = getattr(route, 'path', None)
        if not methods or endpoint is None or path is None:
            continue
        yield prefix + path, methods, endpoint


def _routes():
    """首次调用时才导入聚合路由，避免模块导入期互相牵出循环依赖。"""
    global _ROUTES
    if _ROUTES is None:
        from modules.admin_routes import router
        rows = []
        for full_path, methods, endpoint in _iter_router_routes(router):
            pattern, names = _compile_template(full_path)
            for method in methods:
                if method in ('HEAD', 'OPTIONS'):
                    continue
                rows.append((method, full_path, pattern, names, endpoint))
        _ROUTES = rows
    return _ROUTES


def _match(method, path):
    for m, template, pattern, names, endpoint in _routes():
        if m != method.upper():
            continue
        match = pattern.match(path)
        if match:
            return template, match.groupdict(), endpoint
    return None


async def check_admin_access(ctx, path):
    """与 `_check_admin_api_access` 同口径：管理接口要求管理组身份 + 对应分页权限。"""
    if not path.startswith('/admin/api/') or path.startswith(('/admin/api/auth/', '/admin/api/my/')):
        if ctx.get('account_id') is None:
            raise AccessDeniedError('当前访问密钥不对应任何账号，无法调用账号接口')
        return
    user = ctx.get('user')
    if not isinstance(user, dict):
        raise AccessDeniedError('当前访问密钥不对应任何账号，无法调用后台接口')
    from modules.database.groups import allowed_admin_tabs, get_group, is_admin_user
    if not is_admin_user(user):
        raise AccessDeniedError('当前账号不在管理组，无权调用后台管理工具')
    group = await _to_thread(get_group, user.get('group_id'))
    allowed = allowed_admin_tabs(group)
    from modules.admin.tab_access import can_access_path
    if not can_access_path(allowed, path):
        raise AccessDeniedError('当前管理组没有该后台分页权限')


async def _to_thread(fn, *args):
    import asyncio
    return await asyncio.to_thread(fn, *args)


def _make_request(ctx, method, path, query=None, body=None):
    base = str(ctx.get('base_url') or 'http://127.0.0.1:8000/')
    parsed = urlsplit(base)
    host = parsed.hostname or '127.0.0.1'
    port = parsed.port or (443 if parsed.scheme == 'https' else 80)
    query = query or {}
    qs = urlencode({k: ('' if v is None else str(v)) for k, v in query.items() if v is not None})
    raw = b'' if body is None else json.dumps(body, ensure_ascii=False, default=str).encode('utf-8')
    headers = [(b'host', (parsed.netloc or host).encode('ascii', 'ignore')),
               (b'content-type', b'application/json; charset=utf-8')]
    if raw:
        headers.append((b'content-length', str(len(raw)).encode()))
    token = ctx.get('token') or ''
    if token:
        # 供 /admin/api/test-route 转发给本服务路由（与面板快速测试同一条链路）
        headers.append((b'evkey', token.encode('utf-8')))
    scope = {
        'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1',
        'method': method.upper(), 'scheme': parsed.scheme or 'http',
        'path': path, 'raw_path': path.encode('utf-8'),
        'query_string': qs.encode('utf-8'), 'root_path': '',
        'headers': headers, 'server': (host, port),
        'client': ('127.0.0.1', 0), 'app': ctx['app'], 'state': {},
    }
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {'type': 'http.request', 'body': raw, 'more_body': False}
        return {'type': 'http.disconnect'}

    request = Request(scope, receive)
    request.state.user = ctx.get('user') or {}
    request.state.auth_source = 'evkey'
    request.state.lang = 'zh-CN'
    return request


def _error_from_payload(status, data, fallback_text=''):
    message = ''
    if isinstance(data, dict):
        message = str(data.get('message') or data.get('error') or data.get('detail') or '')
    if not message:
        message = fallback_text or f'后台接口返回 {status}'
    if status in (401,):
        return AuthError(message)
    if status in (403,):
        return AccessDeniedError(message)
    if status == 404:
        return NotFoundError(message)
    if status >= 500:
        return ApiError(message)
    return ParamError(message)


async def admin_request(ctx, method, path, query=None, body=None):
    """调用真实后台处理器并返回其 JSON 结果；非 2xx / success=false 抛 ApiError。"""
    await check_admin_access(ctx, path)
    matched = _match(method, path)
    if matched is None:
        raise NotFoundError(f'后台接口不存在: {method.upper()} {path}')
    _template, path_params, endpoint = matched
    request = _make_request(ctx, method, path, query=query, body=body)

    sig = inspect.signature(endpoint)
    kwargs = {}
    for name, param in sig.parameters.items():
        if name in path_params:
            value = path_params[name]
            if param.annotation in (int, 'int'):
                try:
                    value = int(value)
                except (TypeError, ValueError):
                    raise ParamError(f'路径参数 {name} 必须是整数')
            kwargs[name] = value
        elif name == 'request' or param.annotation is Request or str(param.annotation).endswith('Request'):
            kwargs[name] = request

    result = endpoint(**kwargs)
    if inspect.isawaitable(result):
        result = await result

    if isinstance(result, dict):
        if result.get('success') is False:
            raise _error_from_payload(400, result)
        return result
    if isinstance(result, list):
        return result

    status = int(getattr(result, 'status_code', 200) or 200)
    raw = getattr(result, 'body', None)
    if raw is None:
        return {}
    try:
        data = json.loads(raw.decode('utf-8') if isinstance(raw, (bytes, bytearray)) else str(raw))
    except Exception:
        data = {'raw': raw.decode('utf-8', 'replace')[:4000] if isinstance(raw, (bytes, bytearray)) else str(raw)[:4000]}
    if status >= 400 or (isinstance(data, dict) and data.get('success') is False):
        raise _error_from_payload(status, data, fallback_text=str(data)[:200] if not isinstance(data, dict) else '')
    return data


def json_text(payload):
    return [{'type': 'text', 'text': json.dumps(payload, ensure_ascii=False, default=str)}]