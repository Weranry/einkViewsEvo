"""插件目录的唯一定位入口。

此前各处用 `project_root` 拼接、`dirname(__file__)` 相对拼接、`abspath` 相对拼接
三种写法各算一遍 `plugins/` 路径；仓库布局一变就要满仓改。统一到这里后只改一处。
"""
import os

_MODULES_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT_ROOT = os.path.dirname(_MODULES_DIR)


def plugins_root():
    """插件根目录（绝对路径）"""
    return os.path.join(PROJECT_ROOT, 'plugins')


def plugin_dir(name):
    """某个插件的目录（绝对路径）；`name` 由调用方保证来自插件清单，不做路径校验"""
    return os.path.join(plugins_root(), str(name))
