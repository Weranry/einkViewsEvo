"""Miniflux 视图共用排版工具：字体、测量、折行、相对时间、二维码与条形图。

三个视图（未读列表 / 最新未读 / 订阅统计）共用同一套测量与折行口径，
避免同一个标题在列表里截断得合理、在详情里却溢出画布。
折行按「词元」推进：英文/数字串保持完整，中文逐字断行，并避免标点出现在行首。
"""
import re

from modules.generate_views.font_loader import get_font, get_root_font_path
from modules.generate_views.qrcode_util import generate_qrcode
from modules.utils.timezone import convert_utc_to_local

from ..lib.fetcher import parse_published_at

FONT_PATH = get_root_font_path('font.ttf')

WEEKDAYS = ('周一', '周二', '周三', '周四', '周五', '周六', '周日')

_NO_LINE_START = set('，。、；：？！…—·）》」』】”’%,.;:?!)]}')
_NO_LINE_END = set('（《「『【“‘([{')
_TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:[.\-'’][A-Za-z0-9]+)*|[ \t]+|[\s\S]")


def measure_width(draw, text, font):
    """统一用 textbbox 量文本宽度（框架要求，禁止 textlength）。"""
    bbox = draw.textbbox((0, 0), text, font=font)
    return bbox[2] - bbox[0]


def _width_for(index, width, narrow_width, narrow_after_index):
    if narrow_width and narrow_after_index is not None and index >= narrow_after_index:
        return narrow_width
    return width


def flow_wrap(draw, text, font, width, narrow_width=None, narrow_after_index=None):
    """折行；从第 narrow_after_index 行起改用 narrow_width（用于避让二维码）。"""
    lines, line = [], ''
    for token in _TOKEN_RE.findall(text or ''):
        if token.isspace():
            if line and not line.endswith(' '):
                if measure_width(draw, line + ' ', font) <= _width_for(
                        len(lines), width, narrow_width, narrow_after_index):
                    line += ' '
            continue
        line_width = _width_for(len(lines), width, narrow_width, narrow_after_index)
        candidate = line + token
        if measure_width(draw, candidate, font) <= line_width:
            line = candidate
            continue
        if not line:
            # 单个词元比整行还宽（超长英文/数字串）：退化成逐字符切
            for char in token:
                line_width = _width_for(len(lines), width, narrow_width, narrow_after_index)
                if line and measure_width(draw, line + char, font) > line_width:
                    lines.append(line)
                    line = char
                else:
                    line += char
            continue
        stripped = line.rstrip()
        if token in _NO_LINE_START:
            # 标点不能出现在行首：把上一行最后一个实字符一起带下来。
            # 先 rstrip：正文里的空格跟在句号前时，不能让空格充当「最后一个字符」。
            if not stripped:
                line = token
                continue
            carry = stripped[-1]
            head = stripped[:-1].rstrip()
            if head:
                lines.append(head)
            line = carry + token
            if measure_width(draw, line, font) > _width_for(
                    len(lines), width, narrow_width, narrow_after_index):
                lines.append(carry)
                line = token
        elif stripped and stripped[-1] in _NO_LINE_END:
            # 开引号/开括号不能留在行尾
            carry = stripped[-1]
            head = stripped[:-1].rstrip()
            if head:
                lines.append(head)
            line = carry + token
        else:
            lines.append(stripped)
            line = token
    if line.strip():
        lines.append(line.rstrip())
    return lines


def wrap_text(draw, text, font, max_width):
    return flow_wrap(draw, text, font, max_width)


def _clip(draw, text, font, max_width):
    """强制裁到 max_width 内并补省略号（调用方已确认文本超宽 / 被截断）。"""
    text = (text or '').rstrip()
    if max_width <= 0:
        return '…'
    while text and measure_width(draw, text + '…', font) > max_width:
        text = text[:-1].rstrip()
    return f'{text}…' if text else '…'


def ellipsize(draw, text, font, max_width):
    """把 text 裁到 max_width 内；本来放得下就原样返回，不画蛇添足加省略号。"""
    text = (text or '').rstrip()
    if max_width <= 0:
        return ''
    if measure_width(draw, text, font) <= max_width:
        return text
    return _clip(draw, text, font, max_width)


def draw_wrapped(draw, text, x, y, width, font, line_h, max_lines, fill=1):
    """折行绘制文本，最多 max_lines 行；超出时最后一行补省略号。"""
    lines = wrap_text(draw, text, font, width)
    if not lines:
        return y
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = _clip(draw, lines[-1], font, width)
    # 中文标题折行后只剩一个孤字很难看：从上一行借一个汉字下来（英文不动，
    # 否则会把单词拆开）
    if len(lines) > 1 and len(lines[-1]) == 1 and len(lines[-2]) > 1:
        carry = lines[-2][-1]
        if ord(carry) > 127:
            lines[-1] = carry + lines[-1]
            lines[-2] = lines[-2][:-1].rstrip()
    for line in lines:
        draw.text((x, y), line, font=font, fill=fill)
        y += line_h
    return y


def draw_flow_text(draw, text, x, y, width, bottom, font, line_h,
                   narrow_width=None, narrow_top=None, gap=6, fill=1):
    """画折行正文；进入二维码所在高度后把行宽收窄到 narrow_width，避免压字。"""
    narrow_after_index = None
    if narrow_width and narrow_top is not None:
        available = narrow_top - gap - y
        narrow_after_index = 0 if available <= 0 else int(available // line_h)

    lines = flow_wrap(draw, text, font, width, narrow_width, narrow_after_index)
    if not lines:
        return y
    allowed = int((bottom - y) // line_h)
    if allowed <= 0:
        return y
    if len(lines) > allowed:
        lines = lines[:allowed]
        last_width = _width_for(allowed - 1, width, narrow_width, narrow_after_index)
        lines[-1] = _clip(draw, lines[-1], font, last_width)
    for line in lines:
        draw.text((x, y), line, font=font, fill=fill)
        y += line_h
    return y


def entry_local_time(entry, tz):
    """条目发布时间 → 插件时区的 naive datetime；解析失败返回 None。"""
    dt = parse_published_at((entry or {}).get('published_at'))
    if dt is None:
        return None
    return convert_utc_to_local(dt, tz)


def relative_time(dt_local, now):
    """本地时间 → 紧凑相对时间：刚刚 / 5分 / 3时 / 2天 / 09-28。"""
    if dt_local is None:
        return ''
    seconds = (now - dt_local).total_seconds()
    if seconds < 60:
        return '刚刚'
    minutes = int(seconds // 60)
    if minutes < 60:
        return f'{minutes}分'
    hours = minutes // 60
    if hours < 24:
        return f'{hours}时'
    days = hours // 24
    if days < 7:
        return f'{days}天'
    return dt_local.strftime('%m-%d')


def date_text(now):
    return f'{now.month}月{now.day}日 {WEEKDAYS[now.weekday()]}'


def clock_text(dt_local):
    return dt_local.strftime('%m-%d %H:%M') if dt_local else ''


def draw_empty(draw, width, height, title='全部已读', subtitle='没有未读文章'):
    """空列表兜底：居中一句主文案 + 一句说明。"""
    head_font = get_font(32, FONT_PATH)
    body_font = get_font(16, FONT_PATH)
    head_w = measure_width(draw, title, head_font)
    draw.text(((width - head_w) // 2, height // 2 - 32), title, font=head_font, fill=1)
    sub_w = measure_width(draw, subtitle, body_font)
    draw.text(((width - sub_w) // 2, height // 2 + 8), subtitle, font=body_font, fill=1)


def draw_bar(draw, x, y, width, height, ratio):
    """空心条形图：外框黑线，内部按比例填黑，白底不吞背景。"""
    ratio = max(0.0, min(1.0, ratio))
    draw.rectangle([x, y, x + width - 1, y + height - 1], outline=1, fill=0)
    inner = int((width - 2) * ratio)
    if inner > 0:
        draw.rectangle([x + 1, y + 1, x + inner, y + height - 2], fill=1)


def paste_qr(canvas, url, size, x, y):
    """把文章链接画成二维码贴到 P 模式画布。

    只把黑色模块用蒙版贴上去，白色模块留画布底色：直接把 L 图 paste 到 P 图
    会走灰度→调色板转换，0 和 1 都会落到黑色索引，整块二维码变成黑方块。
    """
    if not url:
        return
    # 颜色必须用名字/RGB 元组：传 0/255 这两个整数会让 qrcode 生成出灰底（76）的调色板
    qr_img = generate_qrcode(url, box_size=3, border=1,
                             fill_color='black', back_color='white')
    qr_img = qr_img.resize((size, size), resample=0)  # 0 = NEAREST，杜绝杂色
    mask = qr_img.point(lambda value: 255 if value < 128 else 0).convert('1')
    canvas.paste(1, (x, y), mask)
