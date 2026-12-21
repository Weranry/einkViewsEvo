"""H5XL（792×272，横屏）天气面板：实况 + 十项指标 + 未来 5 天 + 未来 12 小时曲线。

尺寸键 `h5xl` 是插件自定义的非标准尺寸：画布用框架 `create_custom_canvas` 按
`WIDTH` / `HEIGHT` 自建，框架扫描视图时读这两个常量，设备上报 792×272 即可反查
到本尺寸键。

数据全部来自 Open-Meteo（见 `lib/weather.py`），版式分四块：
左栏实况、中栏指标、右栏逐日预报、底部逐时温度曲线；红色只给温度单位与最高温，
黄色只给降水概率柱，其余黑白。
"""
import datetime

from modules.generate_views.canvas_factory import create_custom_canvas, finalize_image_common
from modules.generate_views.font_loader import get_font, get_root_font_path

from ...lib.weather import fetch_weather
from .utils import (BLACK, PALETTE_KEY, RED, YELLOW, dashed_hline, draw_at,
                    draw_icon, draw_right, fit_text, hline, load_icon_font,
                    swatch_strip, text_size, vline)

SIZE_KEY = 'h5xl'
WIDTH, HEIGHT = 792, 272
MARGIN = 16

LEFT_RIGHT = 288          # 左栏右缘
DIVIDER_1 = 304
MID_LEFT, MID_RIGHT = 320, 568
MID_COL_2 = 452
DIVIDER_2 = 584
RIGHT_LEFT, RIGHT_RIGHT = 600, 776

TOP_BAND_BOTTOM = 190     # 顶部三栏与底部逐时带的分界
CHART_LABEL_Y = 194       # 逐时温度数字
CURVE_TOP, CURVE_BOTTOM = 212, 228
BAR_BASE = 246            # 降水概率柱的基线
BAR_MAX = 16
HOUR_LABEL_Y = 248

WEEKDAYS = ('周一', '周二', '周三', '周四', '周五', '周六', '周日')


def _today_weekday(date_str):
    try:
        return WEEKDAYS[datetime.date.fromisoformat(str(date_str)).weekday()]
    except (TypeError, ValueError):
        return ''


def _visibility_text(meters):
    value = float(meters or 0)
    if value >= 1000:
        return f'{value / 1000:.1f}'
    return f'{round(value)}m'


def _metric_rows(current):
    """中栏指标：(左标签, 左值, 右标签, 右值)，一行两项，共五行。"""
    return [
        ('体感', f'{round(current["feels"])}°', '露点', f'{round(current["dew"])}°'),
        ('湿度', f'{current["humidity"]}%', '云量', f'{current["cloud"]}%'),
        ('风速 km/h', f'{round(current["wind"])}', '阵风 km/h', f'{round(current["gust"])}'),
        ('气压 hPa', f'{round(current["pressure"])}', '能见度 km', _visibility_text(current['visibility'])),
        ('风向', current['wind_dir'] or '—', '紫外线', f'{current["uv"]:.1f}'),
    ]


def _draw_current(draw, data, fonts):
    """左栏：城市 / 日期 / 温度 / 天气。"""
    font_96, font_32, font_16, icon_32 = fonts
    current = data['current']
    today = (data['daily'] or [{}])[0]
    name = data['location']['name']

    draw_at(draw, (MARGIN, 12), fit_text(draw, name, font_32, LEFT_RIGHT - MARGIN),
            font_32, BLACK)

    date_text = ''
    if today.get('date'):
        date_text = f'{today["date"][5:7]}月{today["date"][8:10]}日 {_today_weekday(today["date"])}'
    if today:
        date_text += f' · 降水概率 {today.get("prob", 0)}%'
    draw_at(draw, (MARGIN, 52), fit_text(draw, date_text, font_16, LEFT_RIGHT - MARGIN),
            font_16, BLACK)

    # 大温度 + 红色单位
    number = str(round(current['temp']))
    num_w, _ = draw_at(draw, (MARGIN, 76), number, font_96, BLACK)
    draw_at(draw, (MARGIN + num_w + 4, 84), '°C', font_32, RED)

    # 今日温度区间挂在温度块右侧：↑最高温红、↓最低温黑
    if today:
        min_text = f'↓{round(today.get("tmin", 0))}°'
        max_text = f'↑{round(today.get("tmax", 0))}°'
        min_w, _ = text_size(draw, min_text, font_16)
        draw_right(draw, LEFT_RIGHT, 100, min_text, font_16, BLACK)
        draw_right(draw, LEFT_RIGHT - min_w - 10, 100, max_text, font_16, RED)

    # 天气图标 + 天气名
    draw_icon(draw, MARGIN + 16, 162, current['icon'], icon_32, fill=BLACK)
    draw_at(draw, (MARGIN + 40, 146), current['condition'], font_32, BLACK)


def _draw_metrics(draw, data, fonts):
    """中栏：十项指标 + 日出日落。"""
    font_16 = fonts[2]
    current = data['current']
    today = (data['daily'] or [{}])[0]

    for index, (left_label, left_value, right_label, right_value) in enumerate(
            _metric_rows(current)):
        y = 12 + index * 32
        draw_at(draw, (MID_LEFT, y), left_label, font_16, BLACK)
        draw_right(draw, MID_RIGHT - 128, y, left_value, font_16, BLACK)
        draw_at(draw, (MID_COL_2, y), right_label, font_16, BLACK)
        draw_right(draw, MID_RIGHT, y, right_value, font_16, BLACK)

    if today:
        draw_at(draw, (MID_LEFT, 168), f'日出 {today.get("sunrise", "--:--")}',
                font_16, BLACK)
        draw_right(draw, MID_RIGHT, 168, f'日落 {today.get("sunset", "--:--")}',
                   font_16, BLACK)


def _draw_forecast(draw, data, fonts):
    """右栏：未来 5 天（今天用「今天」标注）。"""
    font_16 = fonts[2]
    icon_32 = fonts[3]
    daily = (data['daily'] or [])[:5]

    for index, day in enumerate(daily):
        y = 14 + index * 34
        label = '今天' if index == 0 else day.get('weekday', '')
        draw_at(draw, (RIGHT_LEFT, y + 8), label, font_16, BLACK)
        draw_icon(draw, 660, y + 16, day.get('icon', ''), icon_32, fill=BLACK)

        min_text = f'{round(day.get("tmin", 0))}°'
        max_text = f'{round(day.get("tmax", 0))}°'
        min_w, _ = text_size(draw, min_text, font_16)
        slash_w, _ = text_size(draw, '/', font_16)
        draw_right(draw, RIGHT_RIGHT, y + 8, min_text, font_16, BLACK)
        slash_right = RIGHT_RIGHT - min_w - 6
        draw_right(draw, slash_right, y + 8, '/', font_16, BLACK)
        draw_right(draw, slash_right - slash_w - 6, y + 8, max_text, font_16, RED)

        if index < len(daily) - 1:
            hline(draw, y + 33, RIGHT_LEFT, RIGHT_RIGHT, width=1)


def _draw_hourly(draw, data, fonts):
    """底部：未来 12 小时温度曲线（上）与黄色降水概率柱（下），分两行互不遮挡。"""
    font_16 = fonts[2]
    hourly = (data['hourly'] or [])[:12]
    hline(draw, TOP_BAND_BOTTOM, MARGIN, WIDTH - MARGIN, width=1)
    if not hourly:
        return

    count = len(hourly)
    step = (WIDTH - MARGIN * 2) / max(count - 1, 1)
    centers = [round(MARGIN + step * index) for index in range(count)]

    # 降水概率柱：宽度 12、最高 16px，柱底压一条虚线基准
    dashed_hline(draw, BAR_BASE, MARGIN, WIDTH - MARGIN)
    for index, hour in enumerate(hourly):
        prob = max(0, min(int(hour.get('prob') or 0), 100))
        bar_h = round(prob * BAR_MAX / 100)
        if bar_h:
            cx = centers[index]
            draw.rectangle([cx - 8, BAR_BASE - bar_h, cx + 8, BAR_BASE - 1],
                           fill=YELLOW)

    # 温度曲线：上下各留 2px，温度全相同时落在中线而不是贴边
    points = []
    for index, hour in enumerate(hourly):
        temp = hour.get('temp')
        if temp is not None:
            points.append((centers[index], temp))
    if len(points) >= 2:
        temps = [temp for _, temp in points]
        low, high = min(temps), max(temps)
        span = high - low
        coords = []
        for cx, temp in points:
            if span < 0.5:
                cy = (CURVE_TOP + CURVE_BOTTOM) // 2
            else:
                cy = CURVE_BOTTOM - round((temp - low) / span * (CURVE_BOTTOM - CURVE_TOP - 4)) - 2
            coords.append((cx, cy))
        draw.line(coords, fill=BLACK, width=2, joint='curve')
        for cx, cy in coords:
            draw.ellipse([cx - 3, cy - 3, cx + 3, cy + 3], fill=BLACK)

    # 温度数字隔一小时标一次，避免十二个相同数字刷屏；首尾必标
    for index, hour in enumerate(hourly):
        if index % 2 and index != count - 1:
            continue
        temp = hour.get('temp')
        if temp is None:
            continue
        text = f'{round(temp)}°'
        text_w, _ = text_size(draw, text, font_16)
        text_x = min(max(centers[index] - text_w // 2, MARGIN), WIDTH - MARGIN - text_w)
        draw_at(draw, (text_x, CHART_LABEL_Y), text, font_16, BLACK)

    # 小时标签
    for index, hour in enumerate(hourly):
        label = f'{hour.get("hour", "")}时'
        label_w, _ = text_size(draw, label, font_16)
        label_x = min(max(centers[index] - label_w // 2, MARGIN), WIDTH - MARGIN - label_w)
        draw_at(draw, (label_x, HOUR_LABEL_Y), label, font_16, BLACK)


async def generate_image(city=None, lat=None, lon=None, days=5, rotate=0,
                         invert=False, tz=None, cmode=None, **kwargs):
    # 1. 先取数（失败直接抛错，不浪费画布）
    data = await fetch_weather(city=city, lat=lat, lon=lon, days=days,
                               host=kwargs.get('host'))

    # 2. 画布与字体
    img, draw = create_custom_canvas(WIDTH, HEIGHT, PALETTE_KEY, cmode)
    font_path = get_root_font_path('font.ttf')
    fonts = (get_font(96, font_path), get_font(32, font_path),
             get_font(16, font_path), load_icon_font(32))

    # 3. 三栏 + 底部曲线 + 四色校验色条
    _draw_current(draw, data, fonts)
    _draw_metrics(draw, data, fonts)
    _draw_forecast(draw, data, fonts)
    vline(draw, DIVIDER_1, 16, TOP_BAND_BOTTOM - 12)
    vline(draw, DIVIDER_2, 16, TOP_BAND_BOTTOM - 12)
    _draw_hourly(draw, data, fonts)
    swatch_strip(draw, 0, 266, WIDTH - 1, 271)

    return finalize_image_common(img, rotate=rotate, invert=invert)
