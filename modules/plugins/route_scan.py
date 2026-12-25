"""扫描插件目录下的可选路由（view / json_module / page）。

面板插件页、设备渲染项表单与建任务校验都用这一份：规则各写一份时，同一个插件在
一个页面列得出来、在另一个页面选不到，size 口径也会分叉。
"""
import os

from modules.plugins.paths import plugin_dir

SUBDIRS = ('view', 'json_module', 'page')

# 扫描结果按「插件世代」缓存：一次扫描要 listdir 三个子目录，并对每个 view 条目
# importlib 导入模块（14 个插件约 92 个模块，首次实测 128ms）。面板插件页、设备渲染项
# 表单与策略校验都会调它，但只有装卸 / 开关 / 配置改动才会让结果变化——
# `plugin_generation()` 正好是这些入口统一的世代号（见 plugin_loader.bump_generation）。
# 返回的列表是缓存对象本身，**调用方只读，不得原地修改**。
_cache = {}      # plugin_name → (世代号, routes)


def scan_plugin_routes(plugin_name):
    """→ [{'path': '/插件/种类/名称', 'name': 条目名, 'kind': 种类,
           'sizes': [...], 'size_dims': {尺寸键: (宽, 高)}}]

    `sizes` 只对 view 有意义：取真正实现了 `generate_image` 的模块（utils.py 这类辅助
    模块不是尺寸），其余种类恒为空列表。`size_dims` 是视图模块声明的自定义画布尺寸，
    标准尺寸不在里面（由框架 `canvas_factory.SIZES` 提供）。
    """
    from modules.register.auto_view_routes import available_view_size_dims
    from modules.plugins.plugin_loader import plugin_generation

    generation = plugin_generation()
    hit = _cache.get(plugin_name)
    if hit is not None and hit[0] == generation:
        return hit[1]

    base = plugin_dir(plugin_name)
    routes = []
    for sub in SUBDIRS:
        sub_dir = os.path.join(base, sub)
        if not os.path.isdir(sub_dir):
            continue
        suffix = sub.replace('_module', '')
        for entry in sorted(os.listdir(sub_dir)):
            # 跳过 __pycache__ 等下划线 / 点开头的条目，否则会被当成幽灵路由列出来
            if entry.startswith('_') or entry.startswith('.'):
                continue
            entry_path = os.path.join(sub_dir, entry)
            sizes, size_dims = [], {}
            if os.path.isdir(entry_path):
                route_path = f'/{plugin_name}/{suffix}/{entry}'
                if sub == 'view':
                    size_dims = available_view_size_dims(plugin_name, sub_dir, entry)
                    sizes = sorted(size_dims)
            elif entry.endswith('.py'):
                route_path = f'/{plugin_name}/{suffix}/{entry[:-3]}'
            else:
                continue
            routes.append({
                'path': route_path, 'name': entry, 'kind': suffix,
                'sizes': sizes, 'size_dims': size_dims,
            })
    _cache[plugin_name] = (generation, routes)
    return routes
