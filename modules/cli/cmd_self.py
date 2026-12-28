"""`einkviews self …`：入口壳自己的状态、安装、卸载。"""
from modules.cli import entry, out


def _show(data):
    out.kv([
        ('path', data.get('path')),
        ('exists', 'yes' if data.get('exists') else 'no'),
        ('in_path', 'yes' if data.get('in_path') else 'no'),
    ])


def cmd_self_status(args):
    _show(entry.status())
    return 0


def cmd_self_install(args):
    data = entry.install(force=getattr(args, 'force', False))
    out.kv([
        ('path', data['path']),
        ('written', 'yes' if data['wrote'] else 'no（内容已是最新）'),
        ('in_path', 'yes' if data['in_path'] else 'no'),
    ])
    if not data['in_path'] and entry.os.name != 'nt':
        out.warn('%s 不在 PATH，把它加进 shell 的 PATH 后再开新终端' % data['dir'])
    elif not data['in_path']:
        out.note('已写进用户 PATH，新开的终端生效')
    return 0


def cmd_self_uninstall(args):
    data = entry.uninstall()
    out.kv([('path', data['path']), ('removed', 'yes' if data['removed'] else 'no')])
    if entry.os.name == 'nt':
        out.note('用户 PATH 里那条空目录不碍事，需要的话手动删')
    return 0