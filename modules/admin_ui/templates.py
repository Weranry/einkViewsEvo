"""页面外壳与共享件的唯一来源。

界面本体全部是 React（源码 `.trae/web`，产物写回 `html/*.html` 与 `web/*`）；
这里只把产物与 docs 站的静态页读成字符串，交给 `panel_render.panel_html()` 取词、
`shared_ui.apply_shared_ui()` 填共享件。

改动约定：
  * 改界面 = 改 React 源码；改 docs 站 = 改 `html/docs.html` 与 `css/`、`js/` 下的共享件；
  * 新增产物 = 在 `.trae/web/html/` 加入口 + 这里加一行常量；
  * 文件用 UTF-8、保留原始换行（`newline=''`）。
"""
import os

UI_DIR = os.path.dirname(os.path.abspath(__file__))


def read_ui(name):
    """读 `admin_ui/<name>`；缺失直接抛错，让问题在启动期暴露。"""
    with open(os.path.join(UI_DIR, name), 'r', encoding='utf-8', newline='') as fh:
        return fh.read()


# ---- 共享件（docs 站仍在用：设计令牌 / 浮层与弹窗 / 主题初始化 / 铃铛 / logo） ----
THEME_TOKENS_CSS = read_ui('css/shared.tokens.css')
SHARED_UI_CSS = read_ui('css/shared.ui.css')
SHARED_UI_JS = read_ui('js/shared.ui.js')
THEME_INIT_JS = read_ui('misc/theme.init.html')
NOTIF_BELL = read_ui('misc/notif.bell.html')
LOGO_SVG = read_ui('misc/logo.svg')

# ---- React 构建产物（.trae/web 构建时写入 html/） ----
ADMIN_REACT_HTML = read_ui('html/admin.html')
ACCOUNT_HTML = read_ui('html/account.html')
LOGIN_HTML = read_ui('html/login.html')
CHPASS_HTML = read_ui('html/chpass.html')
REGISTER_HTML = read_ui('html/register.html')
RESET_HTML = read_ui('html/reset.html')
FLASH_HTML = read_ui('html/flash.html')

# ---- 插件文档站的骨架（服务端渲染成静态页） ----
DOCS_HTML = read_ui('html/docs.html')