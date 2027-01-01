"""文档站 `/docs`：项目文档（README）+ 当前启用插件的 README 的静态聚合页。

两种产物 / 运行方式共用同一套渲染：

* **本地（dev / prod）**：`ensure()` 把页面增量构建到 `data/docs/`，由
  `modules.docs.routes` 直出文件。页面键里含内容签名，只有内容真的变了的页面才重写；
  反复重启且没装/改插件时零写盘。插件装卸 / 开关 / 权限变更后只重建受影响的页面。
* **Vercel（构建期静态直出）**：`python -B -m modules.docs.builder --live --out public/docs`
  一次生成 `public/docs/index.html` 与 `public/docs/plugins/<name>.html`；无数据库，
  「可用用户组」整行不渲染（没有可信来源）。仓库里提交的 `public/docs/index.html`
  是不含插件列表的占位兜底页，构建失败时保留它。

页面结构：左侧文件树栏（框架文档章节 / 插件文档），中间正文，右侧悬浮目录（sticky TOC）。
首页 `/docs` 放框架文档章节卡片与插件索引；框架文档按 README 的 `##` 章节拆成
`/docs/framework/<slug>`，CLI 手册作为「命令行手册」一章并入同一目录；点插件卡片或文件树
进入 `/docs/plugins/<name>`。窄屏时隐藏文件树与右侧目录，由首页索引承担导航，顶栏保留
「首页」与「登录 / 注册」入口。
"""
import argparse
import hashlib
import html
import json
import os
import re
import sys
import threading

from modules.docs.render import render_markdown

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
README_PATH = os.path.join(PROJECT_ROOT, 'README.md')
# 命令行手册：和 README 并列的第二篇项目文档，走同一套 Markdown → HTML 渲染，
# 在文件树里单独占一条（`/docs/cli`），不塞进 README 里
CLI_PATH = os.path.join(PROJECT_ROOT, 'data', 'docs', 'CLI.md')
LOCAL_OUT_DIR = os.path.join(PROJECT_ROOT, 'data', 'docs')
STATIC_OUT_DIR = os.path.join(PROJECT_ROOT, 'public', 'docs')
MANIFEST_NAME = '.manifest.json'

PAGE_LANG = 'zh-CN'
DOCS_HOME = '/docs'
_PLUGIN_NAME_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]*$')
_SKIP_PREFIXES = ('/admin', '/docs', '/redoc', '/openapi.json', '/public')
_IGNORED_METHODS = ('HEAD', 'OPTIONS')

_LOGIN_BLOCK = ('<!-- login-entry:start --><a class="lnk" href="/login">登录 / 注册</a>'
                '<!-- login-entry:end -->')
_LOCAL_ONLY_BLOCK_RE = re.compile(
    r'<!--\s*(?P<name>[a-z][a-z0-9-]*):start\s*-->.*?<!--\s*(?P=name):end\s*-->', re.S)
_LOCAL_ONLY_BLOCKS = ('login-entry',)

_empty_sha = hashlib.sha256(b'').hexdigest()


# ---------------------------------------------------------------- 数据收集

def _esc(value):
    return html.escape(str(value if value is not None else ''), quote=True)


def _sha256_text(text):
    return hashlib.sha256((text or '').encode('utf-8')).hexdigest()


def _stat_meta(path):
    try:
        st = os.stat(path)
        return {'mtime_ns': st.st_mtime_ns, 'size': st.st_size}
    except OSError:
        return {'mtime_ns': 0, 'size': 0}


def _read_text_file(path):
    try:
        with open(path, 'r', encoding='utf-8', errors='replace', newline='') as f:
            text = f.read()
    except OSError:
        return '', {'sha256': _empty_sha, **_stat_meta(path)}
    return text, {'sha256': _sha256_text(text), **_stat_meta(path)}


def _plugin_readme_path(plugin_name):
    from modules.plugins.paths import plugin_dir as resolve_plugin_dir
    try:
        return os.path.join(resolve_plugin_dir(plugin_name), 'README.md')
    except Exception:
        return os.path.join(PROJECT_ROOT, 'plugins', plugin_name, 'README.md')


# 框架文档按 README 的 `##` 章节切分；已知章节用稳定 ASCII slug，新增章节按标题哈希兜底，
# 这样重排章节也不会让旧链接失效。CLI 手册作为框架文档的一章并入同一套导航。
_CHAPTER_SLUGS = {
    '项目定位': 'overview',
    '获取代码': 'get-code',
    '运行方式（双入口）': 'running',
    '鉴权说明': 'auth',
    '命令行（modules/cli）': 'cli-entry',
    'MCP 接口（给 AI Agent 用）': 'mcp',
    '代码结构（关键模块）': 'structure',
    '内容策略（聚合路由）': 'policy',
    '无设备体验（个人中心的虚拟设备）': 'virtual-device',
    '设备屏幕缩略图': 'thumbnails',
    '测试': 'test',
    '核心特性': 'features',
}


def _plain_heading(raw):
    text = str(raw or '').strip()
    text = re.sub(r'`([^`]*)`', r'\1', text)
    text = re.sub(r'\*\*([^*]+)\*\*', r'\1', text)
    text = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', text)
    return text.strip()


def _fallback_chapter_slug(title):
    return 'chapter-' + hashlib.sha256(title.encode('utf-8')).hexdigest()[:8]


def _chapter_slug(title):
    return _CHAPTER_SLUGS.get(title) or _fallback_chapter_slug(title)


def _chapter_blurb(body):
    """章节卡片摘要：取正文第一段普通文字，跳过标题 / 列表 / 表格 / 代码块。"""
    for line in (body or '').splitlines():
        text = line.strip()
        if not text or text.startswith(('#', '```', '|', '-', '*', '>', '!', '<')):
            continue
        text = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', text)
        text = text.replace('**', '').replace('`', '')
        if len(text) > 78:
            text = text[:77].rstrip() + '…'
        return text
    return ''


def _split_readme(text):
    """README → `(preamble_markdown, [{title, slug, body}])`。"""
    preamble = []
    chapters = []
    cur = None
    for line in (text or '').splitlines(keepends=True):
        m = re.match(r'^##\s+(.+?)\s*$', line.rstrip('\r\n'))
        if m:
            title = _plain_heading(m.group(1))
            cur = {'title': title, 'slug': _chapter_slug(title), 'lines': []}
            chapters.append(cur)
        elif cur is None:
            preamble.append(line)
        else:
            cur['lines'].append(line)
    used = set()
    for ch in chapters:
        base = ch['slug']
        slug = base
        n = 2
        while slug in used:
            slug = '%s-%d' % (base, n)
            n += 1
        ch['slug'] = slug
        used.add(slug)
    return ''.join(preamble), chapters


def _cli_chapter(cli_text):
    """CLI.md 整篇作为「命令行手册」一章：去掉源文件里的 `# 命令行` 一级标题。"""
    lines = (cli_text or '').splitlines(keepends=True)
    start = 0
    for i, line in enumerate(lines):
        if line.strip():
            if re.match(r'^#\s+', line.strip()):
                start = i + 1
            break
    body = ''.join(lines[start:])
    return {
        'title': '命令行手册',
        'slug': 'cli',
        'body': body,
        'blurb': _chapter_blurb(body),
    }


def _collect_chapters(readme_text, cli_text):
    _, raw = _split_readme(readme_text)
    chapters = [{
        'title': ch['title'],
        'slug': ch['slug'],
        'body': ''.join(ch['lines']),
        'blurb': _chapter_blurb(''.join(ch['lines'])),
    } for ch in raw]
    cli_ch = _cli_chapter(cli_text)
    if cli_text.strip():
        insert_at = next((i + 1 for i, ch in enumerate(chapters) if ch['slug'] == 'cli-entry'),
                         len(chapters))
        # 与 README 同名 slug 冲突时避让
        used = {ch['slug'] for ch in chapters}
        base = cli_ch['slug']
        n = 2
        while cli_ch['slug'] in used:
            cli_ch['slug'] = '%s-%d' % (base, n)
            n += 1
        chapters.insert(insert_at, cli_ch)
    out = []
    for ch in chapters:
        html, toc = render_markdown(ch['body'])
        out.append({
            'title': ch['title'],
            'slug': ch['slug'],
            'blurb': ch['blurb'],
            'html': html,
            'toc': toc,
            'sha256': _sha256_text(ch['body']),
        })
    return out


def _route_rows(route_objects):
    """插件注册的路由对象 → `[{path, methods}]`，剔除后台 / 框架路径"""
    from modules.utils.route_walk import iter_routes
    rows = []
    for route in iter_routes(route_objects):
        path = getattr(route, 'path', '') or ''
        if not path or path.startswith(_SKIP_PREFIXES):
            continue
        methods = sorted(m for m in (getattr(route, 'methods', None) or ())
                         if m not in _IGNORED_METHODS)
        if not methods:
            continue
        rows.append({'path': path, 'methods': methods})
    rows.sort(key=lambda r: r['path'])
    return rows


def _view_sizes(plugin_name, kind):
    from modules.register.auto_view_routes import available_view_size_dims
    from modules.plugins.paths import plugin_dir as resolve_plugin_dir
    return available_view_size_dims(
        plugin_name, os.path.join(resolve_plugin_dir(plugin_name), 'view'), kind)


def _size_label(size, dims):
    if not dims:
        return size
    from modules.generate_views.canvas_factory import SIZES
    if tuple(SIZES.get(size) or ()) == tuple(dims):
        return size
    return '%s %s×%s' % (size, dims[0], dims[1])


def _plugin_params(plugin_name):
    """插件 plugin_config.py 里 DEFAULT_ARGS 的参数名（只取名字，不取默认值）"""
    from modules.plugins.plugin_loader import get_plugin_default_args
    from modules.plugins.paths import plugin_dir as resolve_plugin_dir
    try:
        defaults = get_plugin_default_args(plugin_name, resolve_plugin_dir(plugin_name))
    except Exception:
        return []
    return [str(key) for key in sorted(defaults)]


def _available_groups():
    try:
        from modules.database.groups import get_all_groups
        return get_all_groups() or []
    except Exception:
        return []


def _group_names_for(plugin_name, all_groups):
    from modules.database.access import check_user_plugin_access
    names = [g.get('name') or '' for g in all_groups
             if check_user_plugin_access(g.get('id'), plugin_name)]
    return names, bool(all_groups) and len(names) == len(all_groups)


def _enabled_plugin_names(state):
    result = getattr(state, 'plugin_result', {}) or {}
    states = getattr(state, 'plugin_states', {}) or {}
    names = set()
    for plugin in result.get('plugins', []):
        name = plugin.get('name', '')
        if name and states.get(name) is True and _PLUGIN_NAME_RE.match(name):
            names.add(name)
    return names


def _card_sig(card):
    payload = {
        'name': card['name'],
        'description': card['description'],
        'version': card['version'],
        'author': card['author'],
        'routes': card['routes'],
        'params': card['params'],
        'groups': card['groups'],
        'all_groups': card['all_groups'],
        'readme_sha': card['readme_sha'],
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def collect_data(state, include_plugins=True, include_groups=True):
    """从 app.state（插件清单 / 路由 / 启用状态）与磁盘 README 收集渲染所需数据。"""
    result = getattr(state, 'plugin_result', {}) or {}
    states = getattr(state, 'plugin_states', {}) or {}
    plugin_routes = getattr(state, 'plugin_routes', {}) or {}
    disabled_routes = getattr(state, 'disabled_routes', set()) or set()
    all_groups = _available_groups() if (include_plugins and include_groups) else []

    project_text, project_meta = _read_text_file(README_PATH)
    cli_text, cli_meta = _read_text_file(CLI_PATH)
    preamble_text, _ = _split_readme(project_text)
    project_intro_html, _ = render_markdown(preamble_text)
    chapters = _collect_chapters(project_text, cli_text)

    cards = []
    if include_plugins:
        for plugin in result.get('plugins', []):
            name = plugin.get('name', '')
            if not name or states.get(name) is not True or not _PLUGIN_NAME_RE.match(name):
                continue
            routes = [r for r in _route_rows(plugin_routes.get(name, []))
                      if r['path'] not in disabled_routes]
            if include_groups:
                groups, all_allowed = _group_names_for(name, all_groups)
            else:
                groups, all_allowed = [], False
            readme_text, readme_meta = _read_text_file(_plugin_readme_path(name))
            if readme_text.strip():
                readme_html, readme_toc = render_markdown(readme_text)
            else:
                readme_html, readme_toc = '', []
            card = {
                'name': name,
                'description': plugin.get('description') or '',
                'version': plugin.get('version') or '',
                'author': plugin.get('author') or '',
                'routes': routes,
                'params': _plugin_params(name),
                'groups': groups,
                'all_groups': all_allowed,
                'readme_sha': readme_meta['sha256'],
                'readme_meta': readme_meta,
                'readme_html': readme_html,
                'readme_toc': readme_toc,
            }
            card['sig'] = _card_sig(card)
            cards.append(card)
        cards.sort(key=lambda c: c['name'])

    return {
        'project_intro_html': project_intro_html,
        'project_meta': project_meta,
        'cli_meta': cli_meta,
        'chapters': chapters,
        'cards': cards,
    }


# ---------------------------------------------------------------- 渲染

def _tags_html(card):
    if card['all_groups'] and card['groups']:
        return '<span class="chip chip-all">全部用户组</span>'
    tags = ''.join('<span class="chip">%s</span>' % _esc(g) for g in card['groups'])
    return tags or '<span class="xnone">无可用用户组</span>'


def _route_html(row, plugin_name):
    path = row['path']
    parts = [s for s in path.strip('/').split('/') if s]
    sizes = []
    if len(parts) >= 3 and parts[0] == plugin_name and parts[1] == 'view':
        sizes = _view_sizes(plugin_name, parts[2])
    method = ' · '.join(row['methods'])
    sub_html = ''
    if sizes:
        sub_html = '<div class="rtsub"><span class="rtsub-k">尺寸</span>%s</div>' % (
            ''.join('<span class="rtsub-v">%s</span>' % _esc(_size_label(size, dims))
                    for size, dims in sizes.items()))
    return ('<div class="rt"><span class="m">%s</span><div class="rtb">'
            '<span class="p">%s</span>%s</div></div>'
            % (_esc(method), _esc(path), sub_html))


def _tree_icon(kind):
    attrs = 'fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"'
    return ('<svg class="tf-chev" viewBox="0 0 16 16" %s>'
            '<path d="M6 3.5 10.5 8 6 12.5"/></svg>' % attrs)


def _file_tree(chapters, cards, active):
    """左侧文件树：框架文档章节 / 插件文档两个目录，当前页面对应的条目高亮。"""
    chev = _tree_icon('chev')

    parts = ['<div class="tree-group">']
    parts.append('<button type="button" class="tree-folder" data-tree-toggle="project" aria-expanded="true">'
                 '%s<span class="tf-name">框架文档</span><span class="tf-count">%d</span></button>'
                 % (chev, len(chapters)))
    parts.append('<div class="tree-kids" data-tree-kids="project">')
    if chapters:
        for ch in chapters:
            is_on = active == 'chapter:' + ch['slug']
            cls = 'tree-file on' if is_on else 'tree-file'
            extra = ' aria-current="page"' if is_on else ''
            parts.append('<a class="%s" href="%s/framework/%s"%s><span class="tf-title">%s</span></a>'
                         % (cls, DOCS_HOME, _esc(ch['slug']), extra, _esc(ch['title'])))
    else:
        parts.append('<div class="tree-empty">暂无框架文档</div>')
    parts.append('</div></div>')

    parts.append('<div class="tree-group">')
    parts.append('<button type="button" class="tree-folder" data-tree-toggle="plugins" aria-expanded="true">'
                 '%s<span class="tf-name">插件文档</span><span class="tf-count">%d</span></button>'
                 % (chev, len(cards)))
    parts.append('<div class="tree-kids" data-tree-kids="plugins">')
    if cards:
        for card in cards:
            name = card['name']
            if active == name:
                parts.append('<a class="tree-file on" href="%s/plugins/%s" aria-current="page">'
                             '<span class="tf-title">%s</span></a>'
                             % (DOCS_HOME, _esc(name), _esc(name)))
            else:
                parts.append('<a class="tree-file" href="%s/plugins/%s">'
                             '<span class="tf-title">%s</span></a>'
                             % (DOCS_HOME, _esc(name), _esc(name)))
    else:
        parts.append('<div class="tree-empty">暂无插件</div>')
    parts.append('</div></div>')
    return ''.join(parts)


def _toc_items(toc, prepend=None, append=None):
    """右侧悬浮目录：过滤 h2/h3，去掉 h1 与重复 id。"""
    raw = list(prepend or [])
    raw.extend(item for item in (toc or []) if item.get('level') in (2, 3) and item.get('id'))
    raw.extend(append or [])
    seen = set()
    items = []
    for item in raw:
        item_id = item.get('id')
        if not item_id or item_id in seen:
            continue
        seen.add(item_id)
        items.append(item)
    return items


def _toc_html(items):
    if not items:
        return '<div class="toc-empty">本页暂无目录</div>'
    parts = []
    for item in items:
        cls = 'toc-l lv3' if item.get('level') == 3 else 'toc-l'
        parts.append('<a class="%s" href="#%s" data-toc-link>%s</a>'
                     % (cls, _esc(item['id']), _esc(item['text'])))
    return ''.join(parts)


def _card_html(card, include_groups):
    tags = ''
    if include_groups:
        tags = '<div class="xtags">%s</div>' % _tags_html(card)
    return (
        '<a class="xcard" href="%s/plugins/%s">'
        '<span class="xname">%s</span>'
        '<p class="xdesc">%s</p>'
        '%s'
        '<span class="xmore">阅读文档 →</span>'
        '</a>'
    ) % (DOCS_HOME, _esc(card['name']), _esc(card['name']),
         _esc(card['description']), tags)


def _page_shell(title, crumbs_html, sidebar_html, toc_html, main_html):
    from modules.app_core import FRAMEWORK_VERSION
    from modules.admin_ui.shared_ui import apply_shared_ui
    from modules.admin_ui.templates import DOCS_HTML
    out = apply_shared_ui(DOCS_HTML)
    return (out
            .replace('{{LANG}}', PAGE_LANG)
            .replace('{{TITLE}}', _esc(title))
            .replace('{{VERSION}}', _esc(FRAMEWORK_VERSION))
            .replace('{{LOGIN_ENTRY}}', _LOGIN_BLOCK)
            .replace('{{CRUMBS}}', crumbs_html)
            .replace('{{SIDEBAR}}', sidebar_html)
            .replace('{{TOC}}', toc_html)
            .replace('{{MAIN}}', main_html))


def _chapter_card_html(ch):
    desc = '<p class="xdesc">%s</p>' % _esc(ch['blurb']) if ch.get('blurb') else ''
    return (
        '<a class="xcard" href="%s/framework/%s">'
        '<span class="xname">%s</span>'
        '%s'
        '<span class="xmore">阅读文档 →</span>'
        '</a>'
    ) % (DOCS_HOME, _esc(ch['slug']), _esc(ch['title']), desc)


def render_index(data, include_groups=True):
    chapters = data.get('chapters') or []
    cards = data['cards']
    chapter_cards = ''.join(_chapter_card_html(ch) for ch in chapters)
    if not chapter_cards:
        chapter_cards = '<p class="empty">还没有框架文档</p>'
    cards_html = ''.join(_card_html(c, include_groups) for c in cards)
    if not cards_html:
        cards_html = '<p class="empty">当前没有正在运行的插件</p>'
    main = (
        '<div class="kicker">框架文档</div>'
        '<article class="md">%s</article>'
        '<section class="plugins" id="framework-index">'
        '<div class="secbar"><span class="secbar-t">框架文档</span>'
        '<span class="secbar-c">共 %d 篇</span></div>'
        '<div class="grid">%s</div>'
        '</section>'
        '<section class="plugins" id="plugin-index">'
        '<div class="secbar"><span class="secbar-t">插件文档</span>'
        '<span class="secbar-c">共 %d 个在运行</span></div>'
        '<div class="grid">%s</div>'
        '</section>'
    ) % (data['project_intro_html'], len(chapters), chapter_cards,
         len(cards), cards_html)
    toc_items = [
        {'level': 2, 'id': 'framework-index', 'text': '框架文档'},
        {'level': 2, 'id': 'plugin-index', 'text': '插件文档'},
    ]
    return _page_shell('文档 · eInkViews', '<span class="cur">文档</span>',
                       _file_tree(chapters, cards, 'index'), _toc_html(toc_items), main)


def render_chapter(chapter, data):
    title = chapter['title']
    body = chapter.get('html') or '<p class="empty">本章节暂无内容。</p>'
    main = ('<div class="kicker">框架文档</div>'
            '<h1 class="doc-h1">%s</h1>'
            '<article class="md">%s</article>') % (_esc(title), body)
    toc_items = _toc_items(chapter.get('toc'))
    crumbs = ('<a class="lnk" href="%s">文档</a><span class="sep">/</span>'
              '<a class="lnk" href="%s#framework-index">框架文档</a><span class="sep">/</span>'
              '<span class="cur">%s</span>' % (DOCS_HOME, DOCS_HOME, _esc(title)))
    return _page_shell(title + ' · 框架文档 · eInkViews', crumbs,
                       _file_tree(data.get('chapters') or [], data['cards'],
                                  'chapter:' + chapter['slug']),
                       _toc_html(toc_items), main)


def render_plugin(card, data, include_groups=True):
    name = card['name']
    meta_parts = [p for p in (card['version'], card['author'],
                              '%d 条路由' % len(card['routes'])) if p]
    groups_html = ''
    if include_groups:
        groups_html = ('<div class="pgroups"><span class="pgroups-k">可用用户组</span>'
                       '<div class="ptags">%s</div></div>' % _tags_html(card))
    route_html = ''.join(_route_html(r, name) for r in card['routes'])
    if not route_html:
        route_html = '<div class="none">暂无可用路由</div>'
    param_html = ''.join('<span class="pmk">%s</span>' % _esc(k) for k in card['params'])
    if not param_html:
        param_html = '<div class="none">无自定义参数</div>'
    docs_html = card['readme_html'] or '<p class="empty">该插件还没有提供文档。</p>'
    main = (
        '<header class="doc-head" id="overview">'
        '<div class="kicker">插件文档</div>'
        '<h1 class="doc-h1">%s</h1>'
        '<p class="pmeta">%s</p>'
        '%s'
        '</header>'
        '<section class="doc-region" id="routes-params">'
        '<h2 class="region-title">路由与参数</h2>'
        '<div class="sec">路由</div>%s'
        '<div class="sec">插件参数</div><div class="pmrow">%s</div>'
        '</section>'
        '<section class="doc-region" id="doc-body">'
        '<article class="md">%s</article>'
        '</section>'
    ) % (_esc(name), _esc(' · '.join(meta_parts)),
         groups_html, route_html, param_html, docs_html)
    crumbs = ('<a href="%s">文档</a><span class="sep">/</span>'
              '<a href="%s#plugin-index">插件文档</a><span class="sep">/</span>'
              '<span class="cur">%s</span>' % (DOCS_HOME, DOCS_HOME, _esc(name)))
    toc_items = _toc_items(card['readme_toc'],
                           prepend=[{'level': 2, 'id': 'routes-params', 'text': '路由与参数'}])
    title = '%s · 文档 · eInkViews' % name
    return _page_shell(title, crumbs,
                       _file_tree(data.get('chapters') or [], data['cards'], name),
                       _toc_html(toc_items), main)


def _strip_local_blocks(text):
    def _repl(match):
        return '' if match.group('name') in _LOCAL_ONLY_BLOCKS else match.group(0)
    return _LOCAL_ONLY_BLOCK_RE.sub(_repl, text)


# ---------------------------------------------------------------- 本地增量构建

_lock = threading.Lock()
_runtime = {}          # out_dir -> {'manifest': dict, 'gen': int}
_code_version_cache = None


def _code_version():
    """生成器版本：构建代码 / 模板 / 共享令牌与共享样式 / logo / 主题脚本 任一变化都会变。"""
    global _code_version_cache
    if _code_version_cache is not None:
        return _code_version_cache
    here = os.path.dirname(os.path.abspath(__file__))
    ui = os.path.join(PROJECT_ROOT, 'modules', 'admin_ui')
    files = [
        os.path.join(here, 'builder.py'),
        os.path.join(here, 'render.py'),
        os.path.join(ui, 'html', 'docs.html'),
        os.path.join(ui, 'css', 'shared.tokens.css'),
        os.path.join(ui, 'css', 'shared.ui.css'),
        os.path.join(ui, 'misc', 'logo.svg'),
        os.path.join(ui, 'misc', 'theme.init.html'),
    ]
    h = hashlib.sha256()
    for path in files:
        h.update(os.path.basename(path).encode('utf-8'))
        try:
            with open(path, 'rb') as f:
                h.update(f.read())
        except OSError:
            h.update(b'\x00missing')
    try:
        from modules.app_core import FRAMEWORK_VERSION
        h.update(FRAMEWORK_VERSION.encode('utf-8'))
    except Exception:
        h.update(b'\x00version')
    _code_version_cache = h.hexdigest()[:20]
    return _code_version_cache


def _current_generation():
    try:
        from modules.plugins.plugin_loader import plugin_generation
        return plugin_generation()
    except Exception:
        return 0


def _load_manifest(path):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


def _write_if_changed(path, text):
    """内容逐字节一致时不碰盘（避免反复重启刷 mtime）→ 是否真的写了"""
    payload = text.encode('utf-8')
    try:
        with open(path, 'rb') as f:
            if f.read() == payload:
                return False
    except OSError:
        pass
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(payload)
    os.replace(tmp, path)
    return True


def _source_matches(entry, path):
    if not entry:
        return False
    cur = _stat_meta(path)
    return (entry.get('mtime_ns') == cur['mtime_ns']
            and entry.get('size') == cur['size'])


def _fast_ok(manifest, state, include_plugins, include_groups):
    """请求热路径的廉价校验：生成器版本 / 选项 / README 时间戳 / 启用插件集合。"""
    if not manifest or manifest.get('gen') != _code_version():
        return False
    if manifest.get('lang') != PAGE_LANG:
        return False
    if bool(manifest.get('include_plugins')) != bool(include_plugins):
        return False
    if bool(manifest.get('include_groups')) != bool(include_groups):
        return False
    if not _source_matches(manifest.get('project'), README_PATH):
        return False
    if not _source_matches(manifest.get('cli'), CLI_PATH):
        return False
    plugins = manifest.get('plugins') or {}
    enabled = _enabled_plugin_names(state) if include_plugins else set()
    if set(plugins) != enabled:
        return False
    for name, entry in plugins.items():
        if not _source_matches(entry, _plugin_readme_path(name)):
            return False
    return True


def _rebuild(data, out, manifest, manifest_path, gen, include_plugins, include_groups):
    code = _code_version()
    cards = data['cards']
    chapters = data.get('chapters') or []
    old_keys = (manifest or {}).get('page_keys') or {}

    chapter_sig = [[c['slug'], c['title'], c['blurb'], c['sha256']] for c in chapters]
    card_sig = [[c['name'], c['sig']] for c in cards]
    index_key = hashlib.sha256(json.dumps({
        'code': code,
        'project': data['project_meta']['sha256'],
        'cli': data['cli_meta']['sha256'],
        'chapters': chapter_sig,
        'cards': card_sig,
    }, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()
    page_keys = {'index.html': index_key}
    for ch in chapters:
        page_keys['framework/%s.html' % ch['slug']] = hashlib.sha256(json.dumps({
            'code': code,
            'project': data['project_meta']['sha256'],
            'cli': data['cli_meta']['sha256'],
            'chapter': [ch['slug'], ch['title'], ch['sha256']],
            'cards': card_sig,
        }, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()
    for card in cards:
        page_keys['plugins/%s.html' % card['name']] = hashlib.sha256(json.dumps({
            'code': code, 'card': card['sig'],
            'project': data['project_meta']['sha256'],
            'chapters': [[c['slug'], c['title']] for c in chapters],
        }, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()

    built = []
    rendered = {}
    for rel, key in page_keys.items():
        target = os.path.join(out, *rel.split('/'))
        if old_keys.get(rel) == key and os.path.isfile(target):
            continue
        if rel == 'index.html':
            rendered[rel] = render_index(data, include_groups)
        elif rel.startswith('framework/'):
            slug = rel[len('framework/'):-len('.html')]
            chapter = next(c for c in chapters if c['slug'] == slug)
            rendered[rel] = render_chapter(chapter, data)
        else:
            name = rel[len('plugins/'):-len('.html')]
            card = next(c for c in cards if c['name'] == name)
            rendered[rel] = render_plugin(card, data, include_groups)
    for rel, content in rendered.items():
        target = os.path.join(out, *rel.split('/'))
        if _write_if_changed(target, content):
            built.append(rel)

    removed = []
    for rel in old_keys:
        if rel in page_keys:
            continue
        target = os.path.join(out, *rel.split('/'))
        try:
            if os.path.isfile(target):
                os.remove(target)
                removed.append(rel)
        except OSError:
            pass
    for sub in ('plugins', 'framework'):
        sdir = os.path.join(out, sub)
        try:
            if os.path.isdir(sdir) and not os.listdir(sdir):
                os.rmdir(sdir)
        except OSError:
            pass
    # 旧版静态 `cli.html` 已被 `framework/cli.html` 取代，顺手清掉避免残留旧页
    legacy_cli = os.path.join(out, 'cli.html')
    try:
        if os.path.isfile(legacy_cli):
            os.remove(legacy_cli)
            removed.append('cli.html')
    except OSError:
        pass

    new_manifest = {
        'gen': code,
        'lang': PAGE_LANG,
        'include_plugins': bool(include_plugins),
        'include_groups': bool(include_groups),
        'project': {'sha256': data['project_meta']['sha256'],
                    **_stat_meta(README_PATH)},
        'cli': {'sha256': data['cli_meta']['sha256'], **_stat_meta(CLI_PATH)},
        'plugins': {c['name']: {'sha256': c['readme_sha'],
                                **_stat_meta(_plugin_readme_path(c['name']))}
                    for c in cards},
        'page_keys': page_keys,
    }
    if manifest != new_manifest:
        _write_if_changed(manifest_path, json.dumps(new_manifest, ensure_ascii=False,
                                                    sort_keys=True, indent=1))
    _runtime[out] = {'manifest': new_manifest, 'gen': gen}
    return {'built': built, 'removed': removed, 'pages': len(page_keys),
            'skipped': not built and not removed}


def ensure(state, out_dir=None, include_plugins=True, include_groups=True, force=False):
    """把 `out_dir` 的文档站刷到与当前数据一致（增量，无变化零写盘）。

    返回 `{'built': [...], 'removed': [...], 'pages': n, 'skipped': bool}`。
    `force=True` 跳过热路径缓存做一次完整核对（启动时 / 权限变更打脏标记后调用）。
    """
    out = os.path.abspath(out_dir or LOCAL_OUT_DIR)
    manifest_path = os.path.join(out, MANIFEST_NAME)
    with _lock:
        gen = _current_generation()
        rt = _runtime.get(out)
        manifest = rt['manifest'] if rt else _load_manifest(manifest_path)
        if (not force and rt is not None and rt.get('gen') == gen
                and _fast_ok(manifest, state, include_plugins, include_groups)):
            return {'built': [], 'removed': [], 'pages': len(manifest.get('page_keys', {})),
                    'skipped': True}
        data = collect_data(state, include_plugins=include_plugins,
                            include_groups=include_groups)
        return _rebuild(data, out, manifest, manifest_path, gen,
                        include_plugins, include_groups)


# ---------------------------------------------------------------- Vercel 构建期静态产物

def generate_static(live=False, out_dir=None):
    """在构建机上生成静态文档页到 `out_dir`（默认 `public/docs`）。

    `live=False` 只产出不含插件列表的占位兜底 `index.html`；`live=True` 铺当前仓库里的
    全部启用插件文档（`index.html` + `plugins/<name>.html`），并清掉过期的插件页。
    静态页不渲染「可用用户组」（没有运行实例的数据库）。
    """
    from modules.app_core import create_app
    app = create_app(mode='vercel')[0]
    out = os.path.abspath(out_dir or STATIC_OUT_DIR)
    data = collect_data(app.state, include_plugins=live, include_groups=False)
    pages = {'index.html': _strip_local_blocks(render_index(data, include_groups=False))}
    for ch in data.get('chapters') or []:
        pages['framework/%s.html' % ch['slug']] = _strip_local_blocks(
            render_chapter(ch, data))
    if live:
        for card in data['cards']:
            pages['plugins/%s.html' % card['name']] = _strip_local_blocks(
                render_plugin(card, data, include_groups=False))

    written = []
    for rel, content in pages.items():
        target = os.path.join(out, *rel.split('/'))
        if _write_if_changed(target, content):
            written.append(rel)
    removed = []
    for sub in ('plugins', 'framework'):
        sdir = os.path.join(out, sub)
        if os.path.isdir(sdir):
            keep = {rel.split('/', 1)[1] for rel in pages if rel.startswith(sub + '/')}
            for fn in sorted(os.listdir(sdir)):
                if fn.endswith('.html') and fn not in keep:
                    try:
                        os.remove(os.path.join(sdir, fn))
                        removed.append(sub + '/' + fn)
                    except OSError:
                        pass
            try:
                if not os.listdir(sdir):
                    os.rmdir(sdir)
            except OSError:
                pass
    legacy_cli = os.path.join(out, 'cli.html')
    try:
        if os.path.isfile(legacy_cli):
            os.remove(legacy_cli)
            removed.append('cli.html')
    except OSError:
        pass
    return {'written': written, 'removed': removed, 'pages': len(pages), 'out': out}


def main(argv=None):
    parser = argparse.ArgumentParser(description='生成文档站静态页（Vercel 构建期用）')
    parser.add_argument('--live', action='store_true',
                        help='铺真实插件文档；默认只生成不含插件列表的占位兜底页')
    parser.add_argument('--out', default=STATIC_OUT_DIR,
                        help='输出目录（默认 public/docs）')
    args = parser.parse_args(argv)
    info = generate_static(live=args.live, out_dir=args.out)
    out = info['out']
    rel = os.path.relpath(out, PROJECT_ROOT) if out.startswith(PROJECT_ROOT) else out
    if info['written'] or info['removed']:
        sys.stdout.write('文档站已生成: %s（%d 页，写入 %d，移除 %d）\n'
                         % (rel, info['pages'], len(info['written']), len(info['removed'])))
    else:
        sys.stdout.write('文档站已是最新: %s（%d 页）\n' % (rel, info['pages']))
    return 0


if __name__ == '__main__':
    sys.exit(main())