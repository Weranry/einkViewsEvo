"""`/miniflux/json/entries`：未读文章的结构化输出，便于调试与二次开发。"""
from ..lib.fetcher import fetch_unread_entries_sync


def to_json(base_url=None, api_key=None, limit=10, category_id=None, **kwargs):
    data = fetch_unread_entries_sync(
        base_url, api_key, limit=limit, category_id=category_id)
    return {
        'total': data['total'],
        'entries': data['entries'],
    }
