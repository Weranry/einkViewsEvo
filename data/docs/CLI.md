# 命令行

进程外的管理入口，不需要启动服务、不需要打开面板就能看状态、查更新、重启、备份。
所有写操作都先打印计划，加 `-y` 才真正落库或落盘。

```bash
einkviews                 # 不带参数进交互，提示符 eink>，exit 退出
einkviews --help          # 总览
einkviews status          # 单次执行
```

`einkviews` 是放进 PATH 里的壳，内部等价于 `python -B modules/cli/__main__.py "$@"`（在项目根目录也可用 `python -B -m modules.cli "$@"`）；没装壳时直接用后者。

壳由服务首次启动时自己写（`run.py` → `modules/cli/entry.py`，幂等），也可手动：

```
einkviews self status       # 壳在哪、存不存在、在不在 PATH
einkviews self install      # 写壳并追加进用户 PATH（-f 强制重写）
einkviews self uninstall    # 删壳
```

| 平台 | 壳位置 |
| --- | --- |
| Windows | `%LOCALAPPDATA%\eInkViews\bin\einkviews.cmd`，并追加进用户 PATH |
| Linux | `~/.local/bin/einkviews`（一般已在 PATH，不在只提示不写 profile） |

只追加 PATH 不动存量顺序；壳内容一致不重写；安装失败只记一行日志，不拦服务启动。

服务内控制台（启动服务后在终端敲命令的那个 `>>>`）与这里共用同一份实现：
`status` / `doctor` / `update` / `cfg` 这些命令在 `>>>` 下直接输入即可，参数照写。

## 命令一览

| 命令 | 作用 |
| --- | --- |
| `status` | 版本、模式、端口、本次与累计运行时长、库大小、账号/用户组/激活码计数、插件数、git 状态 |
| `uptime [-n 5]` | 本次运行时长、累计运行、首次启动时间、最近几次启动会话与请求量 |
| `doctor` | 七项自检：库完整性、端口、git 远端、依赖、插件清单、时区、磁盘 |
| `update check` | 检查远端是否有更新，打印本地与远端提交、影响文件数、耗时 |
| `update apply [--dry-run] [-y] [--restart]` | 应用更新；默认只预演，`-y` 执行，`--restart` 更新后重启 |
| `update history [-n 10]` | 最近的版本提交记录 |
| `svc status` | systemd 单元是否 active、MainPID、端口 |
| `svc restart` | 重启服务（有 sudo 走 systemctl，没有则 kill MainPID 让 systemd 拉起） |
| `svc install` | 打印一份可直接落地的 systemd unit |
| `reload` | 等价于 `svc restart` |
| `plugin list` | 插件清单：开关状态、版本、描述 |
| `plugin on/off <name>` | 启用 / 禁用插件（重启后生效） |
| `cfg list [--show]` | 全部配置项的生效值与来源（`db` 覆盖 / `config` 默认） |
| `cfg get <KEY> [--show]` | 单项配置 |
| `cfg set <KEY> <VALUE> -y` | 写入配置覆盖（走与面板相同的服务端校验） |
| `cache stat` / `cache clear` | 字体与图片缓存统计 / 清空 |
| `log tail [-n 50]` / `log errors [-n 20]` | 进程日志尾部 / 最近的 WARN、ERROR |
| `db info` | 库路径、大小、表数量、integrity、journal 模式 |
| `db backup [-o FILE]` | 用 SQLite 在线备份接口导出一份热备 |
| `db vacuum` | 压缩库文件，打印前后大小 |
| `acct list` | 账号列表：ID、用户名、用户组、状态、到期日 |
| `acct enable/disable <name>` | 启用 / 禁用账号（启用即视为审核通过） |
| `acct passwd <name> -y` | 重置登录口令（运行时用 getpass 输入，不进 shell 历史） |
| `code list` | 激活码列表：用量、到期、状态 |
| `code revoke <code>` | 停用某个激活码 |
| `docs` | 文档站是随服务自动刷新的，这里只提示、不重建 |
| `self status` / `self install` / `self uninstall` | 入口壳 `einkviews` 的状态、安装、卸载 |
| `shell` | 交互式会话，一行一条，`exit` 退出 |

参数用 `--help` 看，例：`einkviews update --help`。

## 常用流程

### 检查并应用更新

```bash
einkviews update check
```

```
remote      origin/main
local       1.0.68  199488c
remote_rev  1.0.68  199488c
state       up_to_date
files       0
spent    1.7s
```

有更新时先预演，确认要覆盖哪些文件：

```bash
einkviews update apply --dry-run
```

```
将更新到 origin/main  199488c
影响文件 5 个：
  modules/admin_ui/html/admin.html
  modules/admin_ui/web/admin-0vBfbS.js
  ...
```

再执行并重启：

```bash
einkviews update apply -y --restart
```

更新只覆盖白名单路径（`modules`、`public`、`run.py`、`app.py`、`config.py`、`requirements*.txt`），
`plugins/`、`data/` 与你自己的改动不会被碰；覆盖后会推进 HEAD 并清掉远端已删除的旧文件，
避免 React 产物一代代往下堆。

### 排障

```bash
einkviews doctor
```

```
  db        ok    integrity ok  940.0 KB  data/einkviews.db
  port      ok    5000 可连接
  git       ok    199488c 1.0.68  https://github.com/Weranry/einkViewsEvo.git  ssl=tlsv1.2
  deps      ok    已安装依赖自洽
  plugins   ok    14 个清单全部可解析
  tz        ok    offset=8  本机=中国标准时间 +0800
  disk      ok    107.0 GB 可用 / 350.0 GB 共  69% 已用
```

退出码非 0 表示有一项 `fail`，可以直接写进监控脚本。

### 改配置

```bash
einkviews cfg get DEFAULT_ROTATE
einkviews cfg set DEFAULT_ROTATE 90 -y
einkviews svc restart
```

配置写的是库里的覆盖值，与面板「设置」页同一张表、同一套校验；写完需要重启服务生效。

### 备份

```bash
einkviews db backup -o data/backup-before-upgrade.db
einkviews db vacuum
```

## 约定

- 退出码：`0` 成功、`1` 失败、`2` 参数或确认问题（缺 `-y` 也返回 2），便于 shell 与 cron 判断。
- 密钥类配置（`SENSITIVE_KEYS`）默认输出 `••••••`，加 `--show` 才给明码。
- 输出是纯文本竖排，没有 ANSI 序列时自动去色，`einkviews cfg list | grep KEY` 可直接用。
- `modules/cli/__main__.py` 与 `run.py` 一样关掉字节码写入，跑完不在目录里留 `__pycache__`。