"""Miniflux 未读列表 · 384×184 小屏横屏。

红色顶条 + 单行标头（品牌 / 未读总数 / 日期），正文每行一条未读：
左侧来源（红）、中间标题、右侧相对时间。标题与来源都会截断，绝不越界。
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

W, H = 384, 184
MARGIN = 14
TOP = 38
ROW_H = 24


async def generate_image(rotate=0, invert=False, tz=None, cmode=None,
                         base_url=None, api_key=None, limit=10, category_id=None,
                         **kwargs):
    data = await fetch_unread_entries(
        base_url, api_key, limit=limit, category_id=category_id)
    entries = data.get('entries') or []
    now = now_in_timezone(tz)

    image, draw = create_canvas('hxl', palette_type='bwr', cmode=cmode)
    font = get_font(16, FONT_PATH)

    draw.rectangle([0, 0, W - 1, 3], fill=2)
    draw.text((MARGIN, 9), 'Miniflux', font=font, fill=2)
    brand_w = measure_width(draw, 'Miniflux', font)
    draw.text((MARGIN + brand_w, 9), f' · 未读 {data.get("total", 0)}', font=font, fill=1)

    label = date_text(now)
    draw.text((W - MARGIN - measure_width(draw, label, font), 9), label, font=font, fill=1)
    draw.line([(MARGIN, 32), (W - MARGIN, 32)], fill=1, width=2)

    if not entries:
        draw_empty(draw, W, H)
        return finalize_image_common(image, rotate=rotate, invert=invert)

    max_rows = max(1, (H - TOP - 2) // ROW_H)
    for index, entry in enumerate(entries[:max_rows]):
        y = TOP + index * ROW_H

        time_text = relative_time(entry_local_time(entry, tz), now)
        time_w = measure_width(draw, time_text, font)

        feed = ellipsize(draw, entry.get('feed_title') or '未知订阅', font, 84)
        feed_w = measure_width(draw, feed, font)
        title_x = MARGIN + 12 + feed_w + 8
        title_w = W - MARGIN - 10 - time_w - title_x
        title = ellipsize(draw, entry.get('title'), font, title_w)

        draw.text((MARGIN, y), '·', font=font, fill=2)
        draw.text((MARGIN + 12, y), feed, font=font, fill=2)
        draw.text((title_x, y), title, font=font, fill=1)
        draw.text((W - MARGIN - time_w, y), time_text, font=font, fill=1)

    return finalize_image_common(image, rotate=rotate, invert=invert)
