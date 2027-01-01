"""eInkViews 命令行入口。

用法见 `python -B modules/cli/__main__.py --help`（在项目根目录也可用
`python -B -m modules.cli --help`）。这个文件只负责把 argv 交给 `modules.cli`，
不写 `__pycache__`（和 run.py 一样关掉字节码），保证跑完不留垃圾。
"""
import os
import sys

sys.dont_write_bytecode = True
os.environ['PYTHONDONTWRITEBYTECODE'] = '1'

project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if project_root not in sys.path:
    sys.path.insert(0, project_root)

from modules.cli import main  # noqa: E402  （必须先塞好 sys.path）


if __name__ == '__main__':
    sys.exit(main())
