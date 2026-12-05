"""Miniflux 最新未读 · 800×480 大屏横屏。

48px 标题 + 多行正文摘要，右下角 120×120 原文二维码；
正文进入二维码高度后自动收窄行宽，避免与二维码重叠。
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

W, H = 800, 480
MARGIN = 28
QR_SIZE = 120
QR_X = W - MARGIN - QR_SIZE
QR_Y = H - MARGIN - QR_SIZE


async def generate_image(rotate=0, invert=False, tz=None, cmode=None,
                         base_url=None, api_key=None, category_id=None, **kwargs):
    data = await fetch_latest_unread_entry(base_url, api_key, category_id=category_id)
    entry = data.get('entry')

    image, draw = create_canvas('h4xl', palette_type='bwr', cmode=cmode)
    font = get_font(16, FONT_PATH)
    title_font = get_font(48, FONT_PATH)

    if not entry:
        draw_empty(draw, W, H)
        return finalize_image_common(image, rotate=rotate, invert=invert)

    published = entry_local_time(entry, tz)
    draw.rectangle([0, 0, W - 1, 7], fill=2)
    draw.text((MARGIN, 18), 'Miniflux · 最新未读', font=font, fill=2)
    stamp = published.strftime('%Y-%m-%d %H:%M') if published else ''
    draw.text((W - MARGIN - measure_width(draw, stamp, font), 18), stamp,
              font=font, fill=1)
    draw.line([(MARGIN, 44), (W - MARGIN, 44)], fill=1, width=2)

    feed = ellipsize(draw, entry.get('feed_title') or '未知订阅', font, 360)
    draw.text((MARGIN, 54), feed, font=font, fill=2)

    meta = []
    if entry.get('author'):
        meta.append(entry['author'])
    if entry.get('reading_time'):
        meta.append(f'约 {entry["reading_time"]} 分钟')
    meta_text = ellipsize(draw, ' · '.join(meta), font, 300)
    if meta_text:
        draw.text((W - MARGIN - measure_width(draw, meta_text, font), 54),
                  meta_text, font=font, fill=1)

    y = draw_wrapped(draw, entry.get('title'), MARGIN, 80, W - 2 * MARGIN,
                     title_font, 54, max_lines=2)
    draw_flow_text(draw, entry.get('content_text'), MARGIN, y + 8,
                   W - 2 * MARGIN, H - MARGIN, font, 24,
                   narrow_width=QR_X - MARGIN - 10, narrow_top=QR_Y, gap=8)
    paste_qr(image, entry.get('url'), QR_SIZE, QR_X, QR_Y)

    return finalize_image_common(image, rotate=rotate, invert=invert)
