"""H2XL（400×300）自定义排版：复刻设计稿骨架，并在空白区补全信息。

设计稿骨架（7color）：
- y=52、y=204 两条 x=50→350 的 2px 横线；底部 x=150、250 两条 216→284 的竖线
- 左上地址（24px）；主区左侧天气名 + 当前温度（24px），右侧 48px 天气图标
- 底部三栏：今天 / 明天 / 后天

补充内容：右上日期、体感/湿度/风/气压指标、图标下更新时间、底部三日预报。
"""
import importlib

canvas_factory = importlib.import_module("modules.generate_views.canvas_factory")
create_canvas = canvas_factory.create_canvas
finalize_image_common = canvas_factory.finalize_image_common

from ...lib.fetcher import fetch_weather
from ..common import (load_font, load_icon_font, ICON_SIZE_MAIN, ICON_SIZE_THUMB,
                      draw_at, draw_right, draw_centered, draw_icon, text_size,
                      fit_text, fmt_temp)

# 设计稿坐标
LEFT = 50
RIGHT = 350
RULE_TOP = 52
RULE_BOTTOM = 204
CELL_X = ((50, 150), (150, 250), (250, 350))
CELL_TOP = 216
CELL_BOTTOM = 284

# 7color 调色板：白 0、黑 1、红 2、蓝 5
BLACK = 1
RED = 2
BLUE = 5


def _date_line(daily, current):
    """'11月30日 周日'；没有逐日数据时退回实况日期"""
    if daily:
        date_str = str(daily[0].get('date', ''))
        weekday = str(daily[0].get('weekday', ''))
        try:
            _, month, day = date_str.split('-')
            return f'{int(month)}月{int(day)}日 {weekday}'
        except ValueError:
            pass
    return str(current.get('time', '')).replace('T', ' ')[:10]


def _clock(value):
    text = str(value)
    return text.split('T', 1)[1][:5] if 'T' in text else text[-5:]


def _draw_metric(draw, x, right_x, y, label, value, label_font, value_font):
    """指标行：标签左对齐、数值右对齐，同排不越界"""
    draw_at(draw, (x, y + 4), label, label_font, fill=BLACK)
    draw_right(draw, right_x, y, value, value_font, fill=BLACK,
               max_width=right_x - x - 70)


def _draw_range_centered(draw, cx, y, tmax, tmin, font, gap=6):
    """居中绘制 '12° / 2°'，高温红、低温蓝"""
    hi = fmt_temp(tmax)
    sep = '/'
    lo = fmt_temp(tmin)
    hi_w = text_size(draw, hi, font)[0]
    sep_w = text_size(draw, sep, font)[0]
    lo_w = text_size(draw, lo, font)[0]
    x = cx - (hi_w + gap + sep_w + gap + lo_w) // 2
    draw_at(draw, (x, y), hi, font, fill=RED)
    x += hi_w + gap
    draw_at(draw, (x, y), sep, font, fill=BLACK)
    x += sep_w + gap
    draw_at(draw, (x, y), lo, font, fill=BLUE)


async def generate_image(city=None, lat=None, lon=None, days=3,
                         rotate=0, invert=False, tz=None, cmode=None, **kwargs):
    data = await fetch_weather(city=city, lat=lat, lon=lon, days=days, host=kwargs.get('host'))
    img, draw = create_canvas('h2xl', palette_type='7color', cmode=cmode)
    right = img.width - LEFT
    cur = data['current']

    font24 = load_font(24)
    font16 = load_font(16)
    icon_font = load_icon_font(ICON_SIZE_MAIN)

    # 页眉：地址 + 日期
    name = fit_text(draw, data['location']['name'], font24, 170)
    draw_at(draw, (LEFT, 12), name, font24, fill=BLACK)
    draw_right(draw, right, 18, _date_line(data['daily'], cur), font16, fill=BLACK, max_width=150)
    draw.line([(LEFT, RULE_TOP), (right, RULE_TOP)], fill=BLACK, width=2)

    # 天气名 + 当前温度：温度紧跟天气名，长天气名不会压到温度
    condition = fit_text(draw, cur['condition'], font24, 130)
    cond_w = draw_at(draw, (LEFT, 72), condition, font24, fill=BLACK)
    temp_x = LEFT + cond_w[0] + 16
    temp_w = draw_at(draw, (temp_x, 72), str(int(round(cur['temp']))), font24, fill=RED)
    draw_at(draw, (temp_x + temp_w[0] + 2, 78), '°C', font16, fill=BLACK)

    # 主区左侧指标：体感 / 湿度 / 风 / 气压（四行，标签左、数值右对齐）
    wind_label = f"风·{cur['wind_dir']}" if cur['wind_dir'] else '风'
    metrics = (
        ('体感', fmt_temp(cur['feels'])),
        ('湿度', f"{cur['humidity']}%"),
        (wind_label, f"{cur['wind_speed']:.0f}km/h"),
        ('气压', f"{cur['pressure']}hPa"),
    )
    for i, (label, value) in enumerate(metrics):
        _draw_metric(draw, LEFT, 230, 104 + i * 24, label, value, font16, font24)

    # 主区右侧：天气图标 + 更新时间
    draw_icon(draw, 294, 128, cur['icon'], icon_font, fill=BLACK)
    draw_right(draw, right, 182, f"更新 {_clock(cur['time'])}", font16, fill=BLACK, max_width=150)

    # 底部三栏：今天 / 明天 / 后天
    draw.line([(LEFT, RULE_BOTTOM), (right, RULE_BOTTOM)], fill=BLACK, width=2)
    for x in (150, 250):
        draw.line([(x, CELL_TOP), (x, CELL_BOTTOM)], fill=BLACK, width=2)

    icon_small = load_icon_font(ICON_SIZE_THUMB)
    for i, (x0, x1) in enumerate(CELL_X):
        if i >= len(data['daily']):
            break
        day = data['daily'][i]
        cx = (x0 + x1) // 2
        label = '今天' if i == 0 else ('明天' if i == 1 else day['weekday'])
        draw_centered(draw, cx, 216, label, font16, fill=BLACK, max_width=88)
        draw_icon(draw, cx, 246, day['icon'], icon_small, fill=BLACK)
        _draw_range_centered(draw, cx, 260, day['tmax'], day['tmin'], font16)

    return finalize_image_common(img, rotate=rotate, invert=invert)
