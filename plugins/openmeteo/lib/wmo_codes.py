"""WMO 天气码 → 中文天气名 + MeteoconsMono.ttf 码点。

Meteocons Mono 的字形名与形状一一对应，码点按字体自带的 U+E000 起顺序排列
（见 `assets/fonts/MeteoconsMono.ttf`）。夜间变体只在实况视图 is_day=0 时启用；
逐日预报没有昼夜标志，统一用白天字形。
"""

_SUN = 0xE009                  # clear-day
_MOON = 0xE00A                 # clear-night
_SUN_SMALL = 0xE0D1            # mostly-clear-day
_MOON_CLOUD = 0xE0DA           # mostly-clear-night
_SUN_CLOUD = 0xE0FF            # partly-cloudy-day
_PARTLY_CLOUDY_NIGHT = 0xE108  # partly-cloudy-night
_CLOUD = 0xE0E4                # overcast
_FOG = 0xE0B2                  # fog
_DRIZZLE = 0xE01F              # drizzle
_SLEET = 0xE12E                # sleet
_RAIN = 0xE127                 # rain
_RAIN_HEAVY = 0xE03A           # extreme-rain
_SNOW = 0xE131                 # snow
_SNOW_HEAVY = 0xE03D           # extreme-snow
_SHOWER = 0xE104               # partly-cloudy-day-rain
_SHOWER_NIGHT = 0xE10D         # partly-cloudy-night-rain
_SHOWER_HEAVY = 0xE029         # extreme-day-rain
_SHOWER_HEAVY_NIGHT = 0xE036   # extreme-night-rain
_SNOW_SHOWER = 0xE107          # partly-cloudy-day-snow
_SNOW_SHOWER_NIGHT = 0xE110    # partly-cloudy-night-snow
_SNOW_SHOWER_HEAVY = 0xE02C    # extreme-day-snow
_SNOW_SHOWER_HEAVY_NIGHT = 0xE039  # extreme-night-snow
_THUNDER = 0xE160              # thunderstorms-day-rain
_THUNDER_NIGHT = 0xE19A        # thunderstorms-night-rain
_THUNDER_HAIL = 0xE15E         # thunderstorms-day-hail
_THUNDER_HAIL_NIGHT = 0xE198   # thunderstorms-night-hail
_UNKNOWN = 0xE0E3              # not-available

# WMO 码 → (中文名, 白天字形, 夜间字形；None 表示无夜间变体)
_WMO = {
    0:  ('晴', _SUN, _MOON),
    1:  ('晴间多云', _SUN_SMALL, _MOON_CLOUD),
    2:  ('多云', _SUN_CLOUD, _PARTLY_CLOUDY_NIGHT),
    3:  ('阴', _CLOUD, None),
    45: ('雾', _FOG, None),
    48: ('雾凇', _FOG, None),
    51: ('毛毛雨', _DRIZZLE, None),
    53: ('细雨', _DRIZZLE, None),
    55: ('毛毛雨', _DRIZZLE, None),
    56: ('冻雨', _SLEET, None),
    57: ('冻雨', _SLEET, None),
    61: ('小雨', _RAIN, None),
    63: ('中雨', _RAIN, None),
    65: ('大雨', _RAIN_HEAVY, None),
    66: ('冻雨', _SLEET, None),
    67: ('冻雨', _SLEET, None),
    71: ('小雪', _SNOW, None),
    73: ('中雪', _SNOW, None),
    75: ('大雪', _SNOW_HEAVY, None),
    77: ('雪', _SNOW, None),
    80: ('阵雨', _SHOWER, _SHOWER_NIGHT),
    81: ('阵雨', _SHOWER, _SHOWER_NIGHT),
    82: ('强阵雨', _SHOWER_HEAVY, _SHOWER_HEAVY_NIGHT),
    85: ('阵雪', _SNOW_SHOWER, _SNOW_SHOWER_NIGHT),
    86: ('强阵雪', _SNOW_SHOWER_HEAVY, _SNOW_SHOWER_HEAVY_NIGHT),
    95: ('雷阵雨', _THUNDER, _THUNDER_NIGHT),
    96: ('强雷阵雨', _THUNDER_HAIL, _THUNDER_HAIL_NIGHT),
    99: ('雷阵雨伴有冰雹', _THUNDER_HAIL, _THUNDER_HAIL_NIGHT),
}


_WMO_EN = {
    0: 'CLEAR', 1: 'MAINLY CLEAR', 2: 'PARTLY CLOUDY', 3: 'OVERCAST',
    45: 'FOG', 48: 'RIME FOG',
    51: 'LIGHT DRIZZLE', 53: 'DRIZZLE', 55: 'DENSE DRIZZLE',
    56: 'FREEZING DRIZZLE', 57: 'FREEZING DRIZZLE',
    61: 'LIGHT RAIN', 63: 'RAIN', 65: 'HEAVY RAIN',
    66: 'FREEZING RAIN', 67: 'FREEZING RAIN',
    71: 'LIGHT SNOW', 73: 'SNOW', 75: 'HEAVY SNOW', 77: 'SNOW GRAINS',
    80: 'RAIN SHOWERS', 81: 'RAIN SHOWERS', 82: 'VIOLENT SHOWERS',
    85: 'SNOW SHOWERS', 86: 'SNOW SHOWERS',
    95: 'THUNDERSTORM', 96: 'THUNDERSTORM HAIL', 99: 'THUNDERSTORM HAIL',
}


def describe_en(code):
    """WMO 码 → 英文天气名（MCDU 页用，全大写）"""
    try:
        return _WMO_EN.get(int(code), 'UNKNOWN')
    except (TypeError, ValueError):
        return 'UNKNOWN'


def describe(code, is_day=True):
    """WMO 码 → (中文名, 图标字符)。未知码回落到 N/A 字形。"""
    try:
        name, day_glyph, night_glyph = _WMO[int(code)]
    except (KeyError, TypeError, ValueError):
        return '未知', chr(_UNKNOWN)
    if not is_day and night_glyph is not None:
        return name, chr(night_glyph)
    return name, chr(day_glyph)


_WIND_SECTORS = ('北', '东北', '东', '东南', '南', '西南', '西', '西北')


def wind_direction(deg):
    """风向角度（来向，0=北）→ 八方位中文"""
    try:
        deg = float(deg)
    except (TypeError, ValueError):
        return ''
    return _WIND_SECTORS[round(deg / 45) % 8]
