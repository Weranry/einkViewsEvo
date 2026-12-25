"""固件仓库源解析、清单拉取与文件代理。

管理员在配置里填写的 FIRMWARE_REPO 可以是：
  - GitHub 仓库简写 owner/repo：读取该仓库 GitHub Pages 上的 manifest.json
  - 完整的 manifest.json 地址，或仓库站点根地址（自动补 manifest.json）
  - 本机 dist 目录，或 manifest.json 文件的绝对路径

只做三件事：拉清单（带 TTL 缓存）、给清单里的构建补下载地址与可用性、
按清单白名单代理下载 bin。接口路由在 routes.py。
"""
import asyncio
import copy
import os
import re
import time
import urllib.parse

import httpx

_MANIFEST_TTL_SECONDS = 60.0
_REMOTE_TIMEOUT = 10.0
_FILE_TIMEOUT = 60.0
_MAX_CACHE_ENTRIES = 16
_USER_AGENT = 'eInkViewsEvo/firmware-flasher'

# GitHub 仓库简写 owner/repo（不允许再带路径段）
_GITHUB_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*$')
_WIN_ABS_RE = re.compile(r'^[A-Za-z]:[\\/]')

# source 字符串 -> {'ts', 'resolved', 'manifest', 'etag', 'fetched_at'}
_CACHE = {}


class FirmwareError(Exception):
    """可预期的固件源错误：key 是取词键，status 是回给前端的 HTTP 状态码。"""

    def __init__(self, key, http_status=502, **fmt):
        super().__init__(key)
        self.key = key
        self.status = http_status
        # fmt 里可能带 `status=`（给别人看的 HTTP 状态数字），不能和构造参数重名
        self.fmt = fmt


def _clean_rel(value):
    """把 manifest 里的相对文件路径收敛成干净的 posix 相对路径；非法返回空串。"""
    rel = str(value or '').replace('\\', '/').strip()
    while rel.startswith('./'):
        rel = rel[2:]
    rel = rel.strip('/')
    if not rel:
        return ''
    parts = [p for p in rel.split('/') if p and p != '.']
    if not parts or any(p == '..' for p in parts):
        return ''
    return '/'.join(parts)


def resolve_source(source):
    """把 FIRMWARE_REPO 解析成统一的源描述。识别不了抛 FirmwareError(400)。"""
    source = (source or '').strip()
    if not source:
        raise FirmwareError('flash.err_source_empty', 400)

    if source.startswith(('http://', 'https://')):
        if source.lower().split('?', 1)[0].endswith('.json'):
            manifest_url = source
            base_url = source.rsplit('/', 1)[0] + '/'
        else:
            base_url = source.rstrip('/') + '/'
            manifest_url = base_url + 'manifest.json'
        return {'kind': 'remote', 'source': source,
                'manifest_url': manifest_url, 'base_url': base_url}

    # 本机路径：POSIX 绝对路径、Windows 盘符路径、UNC 路径，或当前系统认为的绝对路径
    if source.startswith(('/', '\\\\')) or _WIN_ABS_RE.match(source) or os.path.isabs(source):
        path = os.path.abspath(source)
        if path.lower().endswith('.json'):
            return {'kind': 'local', 'source': source,
                    'manifest_path': path, 'base_dir': os.path.dirname(path)}
        return {'kind': 'local', 'source': source,
                'manifest_path': os.path.join(path, 'manifest.json'), 'base_dir': path}

    shorthand = source[len('github:'):].strip() if source.startswith('github:') else source
    if _GITHUB_RE.match(shorthand):
        owner, repo = shorthand.split('/', 1)
        if repo.lower().endswith('.git'):
            repo = repo[:-4]
        base_url = f'https://{owner}.github.io/{repo}/'
        return {'kind': 'remote', 'source': source,
                'manifest_url': base_url + 'manifest.json', 'base_url': base_url}

    raise FirmwareError('flash.err_source_invalid', 400, source=source)


def _validate_manifest(data):
    if not isinstance(data, dict) or not isinstance(data.get('firmwares'), list):
        raise FirmwareError('flash.err_manifest_format', 502)
    for firmware in data['firmwares']:
        if not isinstance(firmware, dict):
            raise FirmwareError('flash.err_manifest_format', 502)
        variants = firmware.get('variants')
        if variants is not None and not isinstance(variants, list):
            raise FirmwareError('flash.err_manifest_format', 502)


def _read_local_manifest(path):
    if not os.path.isfile(path):
        raise FirmwareError('flash.err_manifest_missing', 404, path=path)
    try:
        import json
        with open(path, 'r', encoding='utf-8') as fh:
            return json.load(fh, parse_constant=lambda _: None)
    except OSError as exc:
        raise FirmwareError('flash.err_manifest_read', 502, detail=str(exc))
    except ValueError as exc:
        raise FirmwareError('flash.err_manifest_json', 502, detail=str(exc))


async def _fetch_remote_manifest(url, etag=None):
    headers = {'User-Agent': _USER_AGENT, 'Accept': 'application/json'}
    if etag:
        headers['If-None-Match'] = etag
    try:
        async with httpx.AsyncClient(timeout=_REMOTE_TIMEOUT, follow_redirects=True) as client:
            resp = await client.get(url, headers=headers)
    except Exception as exc:  # noqa: BLE001 — 网络错误统一转成可读的取词消息
        raise FirmwareError('flash.err_manifest_net', 502, detail=str(exc))
    if resp.status_code == 304:
        return None, etag
    if resp.status_code != 200:
        raise FirmwareError('flash.err_manifest_http', 502, status=resp.status_code)
    try:
        data = resp.json()
    except ValueError as exc:
        raise FirmwareError('flash.err_manifest_json', 502, detail=str(exc))
    return data, resp.headers.get('etag')


async def _get_entry(force=False):
    """取当前配置源对应的清单缓存项；过期或 force 时重新拉取。"""
    import config
    source = str(getattr(config, 'FIRMWARE_REPO', '') or '').strip()
    resolved = resolve_source(source)
    now = time.time()
    entry = _CACHE.get(source)
    if not force and entry and entry['resolved'] == resolved and now - entry['ts'] < _MANIFEST_TTL_SECONDS:
        return entry

    if resolved['kind'] == 'local':
        data = await asyncio.to_thread(_read_local_manifest, resolved['manifest_path'])
        etag = None
    else:
        prev_etag = entry.get('etag') if entry and entry['resolved'] == resolved else None
        data, etag = await _fetch_remote_manifest(resolved['manifest_url'], prev_etag)
        if data is None:
            if not entry or entry['resolved'] != resolved:
                raise FirmwareError('flash.err_manifest_net', 502, detail='HTTP 304 without cache')
            entry['ts'] = now
            return entry
    _validate_manifest(data)
    entry = {'ts': now, 'fetched_at': now, 'resolved': resolved,
             'manifest': data, 'etag': etag}
    _CACHE[source] = entry
    if len(_CACHE) > _MAX_CACHE_ENTRIES:
        oldest = min(_CACHE, key=lambda k: _CACHE[k]['ts'])
        if oldest != source:
            _CACHE.pop(oldest, None)
    return entry


def _decorate(raw, resolved):
    """复制一份清单，并给每个变体补上站内下载地址与可用性。"""
    out = copy.deepcopy(raw)
    base = os.path.abspath(resolved['base_dir']) if resolved['kind'] == 'local' else ''
    for firmware in out.get('firmwares', []):
        for variant in firmware.get('variants') or []:
            if not isinstance(variant, dict):
                continue
            rel = _clean_rel(variant.get('file'))
            variant['url'] = '/api/firmware/file/' + urllib.parse.quote(rel, safe='/') if rel else ''
            if not rel:
                variant['available'] = False
            elif resolved['kind'] == 'local':
                full = os.path.abspath(os.path.join(base, *rel.split('/')))
                try:
                    inside = os.path.commonpath([base, full]) == base
                except ValueError:
                    inside = False
                variant['available'] = bool(inside and os.path.isfile(full))
            else:
                variant['available'] = True
    return out


async def load_manifest_with_info(force=False):
    """返回 (补齐下载地址的清单, 源信息)。"""
    entry = await _get_entry(force=force)
    resolved = entry['resolved']
    info = {
        'source': resolved['source'],
        'kind': resolved['kind'],
        'manifest_url': resolved.get('manifest_url') or resolved.get('manifest_path'),
        'fetched_at': entry.get('fetched_at') or entry['ts'],
    }
    return _decorate(entry['manifest'], resolved), info


async def load_manifest(force=False):
    manifest, _ = await load_manifest_with_info(force=force)
    return manifest


async def load_file(rel):
    """按清单白名单读取/代理一个固件文件，返回 (bytes, media_type)。"""
    clean = _clean_rel(rel)
    if not clean or clean != str(rel or '').strip().strip('/').replace('\\', '/'):
        raise FirmwareError('flash.err_file_missing', 404)

    entry = await _get_entry()
    allowed = set()
    for firmware in entry['manifest'].get('firmwares', []):
        for variant in firmware.get('variants') or []:
            if isinstance(variant, dict):
                name = _clean_rel(variant.get('file'))
                if name:
                    allowed.add(name)
    if clean not in allowed:
        raise FirmwareError('flash.err_file_missing', 404)

    resolved = entry['resolved']
    if resolved['kind'] == 'local':
        base = os.path.abspath(resolved['base_dir'])
        full = os.path.abspath(os.path.join(base, *clean.split('/')))
        try:
            inside = os.path.commonpath([base, full]) == base
        except ValueError:
            inside = False
        if not inside or not os.path.isfile(full):
            raise FirmwareError('flash.err_file_missing', 404)

        def _read():
            with open(full, 'rb') as fh:
                return fh.read()

        try:
            data = await asyncio.to_thread(_read)
        except OSError as exc:
            raise FirmwareError('flash.err_file_read', 502, detail=str(exc))
        return data, 'application/octet-stream'

    url = resolved['base_url'] + urllib.parse.quote(clean, safe='/')
    try:
        async with httpx.AsyncClient(timeout=_FILE_TIMEOUT, follow_redirects=True) as client:
            resp = await client.get(url, headers={'User-Agent': _USER_AGENT})
    except Exception as exc:  # noqa: BLE001
        raise FirmwareError('flash.err_file_net', 502, detail=str(exc))
    if resp.status_code != 200:
        raise FirmwareError('flash.err_file_http', 502, status=resp.status_code)
    return resp.content, 'application/octet-stream'


def clear_cache():
    """配置变更或测试时清空缓存。"""
    _CACHE.clear()


__all__ = ['FirmwareError', 'resolve_source', 'load_manifest', 'load_manifest_with_info',
           'load_file', 'clear_cache']