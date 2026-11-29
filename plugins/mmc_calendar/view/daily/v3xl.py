"""V3XL 秒秒测日历图：按频道号返回当天图像。

尺寸只有 v3xl 一种；图像由秒秒测官方渲染并原样返回（480×640），
这里只做旋转 / 反色的统一收尾，不再重绘或缩放。
"""
from modules.generate_views.canvas_factory import finalize_image_common

from ...lib.fetcher import fetch_calendar_image


async def generate_image(rotate=0, invert=False, cmode=None, **kwargs):
    image = await fetch_calendar_image(kwargs.get('channel'))
    return finalize_image_common(image.convert('RGB'), rotate=rotate, invert=invert)
