from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from modules.admin_ui.templates import ADMIN_REACT_HTML, CHPASS_HTML
from modules.admin_ui.panel_render import panel_html as _panel_html, req_lang as _req_lang

router = APIRouter()

# ---- 旧地址兼容 ----
# 登录 / 注册 / 找回密码已迁到站点根下（见 modules/register/auth_pages_routes.py）。
# 这里为旧地址留一条 302：书签、旧文档、别人部署里写死的 `/admin/login` 都不会变成死链。
# 只做跳转、不再渲染页面，避免同一份页面有两个入口、两处判定各改一遍。


@router.get('/login')
async def legacy_login_page():
    return RedirectResponse(url='/login', status_code=302)


@router.get('/register')
async def legacy_register_page():
    return RedirectResponse(url='/register', status_code=302)


@router.get('/reset-password')
async def legacy_reset_password_page():
    return RedirectResponse(url='/reset-password', status_code=302)


# ---- 页面资源 ----
# 面板页的样式 / 脚本按内容摘要命名，内容不变名字就不变，因此可以给一年 + immutable。
# HTML 本身仍是 no-store（见 panel_render._NO_STORE），升级后页面指向新的摘要名，
# 旧资源自然失效；没命中的名字一律 404，不会被当成路径穿越。
@router.get('/assets/{name}', include_in_schema=False)
async def admin_asset(name: str):
    from modules.admin_ui.assets import get_bundle, is_asset_name
    if not is_asset_name(name):
        raise HTTPException(status_code=404)
    bundle = get_bundle(name)
    if bundle is None:
        raise HTTPException(status_code=404)
    content_type, text = bundle
    return Response(
        content=text,
        media_type=content_type,
        headers={
            'Cache-Control': 'public, max-age=31536000, immutable',
            'ETag': '"%s"' % name.rsplit('.', 2)[1],
            'X-Content-Type-Options': 'nosniff',
        },
    )


# React 页面（登录 / 注册 / 找回密码 / 强制改密）的构建产物：/admin/web/<name>。
# 文件名带内容哈希、只按精确名查内存表，缓存口径与 /assets 相同。
@router.get('/web/{name}', include_in_schema=False)
async def admin_web_asset(name: str):
    from modules.admin_ui.assets import get_web_bundle
    bundle = get_web_bundle(name)
    if bundle is None:
        raise HTTPException(status_code=404)
    content_type, text = bundle
    return Response(
        content=text,
        media_type=content_type,
        headers={
            'Cache-Control': 'public, max-age=31536000, immutable',
            'X-Content-Type-Options': 'nosniff',
        },
    )


# ---- Pages ----

def _react_shell(request, is_super=False):
    """把新壳（React 构建产物）渲染成可用页面：替换时区 / 管理组权限 / 主管理员标记，
    鉴权与语言/主题注入走与个人中心同一条出口。"""
    import json
    from modules.utils.timezone import get_timezone_offset
    try:
        tz_offset = get_timezone_offset()
    except Exception:
        tz_offset = None

    user = getattr(request.state, 'user', None)
    from modules.database.groups import allowed_admin_tabs, get_group
    tabs = sorted(allowed_admin_tabs(get_group(user.get('group_id')))) if user else []

    html = ADMIN_REACT_HTML.replace(
        '{{TZ_OFFSET}}', 'null' if tz_offset is None else repr(float(tz_offset)))
    html = html.replace('{{ALLOWED_TABS}}', json.dumps(tabs))
    html = html.replace('{{IS_SUPER}}', '1' if is_super else '0')
    import config
    virtual_on = bool(getattr(config, 'VIRTUAL_DEVICE_ENABLED', True))
    html = html.replace('{{VIRTUAL_ON}}', '1' if virtual_on else '0')
    return _panel_html(html, _req_lang(request), virtual_on=virtual_on)


@router.get('/next', response_class=HTMLResponse)
async def admin_next(request: Request):
    """早期试用入口，页面已并到 /admin，这里只留一个跳转。"""
    return RedirectResponse(url='/admin', status_code=302)


@router.get('/', response_class=HTMLResponse)
async def admin_dashboard(request: Request):
    """管理台主页：React 壳唯一出口。"""
    user = getattr(request.state, 'user', None)
    valid_session = bool(user and getattr(request.state, 'auth_source', '') == 'session')
    if user and user.get('must_change_password'):
        return _panel_html(CHPASS_HTML, _req_lang(request))
    if not valid_session:
        return RedirectResponse(url='/login', status_code=302)

    from modules.database.groups import is_admin_user
    if not is_admin_user(user):
        return RedirectResponse(url='/account', status_code=302)
    import asyncio
    from modules.admin.common import is_super_admin
    return _react_shell(request, is_super=await asyncio.to_thread(is_super_admin, request))