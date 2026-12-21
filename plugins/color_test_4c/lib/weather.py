"""Open-Meteo 免密钥天气取数：实况 + 未来 12 小时 + 逐日预报。

本插件刻意不引用其它插件（如 openmeteo）的取数模块：插件之间除必要外不互相
依赖，WMO 天气码映射与 Meteocons 字形码点在这里自带一份，删掉别的插件本插件照常出图。

`timezone=auto` 让 Open-Meteo 返回的时间字符串就是当地时区的本地时间，视图直接
展示、无需换算；城市解析走同一个 Open-Meteo geocoding，无需另外的密钥。
"""
import datetime
from urllib.parse import urlencode

import httpx

from modules.errors.errors import ParamError

GEOCODE_URL = 'https://geocoding-api.open-meteo.com/v1/search'
DEFAULT_HOST = 'api.open-meteo.com'
TIMEOUT = 10.0

WEEKDAYS = ('周一', '周二', '周三', '周四', '周五', '周六', '周日')

# 实况字段尽量取全：面板上的 8 项指标、日出日落、体感都从这里来
_CURRENT_FIELDS = (
    'temperature_2m,relative_humidity_2m,apparent_temperature,is_day,'
    'precipitation,rain,showers,snowfall,weather_code,cloud_cover,'
    'pressure_msl,surface_pressure,wind_speed_10m,wind_direction_10m,'
    'wind_gusts_10m,dew_point_2m,visibility,uv_index'
)
# 未来 12 小时的温度和降水概率：底部曲线用
_HOURLY_FIELDS = 'temperature_2m,precipitation_probability,weather_code,is_day'
_DAILY_FIELDS = (
    'weather_code,temperature_2m_max,temperature_2m_min,sunrise,sunset,'
    'precipitation_probability_max,uv_index_max,wind_speed_10m_max,'
    'wind_gusts_10m_max,precipitation_sum'
)

# —— WMO 天气码 → 中文名 + Meteocons Mono 字形码点（字体自带 U+E000 起顺序排列） ——
_SUN = 0xE009
_MOON = 0xE00A
_SUN_SMALL = 0xE0D1
_MOON_CLOUD = 0xE0DA
_SUN_CLOUD = 0xE0FF
_PARTLY_CLOUDY_NIGHT = 0xE108
_CLOUD = 0xE0E4
_FOG = 0xE0B2
_DRIZZLE = 0xE01F
_SLEET = 0xE12E
_RAIN = 0xE127
_RAIN_HEAVY = 0xE03A
_SNOW = 0xE131
_SNOW_HEAVY = 0xE03D
_SHOWER = 0xE104
_SHOWER_NIGHT = 0xE10D
_SHOWER_HEAVY = 0xE029
_SHOWER_HEAVY_NIGHT = 0xE036
_SNOW_SHOWER = 0xE107
_SNOW_SHOWER_NIGHT = 0xE110
_SNOW_SHOWER_HEAVY = 0xE02C
_SNOW_SHOWER_HEAVY_NIGHT = 0xE039
_THUNDER = 0xE160
_THUNDER_NIGHT = 0xE19A
_THUNDER_HAIL = 0xE15E
_THUNDER_HAIL_NIGHT = 0xE198
_UNKNOWN = 0xE0E3

_WMO = {
    0: ('晴', _SUN, _MOON),
    1: ('晴间多云', _SUN_SMALL, _MOON_CLOUD),
    2: ('多云', _SUN_CLOUD, _PARTLY_CLOUDY_NIGHT),
    3: ('阴', _CLOUD, None),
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
    99: ('雷阵雨伴冰雹', _THUNDER_HAIL, _THUNDER_HAIL_NIGHT),
}

_WIND_SECTORS = ('北', '东北', '东', '东南', '南', '西南', '西', '西北')


def _as_float(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value, default=0):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def describe(code, is_day=True):
    """WMO 码 → (中文天气名, 图标字符)；未知码回落到 N/A 字形。"""
    try:
        name, day_glyph, night_glyph = _WMO[int(code)]
    except (KeyError, TypeError, ValueError):
        return '未知', chr(_UNKNOWN)
    if not is_day and night_glyph is not None:
        return name, chr(night_glyph)
    return name, chr(day_glyph)


def wind_direction(deg):
    """风向角度（来向，0=北）→ 八方位中文"""
    value = _as_float(deg)
    if value is None:
        return ''
    return _WIND_SECTORS[round(value / 45) % 8]


def _hour_label(iso_time):
    """'2026-12-18T17:00' → '17'（底部曲线只放小时数）"""
    text = str(iso_time or '')
    return text[11:13] if len(text) >= 13 else ''


def _clock(iso_time):
    """'2026-12-18T06:46' → '06:46'"""
    text = str(iso_time or '')
    return text[11:16] if len(text) >= 16 else ''


def _weekday_cn(date_str):
    try:
        return WEEKDAYS[datetime.date.fromisoformat(str(date_str)).weekday()]
    except (TypeError, ValueError):
        return ''


async def _get_json(client, url):
    try:
        response = await client.get(url)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError as exc:
        raise ParamError(f'天气数据获取失败: {type(exc).__name__}: {exc}')


async def resolve_location(client, city, lat, lon):
    """坐标优先；否则城市名走 Open-Meteo geocoding。返回 (显示名, lat, lon)。"""
    has_lat = lat is not None and str(lat).strip() != ''
    has_lon = lon is not None and str(lon).strip() != ''
    if has_lat and has_lon:
        lat_v, lon_v = _as_float(lat, 0.0), _as_float(lon, 0.0)
        return (city or '').strip() or f'{lat_v:.2f},{lon_v:.2f}', lat_v, lon_v

    name = (city or '').strip()
    if not name:
        raise ParamError('缺少参数: 请提供 city 或 lat/lon')
    query = urlencode({'name': name, 'count': 1, 'language': 'zh', 'format': 'json'})
    payload = await _get_json(client, f'{GEOCODE_URL}?{query}')
    results = payload.get('results') or []
    if not results:
        raise ParamError(f'无法找到城市: {name}')
    hit = results[0]
    label = hit.get('name') or name
    admin = hit.get('admin1') or ''
    # 直辖市/同名省份（上海 vs 上海市）不重复拼接，避免出现「上海·上海市」
    if admin and label not in admin and admin not in label:
        label = f'{label}·{admin}'
    return label, _as_float(hit.get('latitude'), 0.0), _as_float(hit.get('longitude'), 0.0)


def build_url(lat, lon, days, host=None):
    query = {
        'latitude': lat,
        'longitude': lon,
        'current': _CURRENT_FIELDS,
        'hourly': _HOURLY_FIELDS,
        'daily': _DAILY_FIELDS,
        'timezone': 'auto',
        'forecast_days': max(1, min(_as_int(days, 5), 7)),
    }
    return f'https://{(host or DEFAULT_HOST).strip()}/v1/forecast?{urlencode(query)}'


def _parse_hourly(hourly, current_time, count=12):
    """从当前小时起取 count 个小时的温度与降水概率。"""
    times = hourly.get('time') or []
    temps = hourly.get('temperature_2m') or []
    probs = hourly.get('precipitation_probability') or []
    days = hourly.get('is_day') or []

    current_hour = str(current_time or '')[:13]
    start = 0
    for index, stamp in enumerate(times):
        if str(stamp)[:13] == current_hour:
            start = index
            break

    items = []
    for offset in range(count):
        index = start + offset
        if index >= len(times):
            break
        items.append({
            'hour': _hour_label(times[index]),
            'temp': _as_float(temps[index] if index < len(temps) else None),
            'prob': _as_int(probs[index] if index < len(probs) else 0),
            'is_day': bool(_as_int(days[index], 1) if index < len(days) else 1),
        })
    return items


def parse(payload, name, lat, lon):
    current_raw = payload.get('current') or {}
    code = _as_int(current_raw.get('weather_code'), 999)
    is_day = bool(_as_int(current_raw.get('is_day'), 1))
    condition, icon = describe(code, is_day)

    current = {
        'time': str(current_raw.get('time') or ''),
        'temp': _as_float(current_raw.get('temperature_2m'), 0.0),
        'feels': _as_float(current_raw.get('apparent_temperature'), 0.0),
        'humidity': _as_int(current_raw.get('relative_humidity_2m')),
        'dew': _as_float(current_raw.get('dew_point_2m'), 0.0),
        'pressure': _as_float(current_raw.get('pressure_msl'), 0.0),
        'visibility': _as_float(current_raw.get('visibility'), 0.0),
        'cloud': _as_int(current_raw.get('cloud_cover')),
        'uv': _as_float(current_raw.get('uv_index'), 0.0),
        'precip': _as_float(current_raw.get('precipitation'), 0.0),
        'snow': _as_float(current_raw.get('snowfall'), 0.0),
        'wind': _as_float(current_raw.get('wind_speed_10m'), 0.0),
        'gust': _as_float(current_raw.get('wind_gusts_10m'), 0.0),
        'wind_dir': wind_direction(current_raw.get('wind_direction_10m')),
        'is_day': is_day,
        'code': code,
        'condition': condition,
        'icon': icon,
    }

    daily_raw = payload.get('daily') or {}
    dates = daily_raw.get('time') or []
    codes = daily_raw.get('weather_code') or []
    tmaxs = daily_raw.get('temperature_2m_max') or []
    tmins = daily_raw.get('temperature_2m_min') or []
    sunrises = daily_raw.get('sunrise') or []
    sunsets = daily_raw.get('sunset') or []
    probs = daily_raw.get('precipitation_probability_max') or []
    uvs = daily_raw.get('uv_index_max') or []

    daily = []
    for index, date_str in enumerate(dates):
        day_code = _as_int(codes[index] if index < len(codes) else 999, 999)
        day_condition, day_icon = describe(day_code)
        daily.append({
            'date': date_str,
            'weekday': _weekday_cn(date_str),
            'code': day_code,
            'condition': day_condition,
            'icon': day_icon,
            'tmax': _as_float(tmaxs[index] if index < len(tmaxs) else None, 0.0),
            'tmin': _as_float(tmins[index] if index < len(tmins) else None, 0.0),
            'sunrise': _clock(sunrises[index]) if index < len(sunrises) else '',
            'sunset': _clock(sunsets[index]) if index < len(sunsets) else '',
            'prob': _as_int(probs[index]) if index < len(probs) else 0,
            'uv': _as_float(uvs[index]) if index < len(uvs) else 0.0,
        })

    return {
        'location': {'name': name, 'lat': lat, 'lon': lon,
                     'timezone': payload.get('timezone', '')},
        'current': current,
        'hourly': _parse_hourly(payload.get('hourly') or {}, current['time']),
        'daily': daily,
    }


async def fetch_weather(city=None, lat=None, lon=None, days=5, host=None, **_ignored):
    """实况 + 12 小时 + 逐日预报；网络或解析失败抛 ParamError(400)。"""
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        name, lat_v, lon_v = await resolve_location(client, city, lat, lon)
        payload = await _get_json(client, build_url(lat_v, lon_v, days, host))
    return parse(payload, name, lat_v, lon_v)
