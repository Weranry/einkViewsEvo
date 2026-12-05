"""Miniflux 最新未读 · 400×300 中屏横屏。

标头（品牌/发布时间 + 来源/阅读时长）+ 两行标题 + 正文摘要，
右下角附原文二维码；进入二维码高度的正文行会自动收窄，避免压字。
"""
from modules.generate_views.canvas_factory import create_canvas, finalize_image_common
from modules.generate_views.font_loader import get_font

from ...lib.fetcher import fetch_latest_unread_entry
from ..common import (
    FONT_PATH,
    clock_text,
    draw_empty,
    draw_flow_text,
    draw_wrapped,
    ellipsize,
    entry_local_time,
    measure_width,
    paste_qr,
)

W, H = 400, 300
MARGIN = 16
QR_SIZE = 96
QR_X = W - MARGIN - QR_SIZE
QR_Y = H - MARGIN - QR_SIZE


async def generate_image(rotate=0, invert=False, tz=None, cmode=None,
                         base_url=None, api_key=None, category_id=None, **kwargs):
    data = await fetch_latest_unread_entry(base_url, api_key, category_id=category_id)
    entry = data.get('entry')

    image, draw = create_canvas('h2xl', palette_type='bwr', cmode=cmode)
    font = get_font(16, FONT_PATH)
    title_font = get_font(32, FONT_PATH)

    if not entry:
        draw_empty(draw, W, H)
        return finalize_image_common(image, rotate=rotate, invert=invert)

    published = entry_local_time(entry, tz)
    draw.rectangle([0, 0, W - 1, 5], fill=2)
    draw.text((MARGIN, 14), 'Miniflux · 最新未读', font=font, fill=2)
    stamp = clock_text(published)
    draw.text((W - MARGIN - measure_width(draw, stamp, font), 14), stamp,
              font=font, fill=1)

    feed = ellipsize(draw, entry.get('feed_title') or '未知订阅', font, 220)
    draw.text((MARGIN, 34), feed, font=font, fill=2)

    reading_time = entry.get('reading_time') or 0
    if reading_time:
        right_text = f'约 {reading_time} 分钟'
    else:
        right_text = entry.get('author') or ''
    right_text = ellipsize(draw, right_text, font, 130)
    if right_text:
        draw.text((W - MARGIN - measure_width(draw, right_text, font), 34),
                  right_text, font=font, fill=1)
    draw.line([(MARGIN, 58), (W - MARGIN, 58)], fill=1, width=2)

    y = draw_wrapped(draw, entry.get('title'), MARGIN, 66, W - 2 * MARGIN,
                     title_font, 38, max_lines=2)
    draw_flow_text(draw, entry.get('content_text'), MARGIN, y + 4,
                   W - 2 * MARGIN, H - MARGIN, font, 21,
                   narrow_width=QR_X - MARGIN - 8, narrow_top=QR_Y, gap=6)
    paste_qr(image, entry.get('url'), QR_SIZE, QR_X, QR_Y)

    return finalize_image_common(image, rotate=rotate, invert=invert)
