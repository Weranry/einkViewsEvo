"""Miniflux 未读列表 · 400×300 中屏横屏。

版面：红色顶条 + 两行标头（品牌/日期 + 大号未读总数 + 「篇未读」），
正文每条占两行：标题一行，来源（红）与相对时间一行。
"""
from modules.generate_views.canvas_factory import create_canvas, finalize_image_common
from modules.generate_views.font_loader import get_font
from modules.utils.timezone import now_in_timezone

from ...lib.fetcher import fetch_unread_entries
from ..common import (
    FONT_PATH,
    date_text,
    draw_empty,
    ellipsize,
    entry_local_time,
    measure_width,
    relative_time,
)

W, H = 400, 300
MARGIN = 16
TOP = 94
ROW_H = 40


async def generate_image(rotate=0, invert=False, tz=None, cmode=None,
                         base_url=None, api_key=None, limit=10, category_id=None,
                         **kwargs):
    data = await fetch_unread_entries(
        base_url, api_key, limit=limit, category_id=category_id)
    entries = data.get('entries') or []
    now = now_in_timezone(tz)

    image, draw = create_canvas('h2xl', palette_type='bwr', cmode=cmode)
    font = get_font(16, FONT_PATH)
    big = get_font(48, FONT_PATH)

    draw.rectangle([0, 0, W - 1, 5], fill=2)
    draw.text((MARGIN, 14), 'Miniflux · 未读', font=font, fill=2)
    label = date_text(now)
    draw.text((W - MARGIN - measure_width(draw, label, font), 14), label,
              font=font, fill=1)

    total_text = str(data.get('total', 0))
    draw.text((MARGIN, 33), total_text, font=big, fill=1)
    draw.text((MARGIN + measure_width(draw, total_text, big) + 10, 60), '篇未读',
              font=font, fill=1)
    draw.line([(MARGIN, 88), (W - MARGIN, 88)], fill=1, width=2)

    if not entries:
        draw_empty(draw, W, H)
        return finalize_image_common(image, rotate=rotate, invert=invert)

    visible = entries[:max(1, (H - TOP - 4) // ROW_H)]
    for index, entry in enumerate(visible):
        y = TOP + index * ROW_H

        title = ellipsize(draw, entry.get('title'), font, W - 2 * MARGIN)
        draw.text((MARGIN, y), title, font=font, fill=1)

        time_text = relative_time(entry_local_time(entry, tz), now)
        time_w = measure_width(draw, time_text, font)
        feed = ellipsize(draw, entry.get('feed_title') or '未知订阅', font,
                         W - 2 * MARGIN - time_w - 12)
        draw.text((MARGIN, y + 20), feed, font=font, fill=2)
        draw.text((W - MARGIN - time_w, y + 20), time_text, font=font, fill=1)

        if index < len(visible) - 1:
            # 两行一条的密度下没有分隔线，标题和上一条的来源会糊成一片
            draw.line([(MARGIN, y + 39), (W - MARGIN, y + 39)], fill=1, width=1)

    return finalize_image_common(image, rotate=rotate, invert=invert)
