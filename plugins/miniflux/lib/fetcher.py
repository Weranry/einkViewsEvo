"""Miniflux REST API 取数：未读文章、最新未读正文与订阅统计。

Miniflux 是自托管 RSS 阅读器，API 挂在 `<base_url>/v1/` 下，认证走
`X-Auth-Token` 头（密钥不拼进 URL，避免出现在访问日志里）。插件不内置
任何地址或密钥：`base_url` 与 `api_key` 由 URL 查询参数传入，也可在管理
面板「插件配置」里通过 `DEFAULT_ARGS` 预置默认值。

三个视图都只关心未读：列表按发布时间倒序取最新 limit 条，统计按 feed
汇总未读数。取数结果做 60 秒进程内缓存——预渲染会反复渲染同一批 URL，
不缓存的话同一份未读列表会被反复打到后端。

上游失败一律抛 ParamError（与 steam / zhihu 等插件一致），让请求明确报错，
而不是静默输出一张空图；异常文案带上 HTTP 状态码或异常类型，便于排查。
"""
import asyncio
import datetime
import re
import threading
import time
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from modules.errors.errors import ParamError

_TIMEOUT_SECONDS = 15.0
_USER_AGENT = 'eInkViews-miniflux-plugin'
_CACHE_TTL_SECONDS = 60
_CACHE_MAX_ENTRIES = 64

_WHITESPACE_RE = re.compile(r'\s+')

_cache = {}
_cache_lock = threading.Lock()


def _cache_key(operation, base_url, api_key, **params):
    # 密钥进缓存键是刻意的：同一个后端上不同账号的未读列表不同，不能互相命中。
    # 键只活在进程内存里，不写日志。
    normalized = tuple(sorted((k, str(v)) for k, v in params.items() if v is not None))
    return (operation, base_url, api_key, normalized)


def _cache_get(key):
    with _cache_lock:
        entry = _cache.get(key)
        if entry is None:
            return None
        value, expires_at = entry
        if expires_at <= time.monotonic():
            _cache.pop(key, None)
            return None
        return value


def _cache_put(key, value):
    with _cache_lock:
        _cache[key] = (value, time.monotonic() + _CACHE_TTL_SECONDS)
        while len(_cache) > _CACHE_MAX_ENTRIES:
            _cache.pop(next(iter(_cache)))


def normalize_base_url(base_url):
    """把用户传的后端地址收敛成 `<scheme>://<host>[/path]`（不含尾部 / 与 /v1）。

    - 只写主机名时补 https://（Miniflux 默认走 HTTPS）
    - 允许误把 `/v1` 或尾部斜杠一起粘进来，否则会拼成 /v1/v1/entries 这种 404 路径
    """
    text = str(base_url or '').strip()
    if not text:
        raise ParamError('Miniflux 缺少 base_url（后端地址），请通过 URL 参数或插件配置提供')
    if '://' not in text:
        text = 'https://' + text
    text = text.rstrip('/')
    if text.lower().endswith('/v1'):
        text = text[:-3].rstrip('/')
    parsed = urlparse(text)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise ParamError('base_url 必须是 http(s)://host 形式的 Miniflux 后端地址')
    return text


def _api_key(api_key):
    key = str(api_key or '').strip()
    if not key:
        raise ParamError('Miniflux 缺少 api_key（API 密钥），请通过 URL 参数或插件配置提供')
    return key


def _prepare(base_url, api_key):
    return normalize_base_url(base_url), _api_key(api_key)


def _headers(api_key):
    return {
        'X-Auth-Token': api_key,
        'Accept': 'application/json',
        'User-Agent': _USER_AGENT,
    }


def _check_response(resp, what):
    if resp.status_code in (401, 403):
        raise ParamError(f'Miniflux 认证失败（HTTP {resp.status_code}），请检查 api_key')
    if resp.status_code == 404:
        raise ParamError(f'Miniflux {what}接口返回 404，请检查 base_url 是否正确（不要带 /v1）')
    if resp.status_code != 200:
        raise ParamError(f'Miniflux {what}请求失败: HTTP {resp.status_code}')
    try:
        return resp.json()
    except ValueError as exc:
        raise ParamError(f'Miniflux {what}响应不是合法 JSON: {exc}')


async def _get_json_async(client, url, what, params=None):
    try:
        resp = await client.get(url, params=params)
    except httpx.HTTPError as exc:
        # httpx 超时异常的 str() 可能是空串，带上类型名才看得出是超时还是连不上
        raise ParamError(f'Miniflux {what}请求失败: {type(exc).__name__}: {str(exc)}')
    return _check_response(resp, what)


def _get_json_sync(client, url, what, params=None):
    try:
        resp = client.get(url, params=params)
    except httpx.HTTPError as exc:
        raise ParamError(f'Miniflux {what}请求失败: {type(exc).__name__}: {str(exc)}')
    return _check_response(resp, what)


def _entries_params(limit, category_id):
    count = _as_int(limit) or 10
    params = {
        'status': 'unread',
        'order': 'published_at',
        'direction': 'desc',
        'limit': max(1, min(count, 100)),
    }
    if category_id not in (None, ''):
        category = _as_int(category_id)
        if category <= 0:
            raise ParamError('category_id 必须是正整数')
        params['category_id'] = category
    return params


def _as_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _clean_text(value):
    return _WHITESPACE_RE.sub(' ', str(value or '')).strip()


def html_to_text(html, limit=2000):
    """Miniflux 的 content 是已清洗过的 HTML，这里只抽纯文本给正文摘要用。"""
    if not html:
        return ''
    soup = BeautifulSoup(str(html), 'html.parser')
    for tag in soup(['script', 'style']):
        tag.decompose()
    return _clean_text(soup.get_text(' '))[:limit]


def _normalize_entry(entry, include_content=False):
    feed = entry.get('feed') or {}
    item = {
        'id': entry.get('id'),
        'title': _clean_text(entry.get('title')) or '（无标题）',
        'url': str(entry.get('url') or '').strip(),
        'feed_title': _clean_text(feed.get('title')) or '未知订阅',
        'author': _clean_text(entry.get('author')),
        'reading_time': _as_int(entry.get('reading_time')),
        'published_at': entry.get('published_at') or entry.get('created_at') or '',
        'starred': bool(entry.get('starred')),
    }
    if include_content:
        item['content_text'] = html_to_text(entry.get('content'))
    return item


def _parse_entries_payload(payload, include_content=False):
    data = payload if isinstance(payload, dict) else {}
    raw_entries = data.get('entries') or []
    entries = [
        _normalize_entry(entry, include_content)
        for entry in raw_entries
        if isinstance(entry, dict)
    ]
    total = data.get('total')
    if not isinstance(total, int):
        total = len(entries)
    return {'total': total, 'entries': entries}


async def fetch_unread_entries(base_url, api_key, limit=10, category_id=None):
    """未读文章列表（按发布时间倒序），`total` 是符合筛选条件的未读总数。"""
    base, key = _prepare(base_url, api_key)
    cache_key = _cache_key('entries', base, key, limit=limit, category_id=category_id)
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    params = _entries_params(limit, category_id)
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(_TIMEOUT_SECONDS),
        headers=_headers(key),
        follow_redirects=True,
    ) as client:
        payload = await _get_json_async(client, f'{base}/v1/entries', '未读文章', params)

    data = _parse_entries_payload(payload)
    _cache_put(cache_key, data)
    return data


def fetch_unread_entries_sync(base_url, api_key, limit=10, category_id=None):
    """同步版本，供 JSON 模块在事件循环里直接调用。"""
    base, key = _prepare(base_url, api_key)
    cache_key = _cache_key('entries', base, key, limit=limit, category_id=category_id)
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    params = _entries_params(limit, category_id)
    with httpx.Client(
        timeout=httpx.Timeout(_TIMEOUT_SECONDS),
        headers=_headers(key),
        follow_redirects=True,
    ) as client:
        payload = _get_json_sync(client, f'{base}/v1/entries', '未读文章', params)

    data = _parse_entries_payload(payload)
    _cache_put(cache_key, data)
    return data


async def fetch_latest_unread_entry(base_url, api_key, category_id=None):
    """最新一条未读文章（含正文纯文本）；没有未读时 `entry` 为 None。"""
    base, key = _prepare(base_url, api_key)
    cache_key = _cache_key('latest', base, key, category_id=category_id)
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    params = _entries_params(1, category_id)
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(_TIMEOUT_SECONDS),
        headers=_headers(key),
        follow_redirects=True,
    ) as client:
        payload = await _get_json_async(client, f'{base}/v1/entries', '最新未读', params)

    data = _parse_entries_payload(payload, include_content=True)
    result = {'total': data['total'], 'entry': data['entries'][0] if data['entries'] else None}
    _cache_put(cache_key, result)
    return result


def _parse_feed_stats(feeds_payload, counters_payload, category_id=None):
    if isinstance(feeds_payload, dict):
        feeds = feeds_payload.get('feeds') or []
    elif isinstance(feeds_payload, list):
        feeds = feeds_payload
    else:
        feeds = []

    counters = counters_payload if isinstance(counters_payload, dict) else {}
    unreads = counters.get('unreads') or {}
    reads = counters.get('reads') or {}

    rows = []
    for feed in feeds:
        if not isinstance(feed, dict):
            continue
        feed_id = str(feed.get('id'))
        category = feed.get('category') or {}
        rows.append({
            'id': feed.get('id'),
            'title': _clean_text(feed.get('title')) or '未命名订阅',
            'unread': _as_int(unreads.get(feed_id)),
            'read': _as_int(reads.get(feed_id)),
            'category': _clean_text(category.get('title')),
            'category_id': category.get('id'),
        })
    rows.sort(key=lambda item: (-item['unread'], item['title']))

    if category_id not in (None, ''):
        wanted = _as_int(category_id)
        rows = [row for row in rows if _as_int(row.get('category_id')) == wanted]
        # 过滤后总数按 feed 行汇总，counters 的全局总数不再适用
        total_unread = sum(row['unread'] for row in rows)
        total_read = sum(row['read'] for row in rows)
    else:
        total_unread = sum(_as_int(value) for value in unreads.values())
        total_read = sum(_as_int(value) for value in reads.values())

    return {
        'total_unread': total_unread,
        'total_read': total_read,
        'total_feeds': len(rows),
        'unread_feeds': sum(1 for item in rows if item['unread'] > 0),
        'feeds': rows,
    }


async def fetch_feed_stats(base_url, api_key, category_id=None):
    """订阅统计：每个 feed 的未读数，按未读数倒序；总数以 counters 为准。

    `category_id` 与列表 / 最新视图同口径：只看该分类下的 feed。
    """
    base, key = _prepare(base_url, api_key)
    cache_key = _cache_key('stats', base, key, category_id=category_id)
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(_TIMEOUT_SECONDS),
        headers=_headers(key),
        follow_redirects=True,
    ) as client:
        feeds_payload, counters_payload = await asyncio.gather(
            _get_json_async(client, f'{base}/v1/feeds', '订阅源列表'),
            _get_json_async(client, f'{base}/v1/feeds/counters', '订阅计数'),
        )

    data = _parse_feed_stats(feeds_payload, counters_payload, category_id)
    _cache_put(cache_key, data)
    return data


def parse_published_at(value):
    """发布时间字符串 → 带时区的 datetime；解析失败返回 None。

    Miniflux 返回 RFC3339（如 `2026-12-01T08:30:00Z`）。`fromisoformat` 在
    3.11 之前不认尾部 Z，这里统一换成 +00:00。
    """
    text = str(value or '').strip()
    if not text:
        return None
    normalized = text.replace(' ', 'T')
    if normalized.endswith(('Z', 'z')):
        normalized = normalized[:-1] + '+00:00'
    try:
        dt = datetime.datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt
