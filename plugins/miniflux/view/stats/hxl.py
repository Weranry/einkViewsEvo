"""Miniflux 订阅统计 · 384×184 小屏横屏。

标头一行（品牌 / 未读总数），下面是未读数最高的 5 个订阅源：
名称 + 空心条形图 + 未读数。只列有未读的源，全部读完时直接给空态。
"""
from modules.generate_views.canvas_factory import create_canvas, finalize_image_common
from modules.generate_views.font_loader import get_font

from ...lib.fetcher import fetch_feed_stats
from ..common import (
    FONT_PATH,
    draw_bar,
    draw_empty,
    ellipsize,
    measure_width,
)

W, H = 384, 184
MARGIN = 14
TOP = 38
ROW_H = 28
MAX_ROWS = 5
TITLE_W = 124


async def generate_image(rotate=0, invert=False, tz=None, cmode=None,
                         base_url=None, api_key=None, limit=10, category_id=None,
                         **kwargs):
    data = await fetch_feed_stats(base_url, api_key, category_id=category_id)
    rows = [row for row in data.get('feeds') or [] if row.get('unread')]

    image, draw = create_canvas('hxl', palette_type='bwr', cmode=cmode)
    font = get_font(16, FONT_PATH)

    draw.rectangle([0, 0, W - 1, 3], fill=2)
    draw.text((MARGIN, 9), 'Miniflux · 订阅统计', font=font, fill=2)
    total_text = f'未读 {data.get("total_unread", 0)}'
    draw.text((W - MARGIN - measure_width(draw, total_text, font), 9), total_text,
              font=font, fill=1)
    draw.line([(MARGIN, 32), (W - MARGIN, 32)], fill=1, width=2)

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
