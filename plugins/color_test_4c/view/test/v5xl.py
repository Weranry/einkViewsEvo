"""V5XL（272×792，竖屏）热榜：页头 + 榜首大卡 + 榜单 + 四色校验色条。

尺寸键 `v5xl` 是插件自定义的非标准尺寸：画布用框架 `create_custom_canvas` 按
`WIDTH` / `HEIGHT` 自建；框架扫描视图时读这两个常量，设备上报 272×792 即可反查
到本尺寸键（标准尺寸不在 `canvas_factory.SIZES` 里才需要声明）。

版式口径：字号只取 16 / 32 / 48 三档；红色只给榜首序号与前三名序号块，黄色只做
榜首卡的左侧定位带，其余全部黑白——保证 `cmode` 降到黑白时层级依旧成立。
"""
from modules.generate_views.canvas_factory import create_custom_canvas, finalize_image_common
from modules.generate_views.font_loader import get_font, get_root_font_path
from modules.utils.timezone import now_in_timezone

from ...lib.hotlist import fetch_hotlist
from .utils import (BLACK, PALETTE_KEY, RED, WHITE, YELLOW, draw_at, draw_badge,
                    draw_right, fit_text, hline, swatch_strip, wrap_balanced)

SIZE_KEY = 'v5xl'
WIDTH, HEIGHT = 272, 792
MARGIN = 16

WEEKDAYS = ('周一', '周二', '周三', '周四', '周五', '周六', '周日')

HERO_TOP, HERO_BOTTOM = 88, 300
LIST_TOP = 316
ROW_HEIGHT = 52
VISIBLE_ROWS = 8  # 榜首之外再列 8 条，合计 9 条


def _fmt_heat(value):
    """热度按万 / 亿收敛，避免 7 位数把右侧撑爆"""
    value = int(value or 0)
    if value >= 100000000:
        return f'{value / 100000000:.1f}亿'
    if value >= 10000:
        return f'{value / 10000:.1f}万'
    return str(value)


def _draw_masthead(draw, font_48, font_16, now):
    # 左侧红色定位块 + 「热榜」大标题
    draw.rectangle([MARGIN, 16, MARGIN + 7, 63], fill=RED)
    draw_at(draw, (MARGIN + 20, 12), '热榜', font_48, BLACK)

    date_text = f'{now.month:02d}.{now.day:02d} {WEEKDAYS[now.weekday()]}'
    draw_right(draw, WIDTH - MARGIN, 44, date_text, font_16, BLACK)
    hline(draw, 76, MARGIN, WIDTH - MARGIN, width=2)


def _draw_hero(draw, item, rank, font_48, font_32, font_16):
    """榜首卡：黄色定位带 + 红色序号 + 热度 + 折行标题"""
    x0, y0 = MARGIN, HERO_TOP
    x1, y1 = WIDTH - MARGIN, HERO_BOTTOM
    draw.rectangle([x0, y0, x1, y1], fill=WHITE)
    draw.rectangle([x0, y0, x0 + 7, y1], fill=YELLOW)
    draw.rectangle([x0, y0, x1, y1], outline=BLACK, width=2)

    draw_at(draw, (x0 + 20, y0 + 14), f'{rank:02d}', font_48, RED)
    draw_right(draw, x1 - 12, y0 + 20, _fmt_heat(item.get('heat')), font_16, BLACK)
    hline(draw, y0 + 72, x0 + 20, x1 - 12, width=1)

    inner_w = x1 - 12 - (x0 + 20)
    lines = wrap_balanced(draw, item.get('title', ''), font_32, inner_w, max_lines=3)
    line_height = 40
    area_top = y0 + 80
    area_bottom = y1 - 12
    block_top = area_top + max(0, (area_bottom - area_top - len(lines) * line_height) // 2)
    for index, line in enumerate(lines):
        draw_at(draw, (x0 + 20, block_top + index * line_height), line, font_32, BLACK)


def _draw_list(draw, items, font_16):
    """榜单条目：实心序号块 + 最多两行标题 + 1px 分隔线"""
    for index, item in enumerate(items):
        rank = index + 2
        y = LIST_TOP + index * ROW_HEIGHT
        badge_fill = RED if rank <= 3 else BLACK
        draw_badge(draw, MARGIN, y + 2, 24, f'{rank:02d}', font_16,
                   bg=badge_fill, fg=WHITE)

        lines = wrap_balanced(draw, item.get('title', ''), font_16, 204, max_lines=2)
        for line_index, line in enumerate(lines):
            draw_at(draw, (52, y + 4 + line_index * 24), line, font_16, BLACK)

        if index < len(items) - 1:
            hline(draw, y + ROW_HEIGHT - 1, MARGIN, WIDTH - MARGIN, width=1)


def _draw_footer(draw, data, font_16):
    footer = f"{data.get('name', '热榜')} · 更新 {data.get('updated', '--:--')}"
    draw_at(draw, (MARGIN, 744), fit_text(draw, footer, font_16, WIDTH - MARGIN * 2),
            font_16, BLACK)
    swatch_strip(draw, MARGIN, 764, WIDTH - MARGIN, 772)


async def generate_image(source='baidu', rotate=0, invert=False,
                         tz=None, cmode=None, **kwargs):
    # 1. 先取数（失败直接抛错，不浪费画布）
    data = await fetch_hotlist(source=source, limit=VISIBLE_ROWS + 1, tz=tz)

    # 2. 画布与字体
    img, draw = create_custom_canvas(WIDTH, HEIGHT, PALETTE_KEY, cmode)
    font_path = get_root_font_path('font.ttf')
    font_48 = get_font(48, font_path)
    font_32 = get_font(32, font_path)
    font_16 = get_font(16, font_path)

    # 3. 页头 → 榜首卡 → 榜单 → 页脚
    _draw_masthead(draw, font_48, font_16, now_in_timezone(tz))
    items = data.get('items') or []
    if items:
        _draw_hero(draw, items[0], 1, font_48, font_32, font_16)
        _draw_list(draw, items[1:1 + VISIBLE_ROWS], font_16)
    _draw_footer(draw, data, font_16)

    return finalize_image_common(img, rotate=rotate, invert=invert)
