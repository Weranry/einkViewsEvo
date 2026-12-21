"""color_test_4c 视图共用绘图原语（非尺寸辅助模块）。

版面美观度来自视觉对齐：PIL 默认按字身框（advance）定位，CJK 与数字的字身框、
墨迹框差一两个像素，直接 `draw.text` 会出现「看起来没对齐」。这里的落位函数
统一按**墨迹包围盒**计算，两个视图共用同一套口径。

调色板 `bwry` 的索引：0 白 / 1 黑 / 2 红 / 3 黄。
"""
import re

from modules.generate_views.font_loader import get_font, get_root_font_path

PALETTE_KEY = 'bwry'
WHITE, BLACK, RED, YELLOW = 0, 1, 2, 3
SWATCHES = (WHITE, BLACK, RED, YELLOW)


def load_icon_font(size):
    return get_font(size, get_root_font_path('MeteoconsMono.ttf'))


def text_size(draw, text, font):
    """墨迹视觉尺寸 (宽, 高)"""
    bbox = draw.textbbox((0, 0), str(text), font=font)
    return bbox[2] - bbox[0], bbox[3] - bbox[1]


def ink_width(draw, text, font):
    """墨迹宽度（与落位同一口径）"""
    return text_size(draw, text, font)[0]


def draw_at(draw, xy, text, font, fill=BLACK):
    """按墨迹左上角落位，返回 (w, h)"""
    text = str(text)
    bbox = draw.textbbox((0, 0), text, font=font)
    w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text((xy[0] - bbox[0], xy[1] - bbox[1]), text, fill=fill, font=font)
    return w, h


def fit_text(draw, text, font, max_width):
    """超宽时逐字截断并补省略号"""
    text = str(text)
    if ink_width(draw, text, font) <= max_width:
        return text
    while text and ink_width(draw, text + '…', font) > max_width:
        text = text[:-1]
    return (text + '…') if text else '…'


def draw_right(draw, right_x, y, text, font, fill=BLACK, max_width=None):
    """右对齐：墨迹右缘贴 right_x"""
    text = str(text)
    if max_width:
        text = fit_text(draw, text, font, max_width)
    w, h = text_size(draw, text, font)
    draw_at(draw, (right_x - w, y), text, font, fill)
    return w, h


def draw_centered(draw, cx, y, text, font, fill=BLACK, max_width=None):
    """水平居中于 cx"""
    text = str(text)
    if max_width:
        text = fit_text(draw, text, font, max_width)
    w, h = text_size(draw, text, font)
    draw_at(draw, (cx - w // 2, y), text, font, fill)
    return w, h


# 中文标点禁则：这些字符不能出现在行首 / 行尾
_NO_LINE_START = set('，。、；：！？）】》」』”’·…,.;:?!)]}%‰℃°')
_NO_LINE_END = set('（【《「『“‘([{')


def _apply_kinsoku(draw, lines, font, max_width):
    """把行首禁则字符上提、行尾开引号下移，避免标点孤悬在行首／行尾。

    只做一次相邻行的字符交换，且上提前后都检查行宽——排版容错优先于绝对不越界。
    """
    index = 1
    while index < len(lines):
        line = lines[index]
        if not line:
            lines.pop(index)
            continue
        prev = lines[index - 1]
        if line[0] in _NO_LINE_START and len(prev) > 1:
            candidate = prev[-1] + line
            if ink_width(draw, candidate, font) <= max_width + 0.5:
                lines[index] = candidate
                lines[index - 1] = prev[:-1]
                prev = lines[index - 1]
        if prev and prev[-1] in _NO_LINE_END:
            candidate = prev[-1] + lines[index]
            if ink_width(draw, candidate, font) <= max_width + 0.5:
                lines[index] = candidate
                lines[index - 1] = prev[:-1]
        index += 1
    return [line for line in lines if line]


# 断行单位：连续的拉丁字母 / 数字算一个词（不把 Driver 拆成 Driv+er），其余逐字
_TOKEN_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._+\-]*|\s+|.', re.S)


def wrap_text(draw, text, font, max_width, max_lines=0):
    """按「词 / 字」贪心折行；max_lines 超限时在末行补省略号。

    中文逐字断行，英文与数字按整词断行——榜单标题里常见 `Skydive`、`Node.js`，
    逐字断会把单词劈成两半。
    """
    lines, line = [], ''
    for token in _TOKEN_RE.findall(str(text)):
        if token.isspace():
            if not line:
                continue
            candidate = line + ' '
            if ink_width(draw, candidate, font) <= max_width + 0.5:
                line = candidate
            else:
                lines.append(line.rstrip())
                line = ''
            continue

        candidate = line + token
        if ink_width(draw, candidate, font) <= max_width + 0.5:
            line = candidate
            continue
        if line:
            lines.append(line.rstrip())
            line = ''

        if ink_width(draw, token, font) <= max_width + 0.5:
            line = token
            continue
        # 单个词比整行还宽：退回逐字拆
        for char in token:
            candidate = line + char
            if line and ink_width(draw, candidate, font) > max_width + 0.5:
                lines.append(line)
                line = char
            else:
                line = candidate
    if line:
        lines.append(line.rstrip())
    lines = _apply_kinsoku(draw, lines, font, max_width)
    if max_lines and len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = fit_text(draw, lines[-1] + '…', font, max_width)
    return lines


def _splits_word(lines):
    """相邻两行是否把拉丁单词劈成两半（上一行以字母/数字结尾、下一行以字母/数字开头）"""
    for prev, cur in zip(lines, lines[1:]):
        if prev and cur and prev[-1].isascii() and prev[-1].isalnum() \
                and cur[0].isascii() and cur[0].isalnum():
            return True
    return False


def wrap_balanced(draw, text, font, max_width, max_lines=0):
    """均衡折行：行数不变的前提下收窄行宽，消除「末行只剩一个字」的孤字。

    在 [1, max_width] 上二分出「仍能得到同样行数」的最小行宽，再用它折行——
    5/5/4 这种均匀断行比 6/6/2 稳定得多。超出行数上限时退回普通折行 + 省略号。
    """
    full = wrap_text(draw, text, font, max_width)
    if max_lines and len(full) > max_lines:
        return wrap_text(draw, text, font, max_width, max_lines)
    if len(full) <= 1:
        return full

    target = len(full)
    low, high = 1, max_width
    best = max_width
    while low <= high:
        mid = (low + high) // 2
        if len(wrap_text(draw, text, font, mid)) <= target:
            best = mid
            high = mid - 1
        else:
            low = mid + 1
    # 收窄后重新折一次，再按原行宽做一遍禁则修正：均衡用的是窄行宽，
    # 标点上提往往需要更宽的上限空间，这里用 max_width 收尾才不会漏掉
    balanced = _apply_kinsoku(draw, wrap_text(draw, text, font, best), font, max_width)
    # 收窄行宽把英文单词劈成两半时，宁可放弃均衡也不破坏单词
    if _splits_word(balanced) and not _splits_word(full):
        return full
    return balanced


def _icon_ink(draw, glyph, font):
    """图标的真实墨迹尺寸与绘制偏移 (w, h, ox, oy)"""
    em = draw.textbbox((0, 0), glyph, font=font)
    ink = font.getmask(glyph, mode='L').getbbox()
    if not ink:
        return 0, 0, em[0], em[1]
    return ink[2] - ink[0], ink[3] - ink[1], em[0] + ink[0], em[1] + ink[1]


def draw_icon(draw, cx, cy, glyph, font, fill=BLACK):
    """图标按真实墨迹居中，并把最长边缩放到字号——消除各字形视觉大小差异"""
    glyph = str(glyph)
    size = getattr(font, 'size', None)
    if size:
        w, h, _, _ = _icon_ink(draw, glyph, font)
        max_dim = max(w, h)
        if max_dim:
            scaled = max(1, int(round(size * size / max_dim)))
            if abs(scaled - size) > 1:
                font = load_icon_font(scaled)
    w, h, ox, oy = _icon_ink(draw, glyph, font)
    draw.text((cx - w // 2 - ox, cy - h // 2 - oy), glyph, fill=fill, font=font)
    return w, h


def hline(draw, y, x0, x1, width=1, fill=BLACK):
    draw.line((x0, y, x1, y), fill=fill, width=width)


def dashed_hline(draw, y, x0, x1, dash=6, gap=4, width=1, fill=BLACK):
    """虚线基准线：比实线弱一档，用来托住柱状图而不抢分隔线的视觉重量"""
    x = x0
    while x < x1:
        draw.line((x, y, min(x + dash, x1), y), fill=fill, width=width)
        x += dash + gap


def vline(draw, x, y0, y1, width=1, fill=BLACK):
    draw.line((x, y0, x, y1), fill=fill, width=width)


def draw_badge(draw, x, y, size, text, font, bg=BLACK, fg=WHITE):
    """实心方块序号：底色 + 反色文字，文字按墨迹居中"""
    draw.rectangle([x, y, x + size - 1, y + size - 1], fill=bg)
    w, h = text_size(draw, text, font)
    draw_at(draw, (x + (size - w) // 2, y + (size - h) // 2), text, font, fg)


def swatch_strip(draw, x0, y0, x1, y1, colors=SWATCHES):
    """四色校验色条：等分填色 + 1px 黑边，兼作版面底部压条"""
    count = len(colors)
    span = x1 - x0
    for index, color in enumerate(colors):
        left = x0 + round(span * index / count)
        right = x0 + round(span * (index + 1) / count) - 1
        draw.rectangle([left, y0, right, y1], fill=color)
    draw.rectangle([x0, y0, x1, y1], outline=BLACK, width=1)
