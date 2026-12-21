"""H2XL（400×300）MCDU 风格天气数据页。

用 B612 Mono（Airbus 主导设计的驾驶舱字体）在 24×12 字符网格上排天气数据：
白底黑字、密虚线分隔、纯英文数字。数据全部来自 Open-Meteo `current`，
保留露点、QNH/QFE、能见度、CAPE、冻结高度、边界层高度、VPD、
整层水汽、抬升指数、对流抑制这些冷门字段，删掉常见且拥挤的冗余指标。
"""
import importlib

canvas_factory = importlib.import_module("modules.generate_views.canvas_factory")
create_canvas = canvas_factory.create_canvas
finalize_image_common = canvas_factory.finalize_image_common

font_loader = importlib.import_module("modules.generate_views.font_loader")
get_font = font_loader.get_font
get_root_font_path = font_loader.get_root_font_path

from ...lib.fetcher import fetch_mcdu

# MCDU 字符网格：24 列 × 12 行，B612 Mono 24px 的字符步进约 15.6px
COLS = 24
ROWS = 12
FONT_SIZE = 24
CELL_H = 24
GRID_H = ROWS * CELL_H
GRID_Y = (300 - GRID_H) // 2

BLACK = 1  # bw 调色板：0 白、1 黑


def _blank():
    return [' '] * COLS


def _put(line, text, col):
    for i, ch in enumerate(str(text)):
        if col + i >= COLS:
            break
        line[col + i] = ch


def _right(line, text, end=COLS - 1):
    text = str(text)
    if len(text) > end + 1:
        text = text[-(end + 1):]
    _put(line, text, end + 1 - len(text))


def _pair(line, left_label, left_value, right_label, right_value):
    """左右两列：标签左对齐，数值右对齐（左列到 11，右列到 23）。"""
    _put(line, left_label, 0)
    _right(line, left_value, 11)
    _put(line, right_label, 13)
    _right(line, right_value, 23)


def _temp(value):
    return 'N/A' if value is None else f'{value:+.1f}C'


def _hpa(value):
    return 'N/A' if value is None else f'{round(value)}HPA'


def _wind(direction, speed):
    if direction is None or speed is None:
        return 'N/A'
    return f'{round(direction) % 360:03d}/{round(speed):02d}KT'


def _kt(value):
    return 'N/A' if value is None else f'{round(value):02d}KT'


def _vis(value):
    if value is None:
        return 'N/A'
    return f'{value / 1000:.1f}KM' if value >= 1000 else f'{round(value)}M'


def _joule(value):
    if value is None:
        return 'N/A'
    return f'{value / 1000:.1f}KJ' if abs(value) >= 1000 else f'{round(value)}J'


def _meter(value):
    if value is None:
        return 'N/A'
    return f'{value / 1000:.1f}KM' if abs(value) >= 1000 else f'{round(value)}M'


def _vpd(value):
    return 'N/A' if value is None else f'{value:.2f}KPA'


def _tcwv(value):
    return 'N/A' if value is None else f'{value:.1f}KG'


def _li(value):
    return 'N/A' if value is None else f'{value:.1f}'


def _elev(value):
    if value is None:
        return 'E---M'
    return f'E{value / 1000:.1f}KM' if abs(value) >= 1000 else f'E{round(value)}M'


def _coord(lat, lon):
    ns = 'N' if lat >= 0 else 'S'
    ew = 'E' if lon >= 0 else 'W'
    # 纬度 2 位、经度 3 位整数，航空报文习惯
    return f'{ns}{abs(lat):05.2f} {ew}{abs(lon):06.2f}'


def _stamp(value):
    text = str(value or '')
    if 'T' in text and len(text) >= 16:
        return f'{text[5:7]}{text[8:10]}/{text[11:13]}{text[14:16]}Z'
    return '----/----Z'


def _build_lines(data):
    lines = [_blank() for _ in range(ROWS)]

    _put(lines[0], 'WX DATA', 0)
    _right(lines[0], _stamp(data.get('time')), 23)
    _put(lines[1], f"{_coord(data['lat'], data['lon'])} {_elev(data.get('elevation'))}", 0)

    _pair(lines[3], 'TEMP', _temp(data.get('temp')), 'DEW', _temp(data.get('dew')))
    _pair(lines[4], 'QNH', _hpa(data.get('qnh')), 'QFE', _hpa(data.get('qfe')))
    _pair(lines[5], 'WND', _wind(data.get('dir'), data.get('wind')),
          'GUST', _kt(data.get('gust')))
    _pair(lines[6], 'VIS', _vis(data.get('vis')), 'CAPE', _joule(data.get('cape')))
    _pair(lines[7], 'FRZLVL', _meter(data.get('frzlvl')), 'BLH', _meter(data.get('blh')))
    _pair(lines[8], 'VPD', _vpd(data.get('vpd')), 'TCWV', _tcwv(data.get('tcwv')))
    _pair(lines[9], 'LI', _li(data.get('li')), 'CIN', _joule(data.get('cin')))

    _put(lines[11], 'WX ', 0)
    _put(lines[11], str(data.get('condition') or 'UNKNOWN').upper(), 3)
    return lines


def _dashed_rule(draw, y, x0, x1, dash=8, gap=4, width=2):
    """密虚线：8px 实线 + 4px 间隔，横贯整个字符网格。"""
    x = x0
    while x < x1:
        draw.line([(x, y), (min(x + dash, x1), y)], fill=BLACK, width=width)
        x += dash + gap


async def generate_image(city=None, lat=None, lon=None, rotate=0, invert=False,
                         tz=None, cmode=None, **kwargs):
    data = await fetch_mcdu(city=city, lat=lat, lon=lon, host=kwargs.get('host'))
    img, draw = create_canvas('h2xl', palette_type='bw', cmode=cmode)

    font = get_font(FONT_SIZE, get_root_font_path('B612Mono.ttf'))
    cell_w = font.getlength('M')
    grid_w = int(round(cell_w * COLS))
    grid_x = (400 - grid_w) // 2

    for row, line in enumerate(_build_lines(data)):
        draw.text((grid_x, GRID_Y + row * CELL_H), ''.join(line), font=font, fill=BLACK)

    _dashed_rule(draw, GRID_Y + 2 * CELL_H + CELL_H // 2, grid_x, grid_x + grid_w)
    _dashed_rule(draw, GRID_Y + 10 * CELL_H + CELL_H // 2, grid_x, grid_x + grid_w)

    return finalize_image_common(img, rotate=rotate, invert=invert)
