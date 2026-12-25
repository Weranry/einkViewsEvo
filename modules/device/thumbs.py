"""设备缩略图：由设备最近一张成功图缩小而来，供后台设备卡片展示「屏幕上现在显示什么」。

存文件不存库：`<数据库目录>/device_thumbs/<account_id>/device-<id>.webp`（与
`device_last/<account_id>/` 同构，备份 / 迁移跟着数据目录走），每台设备只留最新一张，
最长边 320。缩略图只是增强项：生成失败不影响取图；查询端发现文件缺失时会从最近图片
懒生成一次（老设备补图）。旧版平铺在 `device_thumbs/` 根下的文件会在读取时回落，
并由 `image_cache.sweep()` 归位到账号子目录。
"""
import glob
import io
import os

from modules.device import image_cache
from modules.utils import plog

# 最长边像素：卡片里显示 76px 方框，320 足够 3x 屏清晰度又不至于占磁盘
THUMB_MAX_SIDE = 320
_THUMB_QUALITY = 80


def thumb_path(device_id, account_id=None):
    return image_cache.thumb_path(device_id, account_id)


def _legacy_path(device_id):
    return image_cache.legacy_thumb_path(device_id)



def make_thumb_bytes(body):
    """原图字节 → 最长边 320 的 WebP 字节；Pillow 缺失 / 解码失败返回 None（不抛）"""
    if not body:
        return None
    try:
        from PIL import Image
    except Exception as exc:
        plog.exception(f'设备缩略图：Pillow 不可用: {exc}')
        return None
    try:
        with Image.open(io.BytesIO(body)) as img:
            # 1bit / 调色板图直接存 WebP 会有兼容坑，缩略图只给浏览器看，统一转真彩
            if img.mode not in ('RGB', 'RGBA'):
                img = img.convert('RGB')
            img.thumbnail((THUMB_MAX_SIDE, THUMB_MAX_SIDE), Image.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format='WEBP', quality=_THUMB_QUALITY, method=4)
            return buf.getvalue()
    except Exception as exc:
        plog.exception(f'设备缩略图生成失败: {exc}')
        return None


def write_thumb(device_id, body, account_id=None):
    """把原图缩成缩略图落到当前账号子目录；成功返回路径，失败返回 ''（同步，调用方放线程池）"""
    data = make_thumb_bytes(body)
    if not data:
        return ''
    path = thumb_path(device_id, account_id)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'wb') as fh:
            fh.write(data)
        os.replace(tmp, path)
        # 旧版平铺位置留着同一台设备的旧图：新的已经写好，顺手删掉（固定路径，不用扫目录）
        legacy = _legacy_path(device_id)
        if os.path.abspath(legacy) != os.path.abspath(path):
            try:
                os.remove(legacy)
            except OSError:
                pass
        return path
    except OSError as exc:
        plog.exception(f'设备缩略图落盘失败: {exc}')
        return ''


def read_thumb(device_id, account_id=None):
    """读缩略图字节；当前账号目录与旧版平铺位置都找不到返回 None"""
    for path in (thumb_path(device_id, account_id), _legacy_path(device_id)):
        try:
            with open(path, 'rb') as fh:
                return fh.read()
        except OSError:
            continue
    return None


def remove_thumb(device_id, account_id=None):
    """删除该设备的全部缩略图（解绑 / 容量淘汰时清理；文件不存在不算错）"""
    paths = {_legacy_path(device_id)}
    if account_id is not None:
        paths.add(thumb_path(device_id, account_id))
    else:
        # 账号未知（历史数据）：扫一层子目录把该设备的缩略图都找出来
        root = os.path.dirname(_legacy_path(device_id))
        paths.update(glob.glob(os.path.join(root, '*', f'device-{int(device_id)}.webp')))
    for path in paths:
        try:
            os.remove(path)
        except OSError:
            pass
