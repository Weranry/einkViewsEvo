"""CLI 的公共上下文：项目根、数据库、端口、服务单元名。

只做「拿到能干活的对象」，不含任何命令逻辑；所有命令模块都从这里取环境，
避免各自猜路径或重复初始化数据库。
"""
import os
import sys

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
UNIT_NAME = 'einkviews.service'

_db_ready = False


def root():
    return PROJECT_ROOT


def ensure_path():
    """把项目根塞进 sys.path：直接 `python -B modules/cli/__main__.py` 时 `modules` 才 import 得到。"""
    if PROJECT_ROOT not in sys.path:
        sys.path.insert(0, PROJECT_ROOT)


def port():
    raw = (os.environ.get('PORT') or '5000').strip()
    try:
        return int(raw)
    except ValueError:
        return 5000


def db_path():
    from modules.database import core
    return core.db_path()


def ensure_db():
    """初始化数据库连接（幂等）。SQLite 首次调用会建表，之后只校验版本。"""
    global _db_ready
    if _db_ready:
        return
    from modules.database import core
    core.init_db()
    _db_ready = True


def db_available():
    try:
        ensure_db()
        return True
    except Exception:
        return False


def systemd_available():
    """判断本机是否有可用的 systemd 与同名单元。"""
    if not os.path.isdir('/run/systemd/system'):
        return False
    for base in ('/etc/systemd/system', '/lib/systemd/system', '/usr/lib/systemd/system'):
        if os.path.isfile(os.path.join(base, UNIT_NAME)):
            return True
    return False


def is_windows():
    return os.name == 'nt'