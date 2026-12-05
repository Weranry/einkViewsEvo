"""Miniflux 订阅统计 · 400×300 中屏横屏。

大号未读总数 + 订阅源/有未读源数量，下半部分是未读排行：
每个 feed 一行（名称 + 条形图 + 未读数）。
"""
from modules.generate_views.canvas_factory import create_canvas, finalize_image_common
from modules.generate_views.font_loader import get_font
from modules.utils.timezone import now_in_timezone

from ...lib.fetcher import fetch_feed_stats
from ..common import (
    FONT_PATH,
    date_text,
    draw_bar,
    draw_empty,
    ellipsize,
    measure_width,
)

W, H = 400, 300
MARGIN = 16
TOP = 128
ROW_H = 28
MAX_ROWS = 6
TITLE_W = 150


async def generate_image(rotate=0, invert=False, tz=None, cmode=None,
                         base_url=None, api_key=None, limit=10, category_id=None,
                         **kwargs):
    data = await fetch_feed_stats(base_url, api_key, category_id=category_id)
    rows = [row for row in data.get('feeds') or [] if row.get('unread')]
    now = now_in_timezone(tz)

    image, draw = create_canvas('h2xl', palette_type='bwr', cmode=cmode)
    font = get_font(16, FONT_PATH)
    big = get_font(48, FONT_PATH)

    draw.rectangle([0, 0, W - 1, 5], fill=2)
    draw.text((MARGIN, 14), 'Miniflux · 订阅统计', font=font, fill=2)
    label = date_text(now)
    draw.text((W - MARGIN - measure_width(draw, label, font), 14), label,
              font=font, fill=1)

    total_text = str(data.get('total_unread', 0))
    draw.text((MARGIN, 33), total_text, font=big, fill=1)
    draw.text((MARGIN + measure_width(draw, total_text, big) + 10, 60), '篇未读',
              font=font, fill=1)

    summary = (f'订阅 {data.get("total_feeds", 0)}',
               f'有未读 {data.get("unread_feeds", 0)}')
    for line_index, text in enumerate(summary):
        draw.text((W - MARGIN - measure_width(draw, text, font), 40 + line_index * 20),
                  text, font=font, fill=2)

    draw.line([(MARGIN, 96), (W - MARGIN, 96)], fill=1, width=2)
    draw.text((MARGIN, 100), '未读排行', font=font, fill=2)
    rule_x = MARGIN + measure_width(draw, '未读排行', font) + 12
    draw.line([(rule_x, 110), (W - MARGIN, 110)], fill=1, width=1)

    if not rows:
        draw_empty(draw, W, H, subtitle='所有订阅都已读完')
        return finalize_image_common(image, rotate=rotate, invert=invert)

    max_unread = max(row['unread'] for row in rows)
    for index, row in enumerate(rows[:min(limit, MAX_ROWS)]):
        y = TOP + index * ROW_H
        title = ellipsize(draw, row.get('title'), font, TITLE_W)
        draw.text((MARGIN, y), title, font=font, fill=1)

        count_text = str(row['unread'])
        count_w = measure_width(draw, count_text, font)
        bar_x = MARGIN + TITLE_W + 10
        bar_w = W - MARGIN - count_w - 8 - bar_x
        draw_bar(draw, bar_x, y + 4, max(bar_w, 10), 11,
                 row['unread'] / max_unread if max_unread else 0)

        draw.text((W - MARGIN - count_w, y), count_text, font=font, fill=2)

    return finalize_image_common(image, rotate=rotate, invert=invert)
