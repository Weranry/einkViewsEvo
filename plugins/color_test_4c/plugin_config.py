"""color_test_4c 插件默认配置。

元信息唯一来源是 `plugin.json`；这里只放视图的默认业务参数与旋转 / 反色默认值。
`city` / `days` 归横向天气面板，`source` 归竖向热榜；两个视图都通过 `**kwargs`
接收全部业务参数，用不到的键自然忽略。
"""

CONFIG_LABELS = {
    "DEFAULT_ARGS": {
        "label": "默认参数",
        "desc": "视图的默认查询参数；URL 显式传了的参数以 URL 为准",
    },
    "DEFAULT_ROTATE": {
        "label": "默认旋转角度",
        "desc": "0 / 90 / 180 / 270；URL 传了 rotate 时以 URL 为准",
    },
    "DEFAULT_INVERT": {
        "label": "默认反色",
        "desc": "开启后默认反色显示；URL 传了 invert 时以 URL 为准",
    },
}

DEFAULT_ARGS = {
    "city": "上海",
    "source": "baidu",
    "days": 5,
}

# URL 显式传参时按声明强转并校验，非法值直接 400，不静默回落
VIEW_ARGS_SCHEMA = {
    "city": {
        "type": "str",
        "label": "城市",
        "description": "天气面板的城市名，经 Open-Meteo geocoding 解析为坐标",
    },
    "source": {
        "type": "enum",
        "label": "热榜来源",
        "options": [
            {"value": "baidu", "label": "百度热搜"},
            {"value": "juejin", "label": "掘金热榜"},
        ],
        "description": "竖向热榜的数据来源",
    },
    "days": {
        "type": "int",
        "label": "预报天数",
        "min": 3,
        "max": 7,
        "description": "天气面板取几日预报，界面展示前 5 天",
    },
}

DEFAULT_ROTATE = 0
DEFAULT_INVERT = False
