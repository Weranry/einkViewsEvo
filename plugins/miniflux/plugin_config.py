"""Miniflux 插件默认配置。

元信息（名称、版本、描述、作者、最低框架版本、依赖）的唯一来源是 `plugin.json`，
本文件只放**真正会被请求读到的默认值**；面板「插件配置」弹窗列出的就是这里的配置项。

base_url 与 api_key 没有内置默认值：二者都可以由 URL 查询参数传入，也可以在
管理面板的「插件配置」里预置，之后 URL 里只带业务参数即可。
"""

# 配置项的可读名称与说明（面板「插件配置」弹窗用）。
# 未登记的键回落到显示原始键名，所以新增配置项时记得在这里补一行。
CONFIG_LABELS = {
    "DEFAULT_ARGS": {
        "label": "默认参数",
        "desc": "视图 / JSON 的默认查询参数；URL 显式传了的参数以 URL 为准",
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

# 参数表必须是扁平的：框架在 resolve_view_params() 里直接 update 合并。
# base_url：Miniflux 后端地址，如 https://reader.example.com（不要带 /v1）
# api_key：Miniflux API 密钥（设置 → API 密钥），以 X-Auth-Token 头发送
# limit：未读列表最多取多少条，同时也是统计视图的排行条数上限
# category_id：可选，只看某个分类下的未读文章
DEFAULT_ARGS = {
    "base_url": None,
    "api_key": None,
    "limit": 10,
    "category_id": None,
    "tz": None,
}

# URL 显式传了的业务参数在路由入口按声明强转并校验，非法值直接 400。
# 未列出的参数（base_url / api_key / tz）保持原样透传，不做类型干预。
VIEW_ARGS_SCHEMA = {
    "limit": {
        "type": "int",
        "label": "条数",
        "min": 1,
        "max": 50,
        "description": "未读列表最多取多少条；统计视图用它限制排行条数",
    },
    "category_id": {
        "type": "int",
        "label": "分类 ID",
        "min": 1,
        "description": "只看某个 Miniflux 分类下的未读文章与订阅源",
    },
}

DEFAULT_ROTATE = 0
DEFAULT_INVERT = False
