"""color_test 插件默认配置。

元信息唯一来源是 `plugin.json`；本插件没有业务参数，只保留旋转 / 反色默认值。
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

DEFAULT_ARGS = {}
DEFAULT_ROTATE = 0
DEFAULT_INVERT = False
