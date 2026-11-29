"""mmc_calendar 插件默认配置。

元信息唯一来源是 `plugin.json`；这里只放会被请求读到的默认值与参数声明。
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

# channel：秒秒测日历频道号，见 README 的频道对照表；默认 1（秒秒测老黄历）
DEFAULT_ARGS = {
    "channel": 1,
}
DEFAULT_ROTATE = 0
DEFAULT_INVERT = False

# 业务参数声明：入口强转 + 范围校验，避免类型错误拖到渲染层才炸
VIEW_ARGS_SCHEMA = {
    "channel": {"type": "int", "label": "频道号", "min": 1, "max": 999, "default": 1},
}
