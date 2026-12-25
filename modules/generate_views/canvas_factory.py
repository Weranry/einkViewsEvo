from PIL import Image, ImageDraw
from modules.generate_views.image_transform import rotate_image, invert_image
from modules.generate_views.palette_mapper import (
    BLACK, BLUE, GREEN, ORANGE, RED, WHITE, YELLOW, map_palette)

# 预定义常用尺寸的墨水屏，h表示横屏，v表示竖屏
SIZES = {
    'm':    (200, 200), # 对应1.54inch墨水屏，无需区分
    'hl':   (250, 122), # 对应2.13inch墨水屏，横屏
    'hxl':  (384, 184), # 对应3.50inch墨水屏，横屏
    'h2xl': (400, 300), # 对应4.20inch墨水屏，横屏
    'h3xl': (600, 480), # 对应5.83inch墨水屏，横屏
    'h4xl': (800, 480), # 对应7.50inch墨水屏，横屏
    'vl':   (122, 250), # 对应2.13inch墨水屏，竖屏
    'vxl':  (184, 384), # 对应3.50inch墨水屏，竖屏
    'v2xl': (300, 400), # 对应4.20inch墨水屏，竖屏
    'v3xl': (480, 640), # 对应5.83inch墨水屏，竖屏
    'v4xl': (480, 800)  # 对应7.50inch墨水屏，竖屏
}

# 多色面板的统一调色板表：全项目唯一入口。
# colors   调色板索引顺序（0 号位永远是白＝纸面）
# format   该面板唯一的数组格式正式名（array_formats 由此派生）
# fallback 无设备体验显示时，面板没有的颜色落到哪种墨色（标准色）
PALETTE_SPECS = {
    'bw':     {'colors': (WHITE, BLACK), 'format': 'array', 'fallback': BLACK},      # 白黑 双色
    'bwr':    {'colors': (WHITE, BLACK, RED), 'format': 'bwrarray', 'fallback': RED},  # 白黑红 三色
    'bwy':    {'colors': (WHITE, BLACK, YELLOW), 'format': 'bwyarray', 'fallback': YELLOW},  # 白黑黄 三色
    'bwry':   {'colors': (WHITE, BLACK, RED, YELLOW), 'format': 'bwryarray', 'fallback': RED},  # 白黑红黄 四色
    '7color': {'colors': (WHITE, BLACK, RED, YELLOW, GREEN, BLUE, ORANGE),
               'format': '7carray', 'fallback': BLACK},  # 白黑红黄绿蓝橙 七色
}

# 扁平 RGB 列表（PIL putpalette 与旧调用方口径不变）
PALETTES = {
    key: [v for color in spec['colors'] for v in color]
    for key, spec in PALETTE_SPECS.items()
}


def _rgb_hex(rgb):
    return '#%02x%02x%02x' % tuple(rgb)


def sizes_payload():
    """标准尺寸的接口形态：{键: [宽, 高]}（所有接口共用这一份，不再各自序列化）"""
    return {key: [int(size[0]), int(size[1])] for key, size in SIZES.items()}


def palette_specs_payload():
    """调色板目录的接口形态（前端色块 / 无设备体验共用），与 PALETTES 同一来源"""
    return {
        key: {
            'colors': [_rgb_hex(color) for color in spec['colors']],
            'format': spec['format'],
            'fallback': _rgb_hex(spec['fallback']),
        }
        for key, spec in sorted(PALETTE_SPECS.items())
    }


# 按调色板建一张 P 模式画布：预定义尺寸与自定义尺寸共用这一条路径
def _new_canvas(width, height, palette_type, cmode):
    palette = PALETTES.get(palette_type)
    if not palette:
        raise ValueError(f'未知调色板类型: {palette_type}')
    palette = map_palette(palette, cmode)
    img = Image.new('P', (width, height))
    img.putpalette(palette)
    draw = ImageDraw.Draw(img)
    return img, draw

# 创建预定义尺寸的墨水屏画布，必须指定调色板
def create_canvas(size_key, palette_type, cmode=None):
    size = SIZES.get(size_key)
    if not size:
        raise ValueError(f'未知尺寸: {size_key}')
    return _new_canvas(size[0], size[1], palette_type, cmode)

# 创建任意分辨率的墨水屏画布：插件的非标准尺寸（如 272×792）走这里。
# 尺寸键由视图模块自己声明（`WIDTH` / `HEIGHT` 或 `SIZE = (宽, 高)`），框架据此把
# 设备上报的宽高反查成尺寸键，因此自定义画布不必登记进上面的 SIZES。
def create_custom_canvas(width, height, palette_type, cmode=None):
    return _new_canvas(int(width), int(height), palette_type, cmode)

# 对图像进行最终处理转换格式，旋转和反转
def finalize_image_common(img, rotate=0, invert=False):
    rgb_img = img.convert('RGB')
    rgb_img = rotate_image(rgb_img, rotate)
    if invert:
        rgb_img = invert_image(rgb_img)
    return rgb_img
