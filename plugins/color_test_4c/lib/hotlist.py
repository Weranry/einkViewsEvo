"""热榜取数：百度热搜（默认）与掘金热榜，都是免密钥的公共接口。

- 百度热搜：`top.baidu.com/board?tab=realtime` 把榜单以 `<!--s-data:...-->` 的 JSON
  嵌在 HTML 里，取第一张 rankList 卡片的 content（word / hotScore / desc）。
- 掘金热榜：`api.juejin.cn` 的公开榜单接口，取标题与 hot_rank 热度。

标题里普遍带 emoji（尤其掘金），而项目界面禁止 emoji，`_clean` 统一剔除并收敛空白。
"""
import datetime
import json
import re

import httpx

from modules.errors.errors import ParamError
from modules.utils.timezone import convert_utc_to_local, now_in_timezone

BAIDU_URL = 'https://top.baidu.com/board?tab=realtime'
JUEJIN_URL = ('https://api.juejin.cn/content_api/v1/content/article_rank'
              '?category_id=1&type=hot&spider=0')
TIMEOUT = 10.0
USER_AGENT = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/120.0 Safari/537.36 eInkViews-color_test_4c')

SOURCES = {'baidu': '百度热搜', 'juejin': '掘金热榜'}

# emoji / 装饰符号 / 变体选择符：CJK 标点在 U+3000 段，不在下列范围里
_EMOJI_RE = re.compile(
    '[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D\u20E3]'
)
_SDATA_RE = re.compile(r'<!--s-data:(.*?)-->', re.S)


def _clean(text):
    text = _EMOJI_RE.sub('', str(text or ''))
    return re.sub(r'\s+', ' ', text).strip()


def _fmt_clock(moment):
    return moment.strftime('%H:%M')


async def _get_bytes(client, url, referer=None):
    headers = {'User-Agent': USER_AGENT}
    if referer:
        headers['Referer'] = referer
    try:
        response = await client.get(url, headers=headers, follow_redirects=True)
    except httpx.HTTPError as exc:
        raise ParamError(f'热榜获取失败: {type(exc).__name__}: {exc}')
    if response.status_code != 200:
        raise ParamError(f'热榜获取失败: HTTP {response.status_code}')
    return response


async def _fetch_baidu(client, limit, tz):
    response = await _get_bytes(client, BAIDU_URL)
    match = _SDATA_RE.search(response.text)
    if not match:
        raise ParamError('百度热搜响应里没有榜单数据')
    try:
        payload = json.loads(match.group(1))
    except ValueError as exc:
        raise ParamError(f'百度热搜数据解析失败: {exc}')

    cards = (payload.get('data') or {}).get('cards') or []
    if not cards:
        raise ParamError('百度热搜榜单为空')
    card = cards[0]
    entries = card.get('content') or []

    items = []
    for entry in entries[:limit]:
        title = _clean(entry.get('word') or entry.get('query'))
        if not title:
            continue
        items.append({
            'title': title,
            'heat': int(float(entry.get('hotScore') or 0)),
            'desc': _clean(entry.get('desc')),
        })

    stamp = int(card.get('updateTime') or 0)
    if stamp:
        utc_moment = datetime.datetime.fromtimestamp(
            stamp, datetime.timezone.utc).replace(tzinfo=None)
        updated = _fmt_clock(convert_utc_to_local(utc_moment, tz))
    else:
        updated = _fmt_clock(now_in_timezone(tz))
    return items, updated


async def _fetch_juejin(client, limit, tz):
    response = await _get_bytes(client, JUEJIN_URL, referer='https://juejin.cn/')
    try:
        payload = response.json()
    except ValueError as exc:
        raise ParamError(f'掘金热榜数据解析失败: {exc}')
    entries = payload.get('data') or []

    items = []
    for entry in entries[:limit]:
        content = entry.get('content') or {}
        counter = entry.get('content_counter') or {}
        title = _clean(content.get('title'))
        if not title:
            continue
        items.append({
            'title': title,
            'heat': int(float(counter.get('hot_rank') or counter.get('view') or 0)),
            'desc': _clean(content.get('brief')),
        })
    if not items:
        raise ParamError('掘金热榜榜单为空')
    return items, _fmt_clock(now_in_timezone(tz))


async def fetch_hotlist(source='baidu', limit=9, tz=None, **_ignored):
    """返回 {source, name, updated, items}；source 只认 baidu / juejin。"""
    key = str(source or 'baidu').strip().lower()
    if key not in SOURCES:
        raise ParamError('热榜来源不支持: ' + key)

    count = max(1, min(int(limit or 9), 20))
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        if key == 'juejin':
            items, updated = await _fetch_juejin(client, count, tz)
        else:
            items, updated = await _fetch_baidu(client, count, tz)

    if not items:
        raise ParamError('热榜榜单为空')
    return {'source': key, 'name': SOURCES[key], 'updated': updated, 'items': items}
