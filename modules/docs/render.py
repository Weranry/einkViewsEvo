"""文档站用的 Markdown → HTML 渲染（构建期完成，页面里不带 JS）。

- 关闭原始 HTML：README 虽然来自仓库，仍按不可信输入处理，直出的 HTML 一律转义；
- 标题自动生成锚点 id，并收集 h1–h3 目录（侧边栏的「项目文档」子项用它）；
- 外链补 target=_blank；相对文件链接改写成 GitHub 仓库地址，避免在 /docs 下点出 404。
"""
import re

from markdown_it import MarkdownIt

_REPO_BLOB_BASE = 'https://github.com/Weranry/eInkViewsEvo/blob/main/'
_SLUG_STRIP_RE = re.compile(r'[^\w\u4e00-\u9fff\s-]', re.UNICODE)
_SLUG_SPACE_RE = re.compile(r'[\s]+')


def _make_parser():
    return (MarkdownIt('commonmark', {'html': False, 'linkify': False, 'typographer': False})
            .enable(['table', 'strikethrough']))


def _slugify(text):
    s = (text or '').strip().lower()
    s = _SLUG_STRIP_RE.sub('', s)
    s = _SLUG_SPACE_RE.sub('-', s).strip('-')
    return s or 'section'


def _inline_text(inline):
    if inline is None:
        return ''
    parts = []
    for child in (inline.children or []):
        if child.type in ('text', 'code_inline'):
            parts.append(child.content)
        elif child.type in ('softbreak', 'hardbreak'):
            parts.append(' ')
    return ''.join(parts).strip()


def _add_table_labels(tokens):
    """给表体单元格补 data-label（表头文字），供窄屏把表格行渲染成卡片。"""
    headers = []
    in_head = False
    in_body = False
    col = 0
    for i, tok in enumerate(tokens):
        if tok.type == 'table_open':
            headers = []
        elif tok.type == 'thead_open':
            in_head = True
        elif tok.type == 'thead_close':
            in_head = False
        elif tok.type == 'tbody_open':
            in_body = True
            col = 0
        elif tok.type == 'tbody_close':
            in_body = False
        elif tok.type == 'tr_open':
            col = 0
        elif in_head and tok.type == 'th_open':
            nxt = tokens[i + 1] if i + 1 < len(tokens) else None
            headers.append(_inline_text(nxt if nxt is not None and nxt.type == 'inline' else None))
        elif in_body and tok.type == 'td_open':
            if col < len(headers) and headers[col]:
                tok.attrSet('data-label', headers[col])
            col += 1


def render_markdown(text):
    """→ `(html, toc)`；toc 只收 h1–h3，元素为 `{'level', 'id', 'text'}`。"""
    md = _make_parser()
    tokens = md.parse(text or '')
    seen = {}
    toc = []
    for i, tok in enumerate(tokens):
        if tok.type == 'heading_open':
            title = _inline_text(tokens[i + 1] if i + 1 < len(tokens) else None)
            base = _slugify(title)
            count = seen.get(base, 0)
            seen[base] = count + 1
            slug = base if count == 0 else '%s-%d' % (base, count)
            tok.attrSet('id', slug)
            tag = tok.tag or ''
            level = int(tag[1:]) if len(tag) == 2 and tag[0] == 'h' and tag[1].isdigit() else 0
            if 1 <= level <= 3 and title:
                toc.append({'level': level, 'id': slug, 'text': title})
        elif tok.type == 'link_open':
            href = tok.attrGet('href') or ''
            if href.startswith(('http://', 'https://', 'mailto:')):
                tok.attrSet('target', '_blank')
                tok.attrSet('rel', 'noopener noreferrer')
            elif href and not href.startswith(('#', '/')):
                path, _, frag = href.partition('#')
                if path:
                    new_href = _REPO_BLOB_BASE + path.lstrip('./')
                    if frag:
                        new_href += '#' + frag
                    tok.attrSet('href', new_href)
                    tok.attrSet('target', '_blank')
                    tok.attrSet('rel', 'noopener noreferrer')
    _add_table_labels(tokens)
    html = md.renderer.render(tokens, md.options, {})
    html = re.sub(r'(<table>.*?</table>)', r'<div class="table-wrap">\1</div>', html, flags=re.S)
    return html, toc