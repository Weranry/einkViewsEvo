"""全局配置项的**唯一事实来源**。

每一行定义「这个键存在」以及它的中文标签 / 说明 / 分类。三处消费方都从这里取：

1. `modules/admin/config_routes.py` —— 面板渲染与导入导出的白名单（键集合 = 这里的键集合）；
2. `modules/i18n/registry.py` —— `config.lbl.*` / `config.desc.*` 的中文文案直接由这里派生，
   `catalog_zh.py` 不再重复一份（新增配置项只需改本文件 + 补英文翻译）；
3. 英文翻译：`catalog_en.py` 里同名键；缺英文时 `t()` 回落到这里的中文。

分类与类内小节：`CONFIG_GROUPS` 是唯一来源（键 → 分类 → 小节），
`CONFIG_LABELS` 里的 `category` 必须与它一致。
分类名本身是中文（前端拿它分组 / 排序 / 跳过，不能翻），取词时靠 `CATEGORY_SLUGS`
换成 `config.cat.<slug>`，两种语言共用同一个 slug。
"""

CONFIG_LABELS = {
    # ---- 功能开关：整体功能的开 / 关。一项配置就决定一整块界面与接口是否存在，
    #      所以单独成类放在最前，不必到各功能分类里去找 ----
    'VIRTUAL_DEVICE_ENABLED':    {'label':'启用无设备体验','desc':'True=个人中心显示「无设备体验」标签页，可用模拟屏试渲染；False=隐藏该标签页并关闭模拟屏取图接口。真机与策略不受影响','category':'功能'},
    'FIRMWARE_FLASH_ENABLED':    {'label':'启用固件刷写','desc':'True=首页页脚显示刷写入口并开放 /flash 与固件接口；False=隐藏入口并关闭页面与接口。仅本地部署（dev / prod）生效','category':'功能'},
    'DEFAULT_ROTATE':            {'label':'默认旋转角度','desc':'图片默认旋转角度（0/90/180/270）','category':'显示'},
    'DEFAULT_INVERT':            {'label':'默认反色','desc':'True=反色显示, False=正常','category':'显示'},
    'DEFAULT_JPEG_QUALITY':      {'label':'JPEG 质量','desc':'0-100，越高越清晰文件越大','category':'显示'},
    'DEFAULT_WEBP_QUALITY':      {'label':'WebP 质量','desc':'0-100，越高越清晰文件越大','category':'显示'},
    'DEFAULT_PNG_COMPRESS_LEVEL':{'label':'PNG 压缩等级','desc':'0-9，0=无压缩, 9=最高压缩','category':'显示'},
    'DEFAULT_TIFF_COMPRESSION':  {'label':'TIFF 压缩方式','desc':'tiff_lzw / tiff_zlib / raw','category':'显示'},
    'DEFAULT_IMAGE_FORMAT':      {'label':'默认输出格式','desc':'jpg / png / bmp / webp / tiff / gif','category':'显示'},
    'IMAGE_FORMAT_BLACKLIST':    {'label':'输出格式黑名单','desc':'禁止生成的图片格式，节省恶意请求开销','category':'显示'},
    'DEFAULT_TIMEZONE_OFFSET':   {'label':'默认时区偏移','desc':'小时，如中国=8，印度=5.5','category':'显示'},
    'EDGE_CACHE_TTL':            {'label':'边缘缓存 TTL','desc':'秒；Vercel 边缘节点缓存设备出图的时长。命中缓存时函数不执行，也就不计鉴权、限流与日志。仅 Vercel 部署生效','category':'性能'},
    'AUTH_ENABLE':               {'label':'启用鉴权','desc':'True=启用用户认证, False=跳过鉴权','category':'访问'},
    'AUTH_WHITELIST':            {'label':'鉴权白名单','desc':'免鉴权的路径前缀列表','category':'访问'},
    'EVKEY_APPROVAL_REQUIRED':   {'label':'EVkey 申请需审批','desc':'True=管理员审批后发放, False=自动批准','category':'访问'},
    'CACHE_MAXSIZE':             {'label':'字体缓存条目','desc':'字体缓存（LRU，不过期）最多保留的字号条目数','category':'性能'},
    'RATE_LIMIT_ENABLE':         {'label':'启用限流','desc':'True=开启请求频率限制','category':'限制'},
    'RATE_LIMIT_PER_MINUTE':     {'label':'每分钟最大请求','desc':'无用户组身份时的兜底：每个 EVkey 每分钟最多请求数','category':'限制'},
    'RATE_LIMIT_PER_HOUR':       {'label':'每小时最大请求','desc':'无用户组身份时的兜底：每个 EVkey 每小时最多请求数','category':'限制'},
    'RATE_LIMIT_WHITELIST':      {'label':'限流白名单','desc':'不参与限流的路径前缀','category':'限制'},
    'RATE_LIMITER_STORE_MAXSIZE':{'label':'限流器存储上限','desc':'限流器内存中最多追踪的 EVkey 数','category':'限制'},
    'MAX_REQUEST_BODY_MB':       {'label':'请求体大小上限','desc':'MB；单个请求体超过该大小直接返回 413，不再读进内存；0=不限。备份上传按自己的「备份上传上限」判定，不适用此项。仅本地部署生效（Vercel 由平台限制）','category':'限制'},
    'MAX_CONCURRENT_RENDERS':    {'label':'最大并发渲染数','desc':'同时渲染视图的上限，CPU密集型；0 = 不限；用户组自身的并发设置优先级高于此项','category':'限制'},
    'RENDER_SEMAPHORE_MAXSIZE':  {'label':'渲染信号量上限','desc':'内存中最多缓存的账号并发信号量数，超出按最久未用淘汰；0 = 不限','category':'限制'},
    'RENDER_SLOW_MS':            {'label':'渲染慢阈值','desc':'单次渲染超过该毫秒数时健康检查给出告警','category':'限制'},
    'DB_READ_POOL_SIZE':         {'label':'只读连接池上限','desc':'只读查询的并发连接数；0 = 不限。写仍为单连接 + 全局锁，此项只影响读查询的并发度','category':'限制'},
    'STATS_FLUSH_INTERVAL':      {'label':'统计刷入间隔','desc':'统计数据写入数据库的间隔秒数','category':'数据'},
    'LOG_QUEUE_MAXSIZE':         {'label':'日志队列上限','desc':'内存中排队等待写入的日志条目数','category':'数据'},
    'REQUEST_LOG_RETENTION_DAYS':{'label':'日志保留天数','desc':'超过天数的日志自动清理','category':'数据'},
    'REQUEST_LOG_MAX_ROWS':      {'label':'日志栈深度','desc':'日志表最大条数，超出淘汰最旧记录（0=不限）','category':'数据'},
    'LOG_CLEANUP_CYCLES':        {'label':'日志清理周期','desc':'STATS_FLUSH_INTERVAL 的倍数','category':'数据'},
    'LOG_EXPORT_MAX_ROWS':       {'label':'日志导出上限','desc':'单次导出最多行数','category':'数据'},
    'AUDIT_LOG_MAX_ROWS':        {'label':'审计保留条数','desc':'审计日志最大条数，超出淘汰最旧记录（0=不限）','category':'数据'},
    'AUDIT_LOG_RETENTION_DAYS':  {'label':'审计保留天数','desc':'超过天数的审计日志自动清理（0=不限）','category':'数据'},
    'DEVICE_TELEMETRY_RETENTION_DAYS':{'label':'遥测保留天数','desc':'超过天数的设备遥测记录自动清理（0=不清理）','category':'数据'},
    'DEVICE_IMAGE_CACHE_MAX_MB': {'label':'设备图片缓存上限','desc':'MB；device_last 回退图与 device_thumbs 缩略图的总占用上限，超出后按最久未更新淘汰整台设备的图片（0=不限容量，仍会清理已解绑设备的残留）。淘汰后设备渲染失败时不再回退旧图，后台缩略图缺失会从最近图片重新生成','category':'设备'},
    'DEVICE_RENDER_CACHE_TTL':   {'label':'取图渲染缓存时长','desc':'秒；同「插件 + 路由 + 最终参数」的成品图在本进程内复用多久，命中时省掉一次完整渲染（实测一次 12–40ms）。0 = 关闭。缓存过久会让时钟 / 天气这类随时间变化的视图显示旧内容','category':'设备'},
    'DEVICE_RENDER_CACHE_MB':    {'label':'取图渲染缓存上限','desc':'MB；按需渲染成品的内存缓存预算，超出按最久未用淘汰（0 = 关闭）。只作用于本实例，与磁盘上的回退图 / 缩略图容量上限互不影响','category':'设备'},
    'ACCOUNT_STATS_RETENTION_DAYS':{'label':'账号用量保留天数','desc':'账号维度用量（账号×插件×天）超期自动清理；0=不清理','category':'数据'},
    'NOTIFICATION_RETENTION_DAYS':{'label':'通知保留天数','desc':'站内通知超期自动清理（未读同样回收）；0=不清理','category':'数据'},
    'LOG_FILE':                  {'label':'进程日志文件','desc':'进程日志（启动提示/告警/异常堆栈）的文件出口；留空 = 只写 stdout。请求日志进数据库，不受此项影响','category':'数据'},
    'LOG_MAX_BYTES':             {'label':'日志文件上限','desc':'字节；单个进程日志文件超过该大小即轮转；0 = 不按大小轮转（一直追加）','category':'数据'},
    'LOG_BACKUP_COUNT':          {'label':'日志保留份数','desc':'轮转时保留 xxx.log.1 / .2 … 的份数；0 = 不留历史（超出即清空当前文件）','category':'数据'},
    'AUTH_CACHE_TTL':            {'label':'认证缓存 TTL','desc':'用户查询缓存过期秒数','category':'性能'},
    'AUTH_CACHE_MAXSIZE':        {'label':'认证缓存上限','desc':'认证缓存最大条目数；建议不小于在线设备数（每个活跃 EVkey 一条），偏小会让每个请求都回落到查库','category':'性能'},
    'LOGIN_BY_NAME':             {'label':'账号名登录','desc':'True=允许用账号名登录；False=输入账号名一律按凭据错误处理。与 UID / 邮箱登录至少保留一种','category':'访问'},
    'LOGIN_BY_UID':              {'label':'UID 登录','desc':'True=允许用纯数字 UID 登录；False=输入纯数字一律按凭据错误处理。与账号名 / 邮箱登录至少保留一种','category':'访问'},
    'LOGIN_BY_EMAIL':            {'label':'邮箱登录','desc':'True=允许用账号绑定的邮箱登录；False=输入含 @ 一律按凭据错误处理。与账号名 / UID 登录至少保留一种','category':'访问'},
    'LOGIN_GUARD_ENABLE':        {'label':'启用登录防撞库','desc':'True=连续登录失败达阈值后临时锁定','category':'访问'},
    'LOGIN_MAX_FAILS':           {'label':'失败次数阈值','desc':'窗口内连续失败达到该次数即锁定（按账号与来源 IP 分别计数）','category':'访问'},
    'LOGIN_WINDOW_SECONDS':      {'label':'失败计数窗口','desc':'秒；只统计该时间窗内的失败次数','category':'访问'},
    'LOGIN_LOCK_SECONDS':        {'label':'锁定时长','desc':'秒；触发后需等待多久才能再次尝试登录','category':'访问'},
    'LOGIN_GUARD_MAXSIZE':       {'label':'防撞库存储上限','desc':'内存中最多追踪的账号/IP 条目数','category':'访问'},
    'TRUST_PROXY_HEADERS':       {'label':'信任代理来源 IP','desc':'True=取 X-Forwarded-For 最右一跳（代理后部署必须开，否则所有人共用一份限流额度、还能把管理员一起锁在门外）；False=只认直连地址，伪造头无效','category':'访问'},
    'JWT_REMEMBER_DAYS':         {'label':'保持登录天数','desc':'登录页勾选「保持登录」时的会话有效天数；0 = 永久（不设过期时间）。不勾选则为浏览器会话，关闭浏览器即失效','category':'访问'},
    'PRERENDER_ENABLE':          {'label':'启用定时预渲染','desc':'False=停止调度，同时不再命中成品图缓存','category':'任务'},
    'PRERENDER_TICK_SECONDS':    {'label':'调度轮询间隔','desc':'秒；调度循环多久检查一次到期任务','category':'任务'},
    'PRERENDER_TIMEOUT_SECONDS': {'label':'单次渲染超时','desc':'秒；超时的任务记为失败并跳过本轮','category':'任务'},
    'PRERENDER_MAX_CONCURRENCY': {'label':'预渲染并发数','desc':'同时渲染的任务数，建议保持 1 以免抢走屏端算力','category':'任务'},
    'PRERENDER_STARTUP_GRACE_SECONDS':{'label':'启动宽限','desc':'秒；进程启动后延迟多久开始首轮调度','category':'任务'},
    'PRERENDER_CACHE_MAX_ROWS':  {'label':'成品图最大条数','desc':'超出后淘汰最旧的成品图（0=不限）','category':'任务'},
    'PRERENDER_CACHE_MAX_MB':    {'label':'成品图最大体积','desc':'MB，超出后从最旧的开始淘汰（0=不限）','category':'任务'},
    'PRERENDER_MEMORY_CACHE_MB': {'label':'命中内存缓存预算','desc':'MB，缓存已编码好的响应体以免每次命中都重新编码；0=关闭（多实例时各实例独立）','category':'任务'},
    'PRERENDER_ALERT_WEBHOOK':   {'label':'失败告警 Webhook','desc':'任务失败时 POST 一份 JSON 到该地址；留空 = 关闭告警','category':'任务'},
    'PRERENDER_ALERT_MIN_INTERVAL':{'label':'告警最小间隔','desc':'秒；同一任务重复失败在此时长内只发一次，0=每次都发','category':'任务'},
    'REGISTRATION_ENABLED':      {'label':'允许注册','desc':'注册总开关。True=开放注册；False=全站禁止注册：首页与登录页只保留「登录」入口、注册页不可访问、注册接口直接拒绝，账号只能由管理员在面板手动添加','category':'访问'},
    'EVKEY_REGISTRATION_ENABLED':{'label':'允许自助注册','desc':'True=注册后账号立即可用（免审核）；False=新注册账号进入待审核（账号为禁用状态），管理员在「用户 → 账号」里启用后才能登录。填了激活码的注册视为管理员已授权，直接可用。仅在「允许注册」开启时生效','category':'访问'},
    'REGISTER_DEFAULT_GROUP_ID': {'label':'默认注册用户组','desc':'未填激活码时新注册账号进入的用户组 ID；0=内置 Free 组。建议在「用户组」列表里点「设为默认」修改','category':'访问'},
    'METRICS_TOKEN':             {'label':'指标出口令牌','desc':'留空 = /metrics 免鉴权；非空时须带 ?token= 或 Authorization: Bearer','category':'访问'},
    'REDIS_URL':                 {'label':'Redis 连接串','desc':'留空 = 单实例（状态全在进程内存）；非空启用多实例共享限流与登录防撞库','category':'性能'},
    'SHARED_KEY_PREFIX':         {'label':'共享 key 前缀','desc':'多套部署共用同一个 Redis 时靠它互相隔离，同一套部署内必须一致','category':'性能'},
    'SHARED_LEADER_TTL_SECONDS': {'label':'单例锁租约','desc':'秒；多实例下仅 leader 执行调度与清理类任务','category':'性能'},
    'SHARED_POLL_SECONDS':       {'label':'失效轮询周期','desc':'秒；跨实例内存态失效（鉴权/权限/限额）的最大生效延迟','category':'性能'},
    'SHARED_TIMEOUT_MS':         {'label':'共享命令超时','desc':'毫秒；单条 Redis 命令超时即视为不可用并回落本地','category':'性能'},
    'SHARED_FALLBACK_LOCAL':     {'label':'不可用时回落本地','desc':'True=Redis 不可用时本实例继续内存计数；False=直接放行（都不返回 503）','category':'性能'},
    'ADMIN_STATS_REFRESH':       {'label':'统计刷新间隔','desc':'管理面板统计页刷新间隔秒数','category':'性能'},
    'ADMIN_LOGS_REFRESH':        {'label':'日志刷新间隔','desc':'管理面板日志页刷新间隔秒数','category':'性能'},
    'ADMIN_APPS_REFRESH':        {'label':'申请刷新间隔','desc':'管理面板申请列表刷新间隔秒数','category':'性能'},
    'ADMIN_PLUGINS_REFRESH':     {'label':'插件刷新间隔','desc':'管理面板插件页刷新间隔秒数','category':'性能'},
    'ADMIN_STATUS_REFRESH':      {'label':'概览刷新间隔','desc':'管理面板概览页刷新间隔秒数','category':'性能'},
    'LANG':                      {'label':'界面语言','desc':'auto=跟随浏览器 Accept-Language；也可直接指定（zh-CN / en）。面板与用户控制台的全部文案、登录/注册/找回密码/首次改密页，以及接口返回的提示信息都随之切换','category':'显示'},
    'BACKUP_UPLOAD_MAX_MB':      {'label':'备份上传上限','desc':'MB；上传恢复的备份文件大小上限，0=不限（不建议，超大文件会把进程内存吃掉）','category':'数据'},
    'BACKUP_KEEP_COUNT':         {'label':'备份保留份数','desc':'data/backups/ 最多留几份（恢复前的自动快照），超出的从最旧开始删；0=不限。目录只进不出，建议留个上限','category':'数据'},
    'BACKUP_KEEP_DAYS':          {'label':'备份保留天数','desc':'超过这些天的备份自动删除；0=不限。与保留份数是"超出任一即删"','category':'数据'},
    'BACKUP_AUTO_ENABLE':        {'label':'启用自动备份','desc':'0=关闭，1=开启。开启后按下面的时刻做整库快照，多实例时只有 leader 执行','category':'数据'},
    'BACKUP_AUTO_TIMES':         {'label':'自动备份时刻','desc':'HH:MM，空格或逗号分隔可写多个（如 03:30 15:00）；按面板配置的时区解释','category':'数据'},
    'UPDATE_MODE':               {'label':'更新模式','desc':'off=不更新；download=仅下载备用；auto=自动更新，成功后重启（只更新框架，不影响插件与数据）','category':'更新'},
    'UPDATE_REMOTE':             {'label':'git 远端名','desc':'默认 origin。更新从该远端拉取','category':'更新'},
    'UPDATE_BRANCH':             {'label':'更新分支','desc':'留空=当前所在分支','category':'更新'},
    'UPDATE_AUTO_TIMES':         {'label':'自动更新时刻','desc':'HH:MM，空格或逗号分隔可写多个（如 04:00 16:00）；按面板配置的时区解释，仅在更新模式为 auto 时生效','category':'更新'},
    'FIRMWARE_REPO':             {'label':'固件仓库源','desc':'owner/repo（GitHub Pages 上的 manifest.json）、manifest.json 或站点根地址、或本机 dist 目录 / manifest.json 的绝对路径','category':'功能'},
    # ---- 插件包安装上限：与「限流」里的请求体上限分开判定，单独成类，找的时候不用翻限流 ----
    'PLUGIN_UPLOAD_MAX_MB':      {'label':'插件包大小上限','desc':'MB；上传安装的插件 zip 包上限，整个包会读进内存再解压校验。0 = 不限（不建议）','category':'功能'},
    'PLUGIN_UNPACK_MAX_MB':      {'label':'插件解压后上限','desc':'MB；插件包解压后的总体积上限，防 zip bomb。0 = 不限（不建议）','category':'功能'},
    # ---- 设备行为：休眠间隔的抖动 / 失败重试 / 电量与信号自适应，都是设备侧节奏 ----
    'DEVICE_SLEEP_JITTER_PCT':   {'label':'休眠抖动','desc':'%；在算出的间隔上做上下随机偏移，避免大批设备在整点同时醒来。0 = 关闭，间隔仍受最短 / 最长下发间隔钳制','category':'设备'},
    'DEVICE_ERROR_SLEEP_SECONDS':{'label':'失败重试间隔','desc':'秒；请求失败时回给设备的休眠时长，避免额度耗尽 / 没配渲染项的固件热循环重试','category':'设备'},
    'DEVICE_AUTH_ERROR_SLEEP_SECONDS':{'label':'鉴权失败重试间隔','desc':'秒；令牌无效（401 / 403）时的休眠时长，比普通失败更长，避免每秒撞一次鉴权','category':'设备'},
    'DEVICE_RATE_LIMIT_SLEEP_SECONDS':{'label':'限流重试间隔','desc':'秒；额度耗尽（429）时的休眠时长，取短值让额度恢复后能尽快回连','category':'设备'},
    'DEVICE_LOW_BATTERY_MV':     {'label':'低电量阈值','desc':'毫伏；设备上报电压低于该值时把间隔乘以下面的低电量倍数。0 = 不判断（设备没上报电量时同样不参与）','category':'设备'},
    'DEVICE_LOW_BATTERY_SLEEP_FACTOR':{'label':'低电量间隔倍数','desc':'低电量时把刷新间隔乘上这个系数（与弱信号倍数取较大值）','category':'设备'},
    'DEVICE_WEAK_RSSI_DBM':      {'label':'弱信号阈值','desc':'dBm；设备上报信号低于该值（数值更小）时把间隔乘以下面的弱信号倍数。0 = 不判断','category':'设备'},
    'DEVICE_WEAK_RSSI_SLEEP_FACTOR':{'label':'弱信号间隔倍数','desc':'弱信号时把刷新间隔乘上这个系数（与低电量倍数取较大值）','category':'设备'},
    'DEVICE_IDEMPOTENCY_TTL_SECONDS':{'label':'幂等键保留时长','desc':'秒；同一个 Idempotency-Key 在这段时间内重试会拿到同一份响应，超时后按新请求处理','category':'设备'},
    # ---- 下面这些「高级」项不单独成类：未解锁时在各自分类里隐藏（前端按 ADV_HIDDEN_KEYS 过滤），
    #      解锁后就在原分类的原位出现 —— 菜单分类始终与普通视图一致 ----
    'DEVICE_APPROVAL_REQUIRED':  {'label':'设备签入需审批','desc':'True=用户输入配对码认领后需管理员审批, False=当场自动绑定（自动加入）','category':'访问'},
    'DEVICE_PAIR_TTL_SECONDS':   {'label':'配对码有效期','desc':'秒；设备屏上配对码的有效时长，超时即作废','category':'访问'},
    'DEVICE_PAIR_MAX_ATTEMPTS':  {'label':'配对码尝试上限','desc':'单个配对会话的配对码最多被输错几次，超限即作废（防暴力枚举）','category':'访问'},
    'DEVICE_RATE_PER_MINUTE':    {'label':'设备请求上限','desc':'每分钟；按 device:<id> 作用域计数，已鉴权设备的接口请求频次','category':'限制'},
    'DEVICE_ONBOARD_RATE_PER_MINUTE':{'label':'配网请求上限','desc':'每分钟；未鉴权的 register / pair 入口按来源 IP 计数。配网中的设备每 5 秒轮询一次，批量配网需按并发台数留余量','category':'限制'},
    'DEVICE_CLAIM_RATE_PER_MINUTE':{'label':'设备认领上限','desc':'每分钟；按账号计数的配对码认领次数，批量添加设备时可调大','category':'限制'},
    'MCP_ENABLE':                {'label':'启用 MCP 接口','desc':'True=开放 POST /mcp（AI Agent 接口，Bearer evkey 鉴权）；False=返回 404','category':'访问'},
    'MCP_RATE_PER_MINUTE':       {'label':'MCP 调用上限','desc':'每分钟；按账号计数的 MCP 工具调用次数；0 = 不限','category':'限制'},
    'DEVICE_MIN_SLEEP_SECONDS':  {'label':'最短下发间隔','desc':'秒；后端下发给设备的下限，防设备打爆后端（也防配置成 0 秒变成忙轮询）','category':'限制'},
    'DEVICE_MAX_SLEEP_SECONDS':  {'label':'最长下发间隔','desc':'秒；0 = 不限（间隔由设备排期决定，只保下限 60 秒）','category':'限制'},
    'DEVICE_OFFLINE_ALERT_MINUTES':{'label':'离线告警阈值','desc':'分钟；设备超过该时长没有回连即告警（status / image / telemetry 任一路径都算回连）。0 = 关闭；同一段连续离线只告一次','category':'访问'},
    'DEVICE_ALERT_WEBHOOK':      {'label':'设备告警 Webhook','desc':'设备判定离线时 POST 一份 JSON 到该地址；留空 = 关闭告警','category':'访问'},
    'ADVANCED_MODE_KEY':         {'label':'高级模式口令','desc':'在「关于」页输入它解锁隐藏的高级设置；改口令后需用新口令重新解锁','category':'访问'},
}

# 安全敏感配置项：只有内置兜底管理组的「系统主管理员」能写。
# 后台分页权限把「配置接口」共享给了几乎所有分页（配置项本就按功能散落各处），
# 若不单独收口，一个只被授予「缓存」分页的管理员也能改白名单/Redis/高级模式口令。
SENSITIVE_KEYS = frozenset({
    'AUTH_ENABLE', 'AUTH_WHITELIST', 'EVKEY_APPROVAL_REQUIRED',
    'LOGIN_BY_NAME', 'LOGIN_BY_UID', 'LOGIN_BY_EMAIL',
    'LOGIN_GUARD_ENABLE', 'LOGIN_MAX_FAILS', 'LOGIN_WINDOW_SECONDS',
    'LOGIN_LOCK_SECONDS', 'LOGIN_GUARD_MAXSIZE', 'TRUST_PROXY_HEADERS',
    'JWT_REMEMBER_DAYS', 'REGISTRATION_ENABLED', 'EVKEY_REGISTRATION_ENABLED',
    'REGISTER_DEFAULT_GROUP_ID', 'METRICS_TOKEN', 'REDIS_URL',
    'SHARED_KEY_PREFIX', 'ADVANCED_MODE_KEY', 'UPDATE_MODE',
    'UPDATE_REMOTE', 'UPDATE_BRANCH',
})

# 分类内的小节（界面上一张卡 = 一个小节）。键到分类的归属也由这里决定：
# 本表覆盖 CONFIG_LABELS 的每一个键，缺项会在导入时直接报错。
CONFIG_GROUPS = {
    '功能': [
        ('功能与插件', [
            'VIRTUAL_DEVICE_ENABLED', 'FIRMWARE_FLASH_ENABLED', 'FIRMWARE_REPO',
            'PLUGIN_UPLOAD_MAX_MB', 'PLUGIN_UNPACK_MAX_MB',
        ]),
    ],
    '显示': [
        ('默认', [
            'DEFAULT_ROTATE', 'DEFAULT_INVERT', 'DEFAULT_TIMEZONE_OFFSET', 'LANG',
        ]),
        ('质量', [
            'DEFAULT_JPEG_QUALITY', 'DEFAULT_WEBP_QUALITY', 'DEFAULT_PNG_COMPRESS_LEVEL',
        ]),
        ('格式', [
            'DEFAULT_IMAGE_FORMAT', 'DEFAULT_TIFF_COMPRESSION', 'IMAGE_FORMAT_BLACKLIST',
        ]),
    ],
    '访问': [
        ('访问控制', [
            'AUTH_ENABLE', 'AUTH_WHITELIST', 'TRUST_PROXY_HEADERS', 'METRICS_TOKEN',
            'MCP_ENABLE',
        ]),
        ('登录凭据', [
            'LOGIN_BY_NAME', 'LOGIN_BY_UID', 'LOGIN_BY_EMAIL',
        ]),
        ('登录与防撞库', [
            'LOGIN_GUARD_ENABLE', 'LOGIN_MAX_FAILS', 'LOGIN_WINDOW_SECONDS',
            'LOGIN_LOCK_SECONDS', 'LOGIN_GUARD_MAXSIZE', 'JWT_REMEMBER_DAYS',
        ]),
        ('注册', [
            'REGISTRATION_ENABLED', 'EVKEY_REGISTRATION_ENABLED',
            'REGISTER_DEFAULT_GROUP_ID',
        ]),
        ('设备准入与告警', [
            'EVKEY_APPROVAL_REQUIRED', 'DEVICE_APPROVAL_REQUIRED',
            'DEVICE_PAIR_TTL_SECONDS', 'DEVICE_PAIR_MAX_ATTEMPTS',
            'DEVICE_OFFLINE_ALERT_MINUTES', 'DEVICE_ALERT_WEBHOOK',
        ]),
        ('口令', [
            'ADVANCED_MODE_KEY',
        ]),
    ],
    '限制': [
        ('请求频率', [
            'RATE_LIMIT_ENABLE', 'RATE_LIMIT_PER_MINUTE', 'RATE_LIMIT_PER_HOUR',
            'RATE_LIMIT_WHITELIST', 'RATE_LIMITER_STORE_MAXSIZE', 'MAX_REQUEST_BODY_MB',
        ]),
        ('设备与 MCP', [
            'DEVICE_RATE_PER_MINUTE', 'DEVICE_ONBOARD_RATE_PER_MINUTE',
            'DEVICE_CLAIM_RATE_PER_MINUTE', 'MCP_RATE_PER_MINUTE',
            'DEVICE_MIN_SLEEP_SECONDS', 'DEVICE_MAX_SLEEP_SECONDS',
        ]),
        ('渲染并发', [
            'MAX_CONCURRENT_RENDERS', 'RENDER_SEMAPHORE_MAXSIZE', 'RENDER_SLOW_MS',
            'DB_READ_POOL_SIZE',
        ]),
    ],
    '性能': [
        ('缓存', [
            'EDGE_CACHE_TTL', 'CACHE_MAXSIZE', 'AUTH_CACHE_TTL', 'AUTH_CACHE_MAXSIZE',
        ]),
        ('共享存储', [
            'REDIS_URL', 'SHARED_KEY_PREFIX', 'SHARED_TIMEOUT_MS',
        ]),
        ('多实例', [
            'SHARED_LEADER_TTL_SECONDS', 'SHARED_POLL_SECONDS', 'SHARED_FALLBACK_LOCAL',
        ]),
        ('面板轮询', [
            'ADMIN_STATS_REFRESH', 'ADMIN_LOGS_REFRESH', 'ADMIN_APPS_REFRESH',
            'ADMIN_PLUGINS_REFRESH', 'ADMIN_STATUS_REFRESH',
        ]),
    ],
    '设备': [
        ('图片缓存与幂等', [
            'DEVICE_IMAGE_CACHE_MAX_MB', 'DEVICE_RENDER_CACHE_TTL',
            'DEVICE_RENDER_CACHE_MB', 'DEVICE_IDEMPOTENCY_TTL_SECONDS',
        ]),
        ('休眠节奏', [
            'DEVICE_SLEEP_JITTER_PCT', 'DEVICE_ERROR_SLEEP_SECONDS',
            'DEVICE_AUTH_ERROR_SLEEP_SECONDS', 'DEVICE_RATE_LIMIT_SLEEP_SECONDS',
        ]),
        ('电量与信号', [
            'DEVICE_LOW_BATTERY_MV', 'DEVICE_LOW_BATTERY_SLEEP_FACTOR',
            'DEVICE_WEAK_RSSI_DBM', 'DEVICE_WEAK_RSSI_SLEEP_FACTOR',
        ]),
    ],
    '任务': [
        ('调度', [
            'PRERENDER_ENABLE', 'PRERENDER_TICK_SECONDS', 'PRERENDER_STARTUP_GRACE_SECONDS',
        ]),
        ('渲染', [
            'PRERENDER_TIMEOUT_SECONDS', 'PRERENDER_MAX_CONCURRENCY',
        ]),
        ('成品图', [
            'PRERENDER_CACHE_MAX_ROWS', 'PRERENDER_CACHE_MAX_MB',
            'PRERENDER_MEMORY_CACHE_MB',
        ]),
        ('告警', [
            'PRERENDER_ALERT_WEBHOOK', 'PRERENDER_ALERT_MIN_INTERVAL',
        ]),
    ],
    '数据': [
        ('日志与清理', [
            'STATS_FLUSH_INTERVAL', 'LOG_QUEUE_MAXSIZE', 'REQUEST_LOG_RETENTION_DAYS',
            'REQUEST_LOG_MAX_ROWS', 'LOG_CLEANUP_CYCLES', 'LOG_EXPORT_MAX_ROWS',
        ]),
        ('审计与保留', [
            'AUDIT_LOG_MAX_ROWS', 'AUDIT_LOG_RETENTION_DAYS',
            'DEVICE_TELEMETRY_RETENTION_DAYS', 'ACCOUNT_STATS_RETENTION_DAYS',
            'NOTIFICATION_RETENTION_DAYS',
        ]),
        ('进程日志', [
            'LOG_FILE', 'LOG_MAX_BYTES', 'LOG_BACKUP_COUNT',
        ]),
        ('备份', [
            'BACKUP_UPLOAD_MAX_MB', 'BACKUP_KEEP_COUNT', 'BACKUP_KEEP_DAYS',
            'BACKUP_AUTO_ENABLE', 'BACKUP_AUTO_TIMES',
        ]),
    ],
    '更新': [
        ('更新', [
            'UPDATE_MODE', 'UPDATE_REMOTE', 'UPDATE_BRANCH', 'UPDATE_AUTO_TIMES',
        ]),
    ],
}

# 分类名 → 稳定 slug
CATEGORY_SLUGS = {
    '功能': 'feature',
    '显示': 'display',
    '访问': 'access',
    '限制': 'limit',
    '性能': 'perf',
    '设备': 'device',
    '任务': 'task',
    '数据': 'data',
    '更新': 'update',
}

__all__ = ['CONFIG_LABELS', 'CONFIG_GROUPS', 'CATEGORY_SLUGS']
