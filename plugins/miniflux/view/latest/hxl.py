"""Miniflux 最新未读 · 384×184 小屏横屏。

只放一条：标头（来源 + 相对时间）+ 标题（32px，最多两行）+ 正文摘要。
小屏不画二维码，把高度全部留给内容。
"""
from modules.generate_views.canvas_factory import create_canvas, finalize_image_common
from modules.generate_views.font_loader import get_font
from modules.utils.timezone import now_in_timezone

from ...lib.fetcher import fetch_latest_unread_entry
from ..common import (
    FONT_PATH,
    draw_empty,
    draw_flow_text,
    draw_wrapped,
    ellipsize,
    entry_local_time,
    measure_width,
    relative_time,
)

W, H = 384, 184
MARGIN = 14
CONTENT_BOTTOM = H - 8


async def generate_image(rotate=0, invert=False, tz=None, cmode=None,
                         base_url=None, api_key=None, category_id=None, **kwargs):
    data = await fetch_latest_unread_entry(base_url, api_key, category_id=category_id)
    entry = data.get('entry')
    now = now_in_timezone(tz)

    image, draw = create_canvas('hxl', palette_type='bwr', cmode=cmode)
    font = get_font(16, FONT_PATH)
    title_font = get_font(32, FONT_PATH)

    if not entry:
        draw_empty(draw, W, H)
        return finalize_image_common(image, rotate=rotate, invert=invert)

    draw.rectangle([0, 0, W - 1, 3], fill=2)
    feed = ellipsize(draw, entry.get('feed_title') or '未知订阅', font, W - 2 * MARGIN - 70)
    draw.text((MARGIN, 9), feed, font=font, fill=2)
    time_text = relative_time(entry_local_time(entry, tz), now)
    draw.text((W - MARGIN - measure_width(draw, time_text, font), 9), time_text,
              font=font, fill=1)
    draw.line([(MARGIN, 32), (W - MARGIN, 32)], fill=1, width=2)

    y = draw_wrapped(draw, entry.get('title'), MARGIN, 38, W - 2 * MARGIN,
                     title_font, 36, max_lines=2)
    draw_flow_text(draw, entry.get('content_text'), MARGIN, y + 4,
                   W - 2 * MARGIN, CONTENT_BOTTOM, font, 20)

    return finalize_image_common(image, rotate=rotate, invert=invert)
