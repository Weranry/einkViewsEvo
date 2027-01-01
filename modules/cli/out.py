"""CLI 的输出规范：竖排键值、四档状态词、密钥遮罩。

所有命令只走这一个出口，颜色只在真终端里出现（管道 / `NO_COLOR` / dumb 终端自动退化），
这样 `einkviews status | grep version` 拿到的是干净文本，不会被 ANSI 序列搅乱。
"""
import os
import sys

MASK = '••••••'

_STATE_CODES = {'ok': '32', 'warn': '33', 'fail': '31', 'info': '2'}


def color_on():
    if os.environ.get('NO_COLOR'):
        return False
    if os.environ.get('TERM') == 'dumb':
        return False
    try:
        return sys.stdout.isatty()
    except Exception:
        return False


def paint(text, kind=''):
    code = _STATE_CODES.get(kind)
    if not code or not color_on():
        return text
    return '\x1b[%sm%s\x1b[0m' % (code, text)


def columns(items, indent='   '):
    """两栏菜单：左列命令名，右列一行说明。"""
    rows_ = [(str(k), str(v or '')) for k, v in items]
    if not rows_:
        return
    width = max(len(k) for k, _ in rows_) + 3
    for key, text in rows_:
        print(('%s%-*s%s' % (indent, width, key, text)).rstrip())


def kv(pairs, indent=''):
    """竖排键值：键左对齐成一列，值紧跟其后。

    `pairs` 里值为 None 的行直接跳过，便于各命令按环境省略字段。
    """
    rows = [(str(k), '-' if v is None else str(v)) for k, v in pairs if v is not None]
    if not rows:
        return
    width = max(len(k) for k, _ in rows)
    for key, value in rows:
        print('%s%s%s%s' % (indent, key, ' ' * (width - len(key) + 2), value))


def rows(items, indent='  ', head=None):
    """表格式输出：`items` 是等长列表的序列，`head` 为表头。"""
    data = [[str(c) for c in row] for row in items]
    if head:
        data = [[str(c) for c in head]] + data
    if not data:
        return
    widths = [max(len(row[i]) for row in data) for i in range(len(data[0]))]
    for index, row in enumerate(data):
        cells = [row[i].ljust(widths[i]) for i in range(len(row) - 1)] + [row[-1]]
        print(indent + '  '.join(cells).rstrip())
        if index == 0 and head:
            print(indent + '  '.join('-' * w for w in widths).rstrip())


def line(name, state, message='', indent='  '):
    """自检行：`名字 状态词 说明`，名字与状态词各自成列。"""
    print('%s%s  %s  %s' % (indent, name.ljust(8), paint(state.ljust(4), state), message))


def note(text, indent='  '):
    print('%s%s' % (indent, paint(text, 'info')))


def done(text):
    print(paint('ok   ', 'ok') + text)


def warn(text):
    print(paint('warn ', 'warn') + text)


def fail(text):
    print(paint('fail ', 'fail') + text)


def mask(value, show=False):
    """密钥类值默认遮罩；`show=True` 才给明文。空值保持 `-`。"""
    if value in (None, ''):
        return '-'
    return str(value) if show else MASK


def human_size(num):
    size = float(num or 0)
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if size < 1024 or unit == 'TB':
            return ('%.0f %s' % (size, unit)) if unit == 'B' else ('%.1f %s' % (size, unit))
        size /= 1024