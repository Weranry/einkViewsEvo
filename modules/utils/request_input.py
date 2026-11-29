"""请求体 / JSON 字段解析的共用实现（管理端与设备端同一口径）。"""
import json


async def read_json_body(request, default=None):
    """安全解析 JSON 请求体：解析失败返回 default，避免每处都写一遍裸 except"""
    try:
        return await request.json()
    except Exception:
        return default


def json_object(raw):
    """JSON 列 / 字段 → dict；坏值一律当空字典（一条脏数据不该把接口打挂）"""
    if isinstance(raw, dict):
        return dict(raw)
    try:
        value = json.loads(raw or '{}')
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def int_field(body, key, default):
    """取整数字段；缺失或非法时用 default。

    注意 0 是合法值，不能用 `body.get(key) or default` 吞掉。
    """
    value = body.get(key)
    if value is None or value == '':
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
