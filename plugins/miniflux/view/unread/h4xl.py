"""Miniflux 未读列表 · 800×480 大屏横屏。

宽屏用双栏承载更多条目：左栏先排，右栏接续，两栏条目数尽量均衡。
每条一行标题 + 一行「来源（红）· 相对时间」，底部是未读总数与刷新时间。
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

W, H = 800, 480
MARGIN = 28
TOP = 112
ROW_H = 46
MAX_PER_COL = 7
COL_GAP = 40
COL_W = (W - 2 * MARGIN - COL_GAP) // 2
COL_X = (MARGIN, W - MARGIN - COL_W)
FOOTER_Y = 448


async def generate_image(rotate=0, invert=False, tz=None, cmode=None,
                         base_url=None, api_key=None, limit=10, category_id=None,
                         **kwargs):
    data = await fetch_unread_entries(
        base_url, api_key, limit=limit, category_id=category_id)
    entries = data.get('entries') or []
    now = now_in_timezone(tz)

    image, draw = create_canvas('h4xl', palette_type='bwr', cmode=cmode)
    font = get_font(16, FONT_PATH)
    big = get_font(48, FONT_PATH)

    draw.rectangle([0, 0, W - 1, 7], fill=2)
    draw.text((MARGIN, 18), 'Miniflux · 未读', font=font, fill=2)
    label = date_text(now)
    draw.text((W - MARGIN - measure_width(draw, label, font), 18), label,
              font=font, fill=1)

    total_text = str(data.get('total', 0))
    draw.text((MARGIN, 40), total_text, font=big, fill=1)
    draw.text((MARGIN + measure_width(draw, total_text, big) + 12, 68), '篇未读',
              font=font, fill=1)
    hint = f'按发布时间倒序 · 本屏 {len(entries)} 条'
    draw.text((W - MARGIN - measure_width(draw, hint, font), 68), hint,
              font=font, fill=1)
    draw.line([(MARGIN, 104), (W - MARGIN, 104)], fill=1, width=2)

    if not entries:
        draw_empty(draw, W, H)
        return finalize_image_common(image, rotate=rotate, invert=invert)

    entries = entries[:MAX_PER_COL * 2]
    per_col = min(MAX_PER_COL, max(1, (len(entries) + 1) // 2))
    for index, entry in enumerate(entries):
        col, row = divmod(index, per_col)
        if col > 1:
            break
        x = COL_X[col]
        y = TOP + row * ROW_H

        title = ellipsize(draw, entry.get('title'), font, COL_W)
        draw.text((x, y), title, font=font, fill=1)

        time_text = relative_time(entry_local_time(entry, tz), now)
        time_w = measure_width(draw, time_text, font)
        feed = ellipsize(draw, entry.get('feed_title') or '未知订阅', font,
                         COL_W - time_w - 12)
        draw.text((x, y + 20), feed, font=font, fill=2)
        draw.text((x + COL_W - time_w, y + 20), time_text, font=font, fill=1)

    draw.line([(MARGIN, FOOTER_Y), (W - MARGIN, FOOTER_Y)], fill=1, width=1)
    draw.text((MARGIN, FOOTER_Y + 10), f'Miniflux · 未读 {data.get("total", 0)} 篇',
              font=font, fill=1)
    updated = f'更新 {now.strftime("%H:%M")}'
    draw.text((W - MARGIN - measure_width(draw, updated, font), FOOTER_Y + 10),
              updated, font=font, fill=1)

    return finalize_image_common(image, rotate=rotate, invert=invert)
