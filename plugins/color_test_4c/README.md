# 四色信息屏（color_test_4c）

用 5.79 英寸 272×792 四色（白黑红黄）墨水屏做两块真实内容界面：竖屏是热榜，横屏是天气面板。两个视图都按 `bwry` 调色板出图，并在底部留一条四色校验色条，顺便检查发色与套色。

## 功能特性

- **竖屏热榜（v5xl 272×792）**：页头日期 + 榜首大卡（红色序号、热度、折行标题）+ 榜单列表（实心序号块、两行标题、1px 分隔线）。
- **横屏天气（h5xl 792×272）**：左栏实况（城市、日期、降水概率、大温度、天气图标）、中栏十项指标（体感 / 露点 / 湿度 / 云量 / 风速 / 阵风 / 气压 / 能见度 / 风向 / 紫外线）与日出日落、右栏未来 5 天预报、底部未来 12 小时温度曲线与黄色降水概率柱。
- **数据真实**：热榜取百度热搜或掘金热榜，天气取 Open-Meteo，均为免密钥公共接口。
- **断行可用**：中文逐字断行、英文与数字整词断行，带标点禁则与均衡折行，标题不会把 `Driver` 劈成 `Driv` + `er`。
- **四色校验**：底部四色色条 + 满屏红黄点缀，既能看内容也能看屏的发色与对齐。
- **黑白降级**：`cmode` 降到黑白时版面层级仍然成立（红色序号变黑、黄色色条变黑条）。

## 支持的尺寸

> **以下两个尺寸键为插件自定义非标准尺寸，框架 `canvas_factory.SIZES` 表中不存在 272×792 / 792×272。**
> 命名按约定使用 `hxxxx`（横屏）/ `vxxxx`（竖屏），具体像素尺寸以此表为准：
>
> | size | 方向 | 具体尺寸（像素） | 视图文件 | 调色板 | 框架 SIZES |
> | :--- | :--- | :--- | :--- | :--- | :--- |
> | `v5xl` | 竖屏 | **272 × 792** | `view/test/v5xl.py` | `bwry` | 无（自定义非标准尺寸） |
> | `h5xl` | 横屏 | **792 × 272** | `view/test/h5xl.py` | `bwry` | 无（自定义非标准尺寸） |
>
> 非标准尺寸不能走 `create_canvas('v5xl')`（它只认 `SIZES` 里的键），视图内用框架的
> `canvas_factory.create_custom_canvas(width, height, palette_key, cmode)` 按 `WIDTH` / `HEIGHT`
> 建 P 模式画布（调色板同样走 `map_palette`，`cmode` 降级规则照常生效）。
>
> 视图模块顶部的 `WIDTH` / `HEIGHT`（或 `SIZE = (宽, 高)`）就是该尺寸的声明：框架扫描视图时
> 读取它，设备上报 272×792 即可反查到 `v5xl`，设备配置页与面板尺寸展示也因此可用。

## 请求参数

| 参数 | 适用视图 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `source` | `v5xl` | `baidu` | 热榜来源：`baidu`（百度热搜）/ `juejin`（掘金热榜） |
| `city` | `h5xl` | `上海` | 城市名，经 Open-Meteo geocoding 解析 |
| `lat` / `lon` | `h5xl` | — | 直接给坐标时优先于 `city` |
| `host` | `h5xl` | `api.open-meteo.com` | 预报接口域名，可换成镜像实例 |
| `days` | `h5xl` | `5` | 预报天数，范围 3–7；界面展示前 5 天 |
| `tz` | `v5xl` | 框架时区 | 页头日期所用时区，可传 `Asia/Shanghai` 或小时偏移 |

`rotate` / `invert` / `cmode` / `format` / `size` 为框架保留参数，规则与其他插件一致。
URL 显式传入的业务参数会按 `plugin_config.py` 的 `VIEW_ARGS_SCHEMA` 强转并校验，非法值直接 400。

## 数据来源

| 数据 | 接口 | 说明 |
| :--- | :--- | :--- |
| 百度热搜 | `https://top.baidu.com/board?tab=realtime` | 榜单 JSON 嵌在 HTML 的 `<!--s-data:…-->` 里 |
| 掘金热榜 | `https://api.juejin.cn/content_api/v1/content/article_rank?category_id=1&type=hot` | 公开榜单接口，取 `hot_rank` 为热度 |
| 天气 | `https://api.open-meteo.com/v1/forecast` | 实况 + 逐时 + 逐日，`timezone=auto` |
| 城市解析 | `https://geocoding-api.open-meteo.com/v1/search` | 无坐标时把城市名解析为经纬度 |

取数代码都在插件自己的 `lib/` 下（`hotlist.py` / `weather.py`），WMO 天气码与 Meteocons 字形码点也自带一份——**不引用其它插件**，删掉天气或热榜插件本插件照常出图。

公共接口不可用时视图直接报错（`ParamError`，带 HTTP 状态或解析原因），不会返回占位图或假数据；百度热搜按 PC 浏览器 UA 取页面，个别网络被拦截时会返回 400。

## 快速预览链接

在运行主程序后，可直接点击查看效果：

- 竖屏热榜（百度热搜）：[http://127.0.0.1:5000/color_test_4c/view/test?size=v5xl](http://127.0.0.1:5000/color_test_4c/view/test?size=v5xl)
- 竖屏热榜（掘金）：[http://127.0.0.1:5000/color_test_4c/view/test?size=v5xl&source=juejin](http://127.0.0.1:5000/color_test_4c/view/test?size=v5xl&source=juejin)
- 横屏天气（上海）：[http://127.0.0.1:5000/color_test_4c/view/test?size=h5xl](http://127.0.0.1:5000/color_test_4c/view/test?size=h5xl)
- 横屏天气（北京）：[http://127.0.0.1:5000/color_test_4c/view/test?size=h5xl&city=北京](http://127.0.0.1:5000/color_test_4c/view/test?size=h5xl&city=北京)

## 版面口径

- 字号只用 16 的整数倍：竖屏 16 / 32 / 48，横屏 16 / 32 / 96。
- 红色只给页头定位块、榜首序号、前三名序号块、温度单位与最高温；黄色只给榜首卡的定位带与降水概率柱。
- 所有文字按墨迹包围盒落位（`utils.draw_at` / `draw_right`），中文、数字、图标共用同一套对齐口径。
- 底部四色色条按 `白 / 黑 / 红 / 黄` 顺序等分，可作为整屏发色与边距的参照。

## 目录结构

```text
color_test_4c/
├── __init__.py
├── README.md
├── plugin.json
├── plugin_config.py
├── routes.py
├── lib/
│   ├── __init__.py
│   ├── hotlist.py     # 百度热搜 / 掘金热榜取数
│   └── weather.py     # Open-Meteo 实况 + 逐时 + 逐日
└── view/
    └── test/
        ├── __init__.py
        ├── utils.py    # 折行、图标与色条（非尺寸辅助模块）
        ├── v5xl.py     # 272×792 竖屏热榜
        └── h5xl.py     # 792×272 横屏天气面板
```
