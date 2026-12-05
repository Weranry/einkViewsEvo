# Miniflux 未读看板（miniflux）

把自建 [Miniflux](https://miniflux.app/) 的未读文章渲染到墨水屏，提供三种视图：

- **未读列表（unread）**：按发布时间倒序的未读文章，显示来源、标题与相对时间，顶部是未读总数
- **最新未读（latest）**：最近一条未读文章的标题与正文摘要，中/大屏附原文二维码
- **订阅统计（stats）**：未读总数与按 feed 汇总的未读排行

## 数据来源

Miniflux v2 REST API，认证走 `X-Auth-Token` 请求头：

| 接口 | 用途 |
| :--- | :--- |
| `GET /v1/entries?status=unread&order=published_at&direction=desc&limit=N` | 未读文章列表；响应里的 `total` 即未读总数 |
| `GET /v1/feeds` | 订阅源列表，用于统计视图显示 feed 名称 |
| `GET /v1/feeds/counters` | 每个 feed 的已读/未读计数，用于统计视图 |

插件不内置任何地址或密钥；取数结果有 60 秒进程内缓存，避免预渲染反复打后端。

## 支持的尺寸

| size | 分辨率 | unread | latest | stats |
| :--- | :--- | :---: | :---: | :---: |
| `hxl` | 384×184 | 6 条 | 标题 + 摘要 | TOP 5 |
| `h2xl` | 400×300 | 5 条 | 标题 + 摘要 + 二维码 | TOP 6 |
| `h4xl` | 800×480 | 双栏最多 14 条 | 大标题 + 长摘要 + 二维码 | 总览 + TOP 10 |

调色板固定为 `bwr`（黑 / 白 / 红）：品牌、来源与未读数字用红，正文用黑。

## 配置参数

| 参数名 | 类型 | 必填 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| `base_url` | string | 是 | 无 | Miniflux 后端地址，如 `https://reader.example.com`；也接受只写主机名（自动补 `https://`），误带 `/v1` 会自动去掉 |
| `api_key` | string | 是 | 无 | Miniflux API 密钥（设置 → API 密钥） |
| `limit` | int | 否 | `10` | 未读列表最多取多少条（1–50），同时限制统计视图的排行条数 |
| `category_id` | int | 否 | 无 | 只看某个 Miniflux 分类下的未读文章与订阅源（分类 ID 见 Miniflux 分类页） |
| `tz` | string | 否 | 框架默认 | 相对时间与日期标头的时区，如 `8` 或 `Asia/Shanghai` |

`base_url` 与 `api_key` 都可以由 URL 传入，也可以先到管理面板「插件配置」里把
`DEFAULT_ARGS` 的 `base_url` / `api_key` 预置好，之后 URL 只带业务参数。预置默认值
可以避免密钥出现在每次请求的 URL 里，推荐这样用。

## 快速预览

先启动主程序（`python run.py`），再把下面的地址替换成自己的后端地址与密钥：

```text
http://127.0.0.1:5000/miniflux/view/unread?size=hxl&base_url=你的地址&api_key=你的KEY
http://127.0.0.1:5000/miniflux/view/unread?size=h2xl&base_url=你的地址&api_key=你的KEY
http://127.0.0.1:5000/miniflux/view/unread?size=h4xl&base_url=你的地址&api_key=你的KEY&limit=14
http://127.0.0.1:5000/miniflux/view/latest?size=h2xl&base_url=你的地址&api_key=你的KEY
http://127.0.0.1:5000/miniflux/view/stats?size=h4xl&base_url=你的地址&api_key=你的KEY
http://127.0.0.1:5000/miniflux/json/entries?base_url=你的地址&api_key=你的KEY&limit=5
```

## 错误处理

- 缺少 `base_url` / `api_key` → 400，文案明确提示缺哪个参数
- 上游返回 401 / 403 → 400，提示检查 `api_key`
- 上游返回 404 → 400，提示检查 `base_url` 是否指向 Miniflux（不要带 `/v1`）
- 网络超时或非 200 → 400，带上异常类型 / HTTP 状态码
- 没有未读文章不是错误：列表与统计显示「全部已读」空态，最新视图也走同一空态

## 目录结构

```text
miniflux/
├── __init__.py
├── README.md
├── plugin.json
├── plugin_config.py
├── routes.py
├── lib/
│   └── fetcher.py        # Miniflux API 取数、缓存、HTML 正文清洗
├── json_module/
│   └── entries.py        # 未读文章 JSON 输出
└── view/
    ├── common.py         # 共享折行 / 测量 / 相对时间 / 条形图工具
    ├── unread/           # 未读列表：hxl / h2xl / h4xl
    ├── latest/           # 最新未读：hxl / h2xl / h4xl
    └── stats/            # 订阅统计：hxl / h2xl / h4xl
```
