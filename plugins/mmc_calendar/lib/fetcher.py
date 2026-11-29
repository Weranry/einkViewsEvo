"""秒秒测日历取数：按频道号请求官方接口，并解码成 PIL 图像。

接口返回的 `iamge_url`（上游拼写如此）指向一个设备帧缓冲二进制文件，
这里沿用官方固件的解码方式：跳过 16 字节头 + 480 字节附加数据与尾部 16 字节，
剩余 38400 字节是 1bpp 位图，按列重排后转置得到 480×640 的竖屏图像。
"""
import time

import httpx
from PIL import Image

from modules.errors.errors import ParamError

_API_URL = 'http://mmc-prod-max.mmc-data.com/Calendar/api/image/get/device/image/'
_TIMEOUT_SECONDS = 15.0
_DEVICE_ID = 'cc50e3fc2b98'

_HEADERS = {
    'Content-Type': 'application/json',
    'User-Agent': 'MMC_WiFi/S.0.5.0',
    'Accept': '*/*',
    'Connection': 'keep-alive',
}

_SRC_WIDTH = 480
_SRC_HEIGHT = 640
_HEADER_BYTES = 16 + 480
_FOOTER_BYTES = 16
_ROW_BYTES = _SRC_HEIGHT // 8  # 80
_FRAME_BYTES = _SRC_WIDTH * _SRC_HEIGHT // 8  # 38400


def _decode_frame(raw):
    """设备帧缓冲 → 480×640 的 '1' 模式图像。"""
    body = raw[_HEADER_BYTES:len(raw) - _FOOTER_BYTES]
    if len(body) < _FRAME_BYTES:
        raise ParamError(f'日历图像数据不完整：需要 {_FRAME_BYTES} 字节，实际 {len(body)} 字节')

    # 源数据按「每行 480 位、共 640 行」存储，逐列重排后再转置成竖屏
    view = bytearray(_FRAME_BYTES)
    for i in range(_ROW_BYTES):
        src = i * _SRC_WIDTH
        for j in range(_SRC_WIDTH):
            view[j * _ROW_BYTES + i] = body[src + j] ^ 0xFF
    return Image.frombytes('1', (_SRC_HEIGHT, _SRC_WIDTH), bytes(view)).transpose(
        Image.Transpose.TRANSPOSE)


async def fetch_calendar_image(channel):
    """取指定频道的当日日历图，返回 480×640 的 PIL 图像。"""
    try:
        channel_id = int(channel)
    except (TypeError, ValueError):
        raise ParamError(f'频道号必须是整数：{channel!r}')
    if channel_id < 1:
        raise ParamError(f'频道号必须大于 0：{channel_id}')

    payload = {
        'device_id_ex': _DEVICE_ID,
        'channel_list': [{
            'channel': channel_id,
            'images_date': [str(int(time.time()))],
        }],
    }

    async with httpx.AsyncClient(timeout=httpx.Timeout(_TIMEOUT_SECONDS),
                                 follow_redirects=True) as client:
        try:
            resp = await client.post(_API_URL, headers=_HEADERS, json=payload)
        except httpx.HTTPError as exc:
            raise ParamError(f'秒秒测日历获取失败: {type(exc).__name__}: {exc}')
        if resp.status_code != 200:
            raise ParamError(f'频道 {channel_id} 获取失败: HTTP {resp.status_code}')

        try:
            data = resp.json()
        except ValueError:
            raise ParamError(f'频道 {channel_id} 返回了非 JSON 响应')

        images = data.get('images') or []
        if not images:
            raise ParamError(f'频道 {channel_id} 没有返回图像')
        # 上游字段名就是 iamge_url；频道无当日数据时返回字符串 "error"
        image_url = images[0].get('iamge_url') or images[0].get('image_url')
        if not image_url or image_url == 'error':
            raise ParamError(f'频道 {channel_id} 当天没有可用图像')

        try:
            img_resp = await client.get(image_url)
        except httpx.HTTPError as exc:
            raise ParamError(f'日历图像下载失败: {type(exc).__name__}: {exc}')
        if img_resp.status_code != 200:
            raise ParamError(f'日历图像下载失败: HTTP {img_resp.status_code}')

    return _decode_frame(img_resp.content)
