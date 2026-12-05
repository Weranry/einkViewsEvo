"""Miniflux 订阅统计 · 800×480 大屏横屏。

左侧总览面板：未读总数、订阅源数、有未读源数、已读文章数；
右侧未读排行：最多 10 个 feed 的条形图榜单。
"""
from modules.generate_views.canvas_factory import create_canvas, finalize_image_common
from modules.generate_views.font_loader import get_font
from modules.utils.timezone import now_in_timezone

from ...lib.fetcher import fetch_feed_stats
from ..common import (
    FONT_PATH,
    date_text,
    draw_bar,
    ellipsize,
    measure_width,
)

W, H = 800, 480
MARGIN = 28
PANEL_RIGHT = 300
DIVIDER_X = 332
RIGHT_X = 360
RIGHT = W - MARGIN
ROW_H = 34
TOP = 92
MAX_ROWS = 10
TITLE_W = 220


def _fit_number(draw, text, max_width):
    for size in (64, 48, 32):
        font = get_font(size, FONT_PATH)
        if measure_width(draw, text, font) <= max_width:
            return font
    return get_font(32, FONT_PATH)


async def generate_image(rotate=0, invert=False, tz=None, cmode=None,
                         base_url=None, api_key=None, limit=10, category_id=None,
                         **kwargs):
    data = await fetch_feed_stats(base_url, api_key, category_id=category_id)
    rows = [row for row in data.get('feeds') or [] if row.get('unread')]
    now = now_in_timezone(tz)

    image, draw = create_canvas('h4xl', palette_type='bwr', cmode=cmode)
    font = get_font(16, FONT_PATH)

    draw.rectangle([0, 0, W - 1, 7], fill=2)
    draw.text((MARGIN, 18), 'Miniflux · 订阅统计', font=font, fill=2)
    label = date_text(now)
    draw.text((RIGHT - measure_width(draw, label, font), 18), label, font=font, fill=1)
    draw.line([(MARGIN, 44), (RIGHT, 44)], fill=1, width=2)

    # 左栏：总量面板
    draw.text((MARGIN, 60), '未读总数', font=font, fill=2)
    total_text = str(data.get('total_unread', 0))
    big = _fit_number(draw, total_text, PANEL_RIGHT - MARGIN - 20)
    draw.text((MARGIN, 80), total_text, font=big, fill=1)
    draw.text((MARGIN + measure_width(draw, total_text, big) + 10, 130), '篇未读',
              font=font, fill=1)

    draw.line([(MARGIN, 176), (PANEL_RIGHT, 176)], fill=1, width=1)
    summary = (
        ('订阅源', f'{data.get("total_feeds", 0)} 个'),
        ('有未读', f'{data.get("unread_feeds", 0)} 个'),
        ('已读文章', f'{data.get("total_read", 0)} 篇'),
    )
    for index, (name, value) in enumerate(summary):
        y = 194 + index * 32
        draw.text((MARGIN, y), name, font=font, fill=2)
        draw.text((PANEL_RIGHT - measure_width(draw, value, font), y), value,
                  font=font, fill=1)

    draw.line([(DIVIDER_X, 60), (DIVIDER_X, 440)], fill=1, width=1)

    # 右栏：未读排行
    draw.text((RIGHT_X, 60), '未读排行', font=font, fill=2)
    rule_x = RIGHT_X + measure_width(draw, '未读排行', font) + 12
    draw.line([(rule_x, 70), (RIGHT, 70)], fill=1, width=1)

    if not rows:
        message = '所有订阅都已读完'
        message_w = measure_width(draw, message, font)
        draw.text((RIGHT_X + (RIGHT - RIGHT_X - message_w) // 2, 200), message,
                  font=font, fill=1)
        return finalize_image_common(image, rotate=rotate, invert=invert)

    max_unread = max(row['unread'] for row in rows)
    for index, row in enumerate(rows[:min(limit, MAX_ROWS)]):
        y = TOP + index * ROW_H
        title = ellipsize(draw, row.get('title'), font, TITLE_W)
        draw.text((RIGHT_X, y), title, font=font, fill=1)

        count_text = str(row['unread'])
        count_w = measure_width(draw, count_text, font)
        bar_x = RIGHT_X + TITLE_W + 12
        bar_w = RIGHT - count_w - 10 - bar_x
        draw_bar(draw, bar_x, y + 6, max(bar_w, 10), 11,
                 row['unread'] / max_unread if max_unread else 0)

        draw.text((RIGHT - count_w, y), count_text, font=font, fill=2)

    return finalize_image_common(image, rotate=rotate, invert=invert)
