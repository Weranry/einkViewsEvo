"""屏幕尺寸 ↔ 视图尺寸的匹配规则：设备渲染项与内容策略共用一份。

同一块 W×H 的屏幕既接受 W×H 的视图，也接受 H×W 的视图（渲染后转 90° 落进屏幕坐标系，
基础旋转角 90）。两处各抄一份的话，很容易出现「设备弹窗里能选、策略里选不了」或者
「策略里存下了、渲染出来的宽高对不上」。
"""
from modules.errors.errors import ParamError


def size_key_for(width, height):
    """像素宽高 → 框架标准尺寸键；非标准尺寸返回 ''"""
    from modules.generate_views.canvas_factory import SIZES
    width, height = int(width or 0), int(height or 0)
    if width <= 0 or height <= 0:
        return ''
    for key, dims in SIZES.items():
        if tuple(dims) == (width, height):
            return key
    return ''


def route_fits(route, width, height):
    """这条视图路由能落到该屏幕上的尺寸 → `[(尺寸键, 基础旋转角)]`，空列表 = 一个都不匹配。

    标准尺寸查框架 `SIZES`，插件自定义尺寸取视图模块声明的宽高（`scan_plugin_routes`
    随路由带出 `size_dims`）。屏幕 W×H 同时接受 W×H 与 H×W 的视图：
    后者渲染出来是横向的，必须再转 90° 才能落进屏幕坐标系，所以基础旋转角是 90。
    """
    from modules.generate_views.canvas_factory import SIZES
    declared = route.get('size_dims') or {}
    fits = []
    for size in route.get('sizes') or []:
        # 标准键以框架 SIZES 为准，只有非标准键才看视图模块的声明
        dims = SIZES.get(size) or declared.get(size)
        if not dims:
            continue
        dims = tuple(dims)
        if dims == (width, height):
            fits.append((size, 0))
        elif dims == (height, width):
            fits.append((size, 90))
    return fits


def rotate_for_fit(value, base):
    """基础旋转角 + 是否翻转 180° → 规范化 rotate 参数；非法组合抛 ParamError。

    base=0（宽高一致）只接受「不转」或 180°（'h'）；base=90（宽高对调）只接受
    90°（'cc'）或 270°（'c'）。不这样卡的话，前端传错或旧脚本传 `rotate=90`
    会得到一张宽高对不上的图。
    """
    value = str(value or '').strip()
    if base == 0:
        if value in ('', 'h'):
            return value
    elif base == 90:
        if value in ('', 'cc'):
            return 'cc'
        if value == 'c':
            return 'c'
    raise ParamError('api.err_rotate')