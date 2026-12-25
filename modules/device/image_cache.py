"""设备图片缓存（回退图 + 缩略图）的目录布局与容量治理。

布局：`<数据库目录>/device_last/<account_id>/device-<id>.<ext>` 与
`<数据库目录>/device_thumbs/<account_id>/device-<id>.webp`。按账号分目录是为了
按用户核算与清理，账号 ID 稳定（改名不影响），设备转移后新图自动落到新目录。

本模块同时负责周期性整理（只允许 leader 调用，见 lifecycle.start_flush_thread）：

1. 迁移：旧版平铺文件（`device_last/device-<id>.<ext>`）移动到当前账号子目录；
   设备转移后遗留在旧账号目录的文件同样归位；
2. 孤儿：设备已解绑 / 库里查不到的文件直接删除；
3. 容量：`DEVICE_IMAGE_CACHE_MAX_MB` 上限，超出后按文件最后修改时间从最旧开始
   淘汰；淘汰回退图时连带删掉它的缩略图并清空库里的 last_image_path。

文件写入与整理之间不做全局互斥：最坏情况是「刚写好的图被整理线程当成旧文件清掉」，
下一次取图会重新写回，不影响正确性；反过来加一把覆盖所有设备写盘的锁，在万级设备
下会把 15KB 的小文件写串行化，代价更高。
"""
import os
import re
import threading
import time

from modules.database.core import db_path

# 整理周期（秒）。容量检查本身要遍历两个目录，不跟着刷盘线程的分钟级周期跑。
CHECK_INTERVAL_SECONDS = 3600

# 同一个进程内不并发整理；拿不到锁说明上一轮还没跑完，直接跳过本轮。
_SWEEP_LOCK = threading.Lock()
_last_sweep_at = 0.0

_NAME_RE = re.compile(r'^device-(\d+)\.([A-Za-z0-9]+)$')
_THUMB_EXT = 'webp'


def media_base():
    """数据目录（与数据库同级；内存库退到用户目录，与旧实现保持一致）。"""
    path = db_path()
    if not path or path == ':memory:':
        return os.path.join(os.path.expanduser('~'), '.einkviews')
    return os.path.dirname(os.path.abspath(path))


def _safe_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _account_key(account_id):
    value = _safe_int(account_id)
    return str(value if value and value > 0 else 0)


def last_image_dir(account_id):
    return os.path.join(media_base(), 'device_last', _account_key(account_id))


def thumb_dir(account_id):
    return os.path.join(media_base(), 'device_thumbs', _account_key(account_id))


def last_image_path(device_id, account_id, ext):
    return os.path.join(last_image_dir(account_id), f'device-{int(device_id)}.{ext}')


def thumb_path(device_id, account_id):
    return os.path.join(thumb_dir(account_id), f'device-{int(device_id)}.{_THUMB_EXT}')


def legacy_thumb_path(device_id):
    """旧版平铺的缩略图路径（迁移期读取用）。"""
    return os.path.join(media_base(), 'device_thumbs', f'device-{int(device_id)}.{_THUMB_EXT}')


def account_of_last_path(path):
    """从 device_last 路径反推账号 ID；旧版平铺（根目录）返回 0，无法识别返回 None。

    设备转移后要用它找到旧账号目录，把那边同一台设备的文件与缩略图一起清掉。
    """
    if not path or not is_managed(path):
        return None
    parent = os.path.dirname(os.path.abspath(str(path)))
    root = os.path.abspath(os.path.join(media_base(), 'device_last'))
    if parent == root:
        return 0
    if os.path.dirname(parent) == root:
        return _safe_int(os.path.basename(parent))
    return None


def same_account(left, right):
    return _account_key(left) == _account_key(right)


def is_managed(path):
    """路径是否落在 device_last / device_thumbs 下（防止误删库里被改坏的路径）。"""
    try:
        base = os.path.abspath(media_base())
        target = os.path.abspath(str(path or ''))
    except (TypeError, ValueError):
        return False
    for root in ('device_last', 'device_thumbs'):
        prefix = os.path.join(base, root) + os.sep
        if target.startswith(prefix):
            return True
    return False


def _entry(dirent, account_id):
    match = _NAME_RE.match(dirent.name)
    if not match:
        return None
    try:
        stat = dirent.stat()
    except OSError:
        return None
    return {
        'path': dirent.path,
        'device_id': int(match.group(1)),
        'ext': match.group(2).lower(),
        'account_id': account_id,
        'size': int(stat.st_size),
        'mtime': float(stat.st_mtime),
    }


def _scan(root):
    """扫描一个根目录：既认 `root/device-*` 旧平铺，也认 `root/<account>/device-*`。"""
    out = []
    try:
        iterator = os.scandir(root)
    except OSError:
        return out
    with iterator:
        for dirent in iterator:
            try:
                if dirent.is_dir(follow_symlinks=False):
                    account = _account_key(dirent.name)
                    with os.scandir(dirent.path) as sub:
                        for child in sub:
                            if not child.is_file(follow_symlinks=False):
                                continue
                            item = _entry(child, account)
                            if item:
                                out.append(item)
                elif dirent.is_file(follow_symlinks=False):
                    item = _entry(dirent, 0)
                    if item:
                        out.append(item)
            except OSError:
                continue
    return out


def _unlink(path):
    try:
        os.remove(path)
        return True
    except OSError:
        return False


def _move(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    os.replace(src, dst)


def _prune_empty_dirs(dirs):
    for directory in dirs:
        try:
            os.rmdir(directory)
        except OSError:
            pass


def sweep(max_mb=0):
    """执行一轮整理；返回统计字典。max_mb<=0 时只整理不淘汰。"""
    from modules.device import store

    stats = {'scanned': 0, 'moved': 0, 'deleted': 0, 'evicted': 0,
             'freed_bytes': 0, 'total_bytes': 0, 'skipped': False}
    if not _SWEEP_LOCK.acquire(blocking=False):
        stats['skipped'] = True
        return stats
    try:
        base = media_base()
        if not os.path.isdir(base):
            return stats
        rows = {}
        for row in store.list_media_devices():
            try:
                rows[int(row['id'])] = row
            except (TypeError, ValueError):
                continue

        last_root = os.path.join(base, 'device_last')
        thumb_root = os.path.join(base, 'device_thumbs')
        last_entries = _scan(last_root)
        thumb_entries = _scan(thumb_root)
        stats['scanned'] = len(last_entries) + len(thumb_entries)

        moved, deleted, dirs = [], [], set()
        path_updates = {}
        clears = set()

        # 1) 回退图：设备不存在 → 删；存在于别的账号目录 → 归位到当前账号目录
        alive_last = []
        for item in last_entries:
            row = rows.get(item['device_id'])
            if row is None:
                if _unlink(item['path']):
                    deleted.append(item['path'])
                    dirs.add(os.path.dirname(item['path']))
                continue
            want = last_image_path(item['device_id'], row.get('account_id'), item['ext'])
            if os.path.abspath(item['path']) != os.path.abspath(want):
                if os.path.exists(want):
                    if _unlink(item['path']):
                        deleted.append(item['path'])
                        dirs.add(os.path.dirname(item['path']))
                    item['path'] = want
                    try:
                        item['size'] = int(os.stat(want).st_size)
                        item['mtime'] = float(os.stat(want).st_mtime)
                    except OSError:
                        continue
                else:
                    try:
                        _move(item['path'], want)
                    except OSError:
                        continue
                    dirs.add(os.path.dirname(item['path']))
                    moved.append((item['path'], want))
                    item['path'] = want
                path_updates[item['device_id']] = want
            alive_last.append(item)

        # 2) 库里没有记录但文件还在（写盘成功、写库失败）→ 认领，保住回退能力
        for item in alive_last:
            row = rows[item['device_id']]
            if not str(row.get('last_image_path') or '').strip():
                path_updates[item['device_id']] = item['path']

        # 3) 缩略图：同样归位/删除；没有对应设备的一律清掉
        alive_thumb = []
        by_device = {}
        for item in thumb_entries:
            row = rows.get(item['device_id'])
            if row is None:
                if _unlink(item['path']):
                    deleted.append(item['path'])
                    dirs.add(os.path.dirname(item['path']))
                continue
            if item['ext'] != _THUMB_EXT:
                if _unlink(item['path']):
                    deleted.append(item['path'])
                    dirs.add(os.path.dirname(item['path']))
                continue
            want = thumb_path(item['device_id'], row.get('account_id'))
            if os.path.abspath(item['path']) != os.path.abspath(want):
                if os.path.exists(want):
                    if _unlink(item['path']):
                        deleted.append(item['path'])
                        dirs.add(os.path.dirname(item['path']))
                    item['path'] = want
                    try:
                        item['size'] = int(os.stat(want).st_size)
                        item['mtime'] = float(os.stat(want).st_mtime)
                    except OSError:
                        continue
                else:
                    try:
                        _move(item['path'], want)
                    except OSError:
                        continue
                    dirs.add(os.path.dirname(item['path']))
                    moved.append((item['path'], want))
                    item['path'] = want
            alive_thumb.append(item)
            by_device.setdefault(item['device_id'], []).append(item)

        if path_updates:
            store.set_last_image_paths(path_updates)

        # 4) 容量：最旧的整台设备优先淘汰（连同缩略图）；只剩缩略图时再单独淘汰缩略图
        total = sum(item['size'] for item in alive_last) + sum(item['size'] for item in alive_thumb)
        limit = 0
        try:
            limit = int(max(0.0, float(max_mb or 0)) * 1024 * 1024)
        except (TypeError, ValueError):
            limit = 0
        if limit and total > limit:
            for item in sorted(alive_last, key=lambda x: x['mtime']):
                if total <= limit:
                    break
                if _unlink(item['path']):
                    total -= item['size']
                    stats['evicted'] += 1
                    stats['freed_bytes'] += item['size']
                    dirs.add(os.path.dirname(item['path']))
                    clears.add(item['device_id'])
                    for thumb in by_device.pop(item['device_id'], []):
                        if _unlink(thumb['path']):
                            total -= thumb['size']
                            stats['freed_bytes'] += thumb['size']
                            dirs.add(os.path.dirname(thumb['path']))
            if total > limit:
                leftovers = [t for group in by_device.values() for t in group]
                for thumb in sorted(leftovers, key=lambda x: x['mtime']):
                    if total <= limit:
                        break
                    if _unlink(thumb['path']):
                        total -= thumb['size']
                        stats['freed_bytes'] += thumb['size']
                        dirs.add(os.path.dirname(thumb['path']))
        if clears:
            store.clear_last_image_paths(clears)

        _prune_empty_dirs(dirs)
        stats['moved'] = len(moved)
        stats['deleted'] = len(deleted)
        stats['total_bytes'] = max(0, total)
        return stats
    finally:
        _SWEEP_LOCK.release()


def maybe_sweep(max_mb=0):
    """按 CHECK_INTERVAL_SECONDS 节流的入口，由刷盘线程的 leader 分支调用。"""
    global _last_sweep_at
    now = time.time()
    if _last_sweep_at and now - _last_sweep_at < CHECK_INTERVAL_SECONDS:
        return None
    _last_sweep_at = now
    try:
        stats = sweep(max_mb)
    except Exception as exc:  # 整理失败不能影响刷盘线程
        from modules.utils import plog
        plog.exception(f'设备图片缓存整理失败: {exc}')
        return None
    if stats.get('moved') or stats.get('deleted') or stats.get('evicted'):
        from modules.utils import plog
        plog.info(
            '设备图片缓存整理：归位 %s，清理 %s，淘汰 %s，释放 %.1fMB，当前 %.1fMB'
            % (stats['moved'], stats['deleted'], stats['evicted'],
               stats['freed_bytes'] / 1048576.0, stats['total_bytes'] / 1048576.0))
    return stats
