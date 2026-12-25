"""按需渲染的成品缓存（本进程内存 + 短 TTL）：同一份参数在多台设备之间只渲染一次。

**为什么需要**：设备取图除了命中定时预渲染产物，剩下的全是实时渲染（实测 12–40ms，
CPU/GIL 密集）。而没有配预渲染任务的部署里，同一视图被 N 台设备反复取，每次产出的
字节完全一样——1 万台设备挂在同一个视图上就是 1 万次重复渲染。

**和 `store` / `memcache` 的分工**：
- `store`：定时预渲染，产物落库、跨实例共用、按任务周期失效；
- `memcache`：`store` 命中之后的「已编码响应体」内存缓存，键是预渲染产物键；
- 本模块：**没有**预渲染产物时，实时渲染出来的成品图按需缓存，只活在当前进程。

缓存的是**最终响应体字节**，所以键必须带上输出格式 / 反色 / 旋转这些后处理参数
（`build_identity` 生成的是「与后处理无关」的产物键，不能直接拿来当字节键）。

**必须有 TTL**：视图可以依赖当前时间（时钟、日历、天气），缓存过久会让设备一直显示
旧图。默认 60 秒——设备的下发间隔以分钟计，这个量级既能把同一视图的重复渲染合并掉，
又不会让内容明显滞后。

命中路径只剩一次内存查表，调用方要把 `request.state.prerender_hit` 置上：请求日志
会记成 cache_hit，慢请求分位不被命中拉低（与 `prerender.store._mark_hit` 同口径）。
"""
import threading
import time
from collections import OrderedDict

# 键 → (过期时刻, content, mime)
_entries = OrderedDict()
_bytes = 0
_hits = 0
_misses = 0
_lock = threading.Lock()

_DEFAULT_TTL = 60
_DEFAULT_MB = 16


def _ttl():
    """TTL 每次现取：面板 / 配置改动要立刻生效（导入期不抓配置值）"""
    import config
    try:
        return max(0.0, float(getattr(config, 'DEVICE_RENDER_CACHE_TTL', _DEFAULT_TTL) or 0))
    except (TypeError, ValueError):
        return 0.0


def _budget_bytes():
    import config
    try:
        mb = float(getattr(config, 'DEVICE_RENDER_CACHE_MB', _DEFAULT_MB) or 0)
    except (TypeError, ValueError):
        mb = 0.0
    return int(max(0.0, mb) * 1024 * 1024)


def key_for(plugin_name, route_path, kind, params):
    """最终参数 → 字节级缓存键（含格式与后处理：换格式 / 反色的图不是同一张）"""
    from modules.prerender.keying import build_identity

    params = params or {}
    fmt = str(params.get('fmt') or params.get('format') or '').lower()
    return (build_identity(plugin_name, route_path, params, kind), fmt,
            str(params.get('rotate') or 0), str(params.get('invert') or ''),
            str(params.get('cmode') or ''))


def _purge_expired_locked(now):
    """头部 → 尾部按写入顺序，但淘汰按 LRU；过期项只能全表扫一次（条目数在预算内，很小）"""
    global _bytes
    for key in [k for k, v in _entries.items() if v[0] <= now]:
        entry = _entries.pop(key, None)
        if entry is not None:
            _bytes -= len(entry[1] or b'')


def get(key):
    """命中返回 (content, mime)；未命中 / 已过期返回 None"""
    global _hits, _misses, _bytes
    ttl = _ttl()
    budget = _budget_bytes()
    if ttl <= 0 or budget <= 0:
        return None
    now = time.time()
    with _lock:
        entry = _entries.get(key)
        if entry is None:
            _misses += 1
            return None
        if entry[0] <= now:
            _entries.pop(key, None)
            _bytes -= len(entry[1] or b'')
            _misses += 1
            return None
        _entries.move_to_end(key)
        _hits += 1
        return entry[1], entry[2]


def put(key, content, mime):
    """写入一份已编码的响应体；超预算按最久未用淘汰，单条超预算不缓存"""
    global _bytes
    ttl = _ttl()
    budget = _budget_bytes()
    content = content or b''
    if ttl <= 0 or budget <= 0 or not content:
        return
    size = len(content)
    if size > budget:
        return
    expire_at = time.time() + ttl
    with _lock:
        _purge_expired_locked(time.time())
        old = _entries.pop(key, None)
        if old is not None:
            _bytes -= len(old[1] or b'')
        _entries[key] = (expire_at, content, mime or 'application/octet-stream')
        _bytes += size
        while _bytes > budget and _entries:
            _evicted = _entries.popitem(last=False)[1]
            _bytes -= len(_evicted[1] or b'')


def clear():
    """整体清空（后台改配置 / 恢复备份这类一次动全局的场景用）"""
    global _bytes
    with _lock:
        _entries.clear()
        _bytes = 0


def stats():
    """条目数 / 占用 / 命中情况（面板缓存页与排查用）"""
    now = time.time()
    with _lock:
        live = [v for v in _entries.values() if v[0] > now]
        return {
            'enabled': _ttl() > 0 and _budget_bytes() > 0,
            'ttl': _ttl(),
            'entries': len(live),
            'bytes': sum(len(v[1] or b'') for v in live),
            'max_bytes': _budget_bytes(),
            'hits': _hits,
            'misses': _misses,
        }
