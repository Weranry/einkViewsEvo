"""面板页的统一渲染出口（取词 + 共享 UI 注入 + 语言包注入 + no-store）。

原先这两个函数长在 `modules/admin/page_routes.py` 里。登录/注册/找回密码三个页面迁到
`/login` / `/register` / `/reset-password`（不再走 `/admin` 前缀）之后，新旧两处都要用同一份
渲染逻辑，故提到这里由双方共用：渲染口径只有一处，不会出现「某个出口漏了取词、页面留着
未替换的 `{{T:...}}`」。
"""
import re

from fastapi.responses import HTMLResponse

from modules.admin_ui.assets import externalize
from modules.admin_ui.shared_ui import apply_shared_ui

# 一页要用到哪些键，从三处扫：骨架里的 `{{T:…}}` 标记、脚本里的 `T('…')` 调用，
# 以及 JS 侧以字符串字面量存放的键表（CRUMBS / USER_SUB_CRUMBS / TEST_MODES / _QUOTA_* 等
# ——这些键写成 `['day','user.period_day','每天']` 由 `T(表[code],兜底)` 动态取，只看 `T(`
# 调用会整批漏掉，正是「英文界面混进中文兜底」的高发处）。三样合起来才是该页完整的键集，
# 只把这份子集注入 `#i18n-data` 即可；万一扫漏，取词仍会回落到 `T()` 的第二参数。
_MARKER_RE = re.compile(r'\{\{T:([A-Za-z0-9_.]+)\}\}')
_CALL_RE = re.compile(r"(?<![A-Za-z0-9_])T\('([A-Za-z0-9_.]+)'")
_LITERAL_RE = re.compile(r"['\"]([a-z][A-Za-z0-9_]*\.[A-Za-z0-9_]+)['\"]")
# 动态前缀取词：`T('account.palette_' + key)` / `T('user.p_format_' + fmt)`
# 这类调色板、格式标签由后端目录驱动，键名只剩前缀；按前缀把该语言的整族词条带上
_DYNAMIC_RE = re.compile(r"(?<![A-Za-z0-9_])T\(\s*['\"]([A-Za-z0-9_.]+)['\"]\s*\+")

# 页面是启动时装配好的常量字符串，键集按内容哈希缓存，免得每次导航重扫三百多 KB
_page_keys_cache = {}

# 装配结果缓存：同一份骨架 + 同一语言，产出永远相同（骨架是启动期常量，动态值在进入
# 这里之前就已经 replace 进 html，从而体现在哈希里）。缓存后只有「每种语言 × 每种骨架
# 变体」的首次导航要跑 apply_shared_ui 的多次 replace、整页正则取词与 json_catalog。
_render_cache = {}
_RENDER_CACHE_MAX = 32


def _page_keys(html):
    h = hash(html)
    cached = _page_keys_cache.get(h)
    if cached is None:
        keys = frozenset(
            set(_MARKER_RE.findall(html)) | set(_CALL_RE.findall(html))
            | set(_LITERAL_RE.findall(html)))
        prefixes = frozenset(_DYNAMIC_RE.findall(html))
        cached = (keys, prefixes)
        _page_keys_cache[h] = cached
    return cached


# 面板页面一律 no-store：HTML 是**进程启动时装配**的（内联 CSS/JS 与这一版代码一一对应），
# 浏览器缓存住旧副本时，服务端升级完看到的还是旧界面，而且前后端会错位（接口已改、页面
# 还按老字段渲染，表现为「改了没生效 / 一片空白」）。页面不大，每次导航重取一次即可。
_NO_STORE = {'Cache-Control': 'no-store'}


def panel_html(html, lang=None, externalize_assets=True, virtual_on=True):
    """所有面板页（含登录/注册/找回密码/首次改密/用户控制台）的统一出口。

    取词、共享 UI 注入与语言包的注入都在这里做一次：这几件事都按同一份「当前语言」
    计算，分散到各端点里写会漏掉某个出口（漏掉的那个页面会留着未替换的 `{{T:...}}`）。

    `externalize_assets=False` 供静态版 `/explore`（Vercel 边缘直出、没有 Python 服务
    兜底）使用：那一份必须自带样式与脚本，不能指向 `/admin/assets/`。

    `virtual_on` 是「无设备体验」总开关。它影响装配结果（直接决定页面里有没有那个
    标签页），所以必须进缓存键——否则关掉开关后仍会命中开关打开时缓存的那一份。
    """
    from modules.i18n.registry import catalog_keys, current_lang, json_catalog, translate_html
    lang = lang or current_lang()
    cache_key = (hash(html), lang, externalize_assets, bool(virtual_on))
    rendered = _render_cache.get(cache_key)
    if rendered is None:
        # 先注入共享 UI 再取词：docs 站等共享片段是在 apply_shared_ui 里填进来的，
        # 若先取词，这些片段里的 `{{T:...}}` 就赶不上这一趟，会原样吐给浏览器
        out = apply_shared_ui(html, virtual_on=virtual_on)
        # 键集要在 translate_html 之前扫：它会把 `{{T:…}}` 标记就地替换掉，之后就扫不到了
        keys, prefixes = _page_keys(out)
        if prefixes:
            all_keys = set(keys)
            for prefix in prefixes:
                all_keys.update(k for k in catalog_keys(lang) if k.startswith(prefix))
            keys = frozenset(all_keys)
        out = translate_html(out, lang)
        out = out.replace('{{LANG}}', lang).replace('{{I18N}}', json_catalog(lang, keys))
        # 取词之后再外链：`T('…')` 调用要留在 HTML 里供 _page_keys 扫描（缓存后不再重扫），
        # 而样式 / 脚本本身与语言无关，可以整块换成长期缓存的外链
        if externalize_assets:
            out = externalize(out)
        if len(_render_cache) >= _RENDER_CACHE_MAX:
            _render_cache.clear()
        _render_cache[cache_key] = out
        rendered = out
    return HTMLResponse(content=rendered, headers=_NO_STORE)


def req_lang(request):
    """未登录页也要按浏览器语言给文案，此时只看请求头（面板配置优先级在 current_lang 内）"""
    from modules.i18n.registry import current_lang
    return current_lang(request.headers.get('accept-language'))


__all__ = ['panel_html', 'req_lang']