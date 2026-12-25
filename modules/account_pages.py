"""个人中心页面路由（站点根下的 `/account`）。

个人中心原先不是独立页面：它是 `/admin` 在普通用户下换渲染的一份旧拼装页
（已随旧后台一并移除）。React 版个人中心做成独立入口后：

- `/account` 是普通用户的默认落点，管理员也能直接访问（看自己的密钥 / 设备）；
- `/admin` 只管后台，普通用户进去直接 302 到 `/account`，不再渲染另一份面板；
- 页面本体是 `.trae/web` 的构建产物 `modules/admin_ui/html/account.html`，
  与登录 / 注册 / 改密同一条渲染出口（`panel_html`：取词、共享 UI、语言包、no-store）。

鉴权口径与 `/admin` 完全一致：会话有效性由鉴权中间件判定（含过期、账号停用与
会话代次校验），这里只读 `request.state`，不重复解令牌。
"""
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from modules.admin_ui.panel_render import panel_html, req_lang
from modules.admin_ui.templates import ACCOUNT_HTML, CHPASS_HTML

router = APIRouter(tags=['account'])


@router.get('/account', response_class=HTMLResponse)
async def account_page(request: Request):
    user = getattr(request.state, 'user', None)
    valid_session = bool(user and getattr(request.state, 'auth_source', '') == 'session')

    # 强制改密排在页面判断之前：还没改密码的用户进哪个页面都只能看到改密表单
    if user and user.get('must_change_password'):
        return panel_html(CHPASS_HTML, req_lang(request))

    if not valid_session:
        return RedirectResponse(url='/login', status_code=302)

    import config
    virtual_on = bool(getattr(config, 'VIRTUAL_DEVICE_ENABLED', True))
    # 时间为 UTC 存储、前端按配置时区换算展示；无配置时给 null，交给浏览器本地时区。
    # 口径与 /admin 一致（见 modules/admin/page_routes.py），两处都替换，避免页面里留着原始占位符。
    from modules.utils.timezone import get_timezone_offset
    try:
        tz_offset = get_timezone_offset()
    except Exception:
        tz_offset = None
    html = ACCOUNT_HTML.replace(
        '{{TZ_OFFSET}}', 'null' if tz_offset is None else repr(float(tz_offset)))
    html = html.replace('{{VIRTUAL_ON}}', '1' if virtual_on else '0')
    return panel_html(html, req_lang(request), virtual_on=virtual_on)