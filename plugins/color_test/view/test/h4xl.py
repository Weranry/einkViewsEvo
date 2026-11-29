"""H4XL（800×480）7 色测试图：七种颜色各一条，标注序号、中文名、英文名与色值。"""
from modules.generate_views.canvas_factory import create_canvas, finalize_image_common
from modules.generate_views.font_loader import get_font, get_root_font_path

# 索引与 canvas_factory.PALETTES['7color'] 一一对应；
# 最后一项是标注文字的取色（深色底用白字，浅色底用黑字）。
COLORS = (
    (0, '白', 'WHITE', '#FFFFFF', 1),
    (1, '黑', 'BLACK', '#000000', 0),
    (2, '红', 'RED', '#FF0000', 0),
    (3, '黄', 'YELLOW', '#FFFF00', 1),
    (4, '绿', 'GREEN', '#00FF00', 1),
    (5, '蓝', 'BLUE', '#0000FF', 0),
    (6, '橙', 'ORANGE', '#FF8000', 1),
)


async def generate_image(rotate=0, invert=False, cmode=None, **kwargs):
    img, draw = create_canvas('h4xl', palette_type='7color', cmode=cmode)
    width, height = img.size
    margin = 16

    font_32 = get_font(32, get_root_font_path('font.ttf'))
    font_16 = get_font(16, get_root_font_path('font.ttf'))

    draw.text((margin, 12), '7色墨水屏测试', font=font_32, fill=1)
    right_text = 'h4xl · 800×480 · 7 COLOR'
    right_w = draw.textlength(right_text, font=font_16)
    draw.text((width - margin - right_w, 24), right_text, font=font_16, fill=1)

    bar_x0 = margin
    bar_x1 = width - margin
    bar_y = 60
    bar_h = 54
    gap = 4

    for index, (color, cn, en, hex_value, text_color) in enumerate(COLORS):
        y0 = bar_y + index * (bar_h + gap)
        y1 = y0 + bar_h
        draw.rectangle([bar_x0, y0, bar_x1, y1], fill=color, outline=1, width=2)
        draw.text((bar_x0 + 16, (y0 + y1) // 2),
                  f'{index}  {cn}  {en}', font=font_32, fill=text_color, anchor='lm')
        draw.text((bar_x1 - 16, (y0 + y1) // 2),
                  hex_value, font=font_32, fill=text_color, anchor='rm')

    return finalize_image_common(img, rotate=rotate, invert=invert)
