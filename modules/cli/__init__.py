"""命令行入口：注册表 + 分发 + 交互式 shell。

设计约束：
  - 进程外运行，不启动 FastAPI；需要库的命令自己 `ensure_db()`。
  - 写操作一律先打印计划，`-y` 才落库/落盘。
  - 退出码 0 成功、1 失败、2 参数或确认问题（供 shell 脚本判断）。
"""
import argparse
import shlex
import sys

from modules.cli import cmd_data, cmd_ops, cmd_status, cmd_update, context, out

ENTRY = 'python -B cli.py'

# 顶级命令名：服务内控制台（run_core.console_listener）拿它判断「这行该不该转给 CLI」
TOP_COMMANDS = ('status', 'doctor', 'update', 'svc', 'reload', 'plugin', 'cfg',
                'cache', 'log', 'db', 'acct', 'code', 'docs', 'shell')


def _group(sub, name, text):
    parser = sub.add_parser(name, help=text)
    parser.set_defaults(fn=None)
    return parser.add_subparsers(dest='sub')


def build_parser():
    parser = argparse.ArgumentParser(
        prog='cli.py',
        description='eInkViews 命令行管理入口（进程外运行，直接读写库与 git）',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='''示例:
  %s status
  %s doctor
  %s update check
  %s update apply --dry-run
  %s update apply -y --restart
  %s cfg get DEFAULT_ROTATE
  %s shell
''' % ((ENTRY,) * 7),
    )
    sub = parser.add_subparsers(dest='cmd', metavar='<命令>')

    sub.add_parser('status', help='版本 / 模式 / 端口 / 库 / 插件 / git 一屏状态'
                   ).set_defaults(fn=cmd_status.cmd_status)
    sub.add_parser('doctor', help='七项自检：库、端口、git、依赖、插件、时区、磁盘'
                   ).set_defaults(fn=cmd_status.cmd_doctor)

    up = _group(sub, 'update', '检查更新 / 应用更新 / 更新历史')
    p = up.add_parser('check'); p.set_defaults(fn=cmd_update.cmd_update_check)
    p.add_argument('--remote', default='origin')
    p.add_argument('--branch', default='')
    p = up.add_parser('apply', help='应用更新（默认只预演）')
    p.set_defaults(fn=cmd_update.cmd_update_apply)
    p.add_argument('--remote', default='origin')
    p.add_argument('--branch', default='')
    p.add_argument('--dry-run', action='store_true', help='只列出将覆盖的文件')
    p.add_argument('--restart', action='store_true', help='更新后立刻重启服务')
    p.add_argument('-y', '--yes', action='store_true')
    p = up.add_parser('history'); p.set_defaults(fn=cmd_update.cmd_update_history)
    p.add_argument('-n', type=int, default=10)

    svc = _group(sub, 'svc', '服务状态 / 重启 / 生成 unit')
    p = svc.add_parser('status'); p.set_defaults(fn=cmd_update.cmd_svc_status)
    p = svc.add_parser('restart'); p.set_defaults(fn=cmd_update.cmd_svc_restart)
    p = svc.add_parser('install', help='打印可直接落地的 systemd unit')
    p.set_defaults(fn=cmd_update.cmd_svc_install)

    p = sub.add_parser('reload', help='重载（当前实现等价于重启服务）')
    p.set_defaults(fn=cmd_update.cmd_svc_restart)

    pl = _group(sub, 'plugin', '插件启停与清单')
    p = pl.add_parser('list'); p.set_defaults(fn=cmd_ops.cmd_plugin_list)
    p = pl.add_parser('on'); p.set_defaults(fn=cmd_ops.cmd_plugin_on); p.add_argument('name')
    p = pl.add_parser('off'); p.set_defaults(fn=cmd_ops.cmd_plugin_off); p.add_argument('name')
    p = pl.add_parser('reload'); p.set_defaults(fn=cmd_ops.cmd_plugin_reload); p.add_argument('name')

    cf = _group(sub, 'cfg', '配置读写')
    p = cf.add_parser('list'); p.set_defaults(fn=cmd_ops.cmd_cfg_list)
    p.add_argument('--show', action='store_true', help='显示密钥类明码')
    p = cf.add_parser('get'); p.set_defaults(fn=cmd_ops.cmd_cfg_get)
    p.add_argument('key')
    p.add_argument('--show', action='store_true')
    p = cf.add_parser('set'); p.set_defaults(fn=cmd_ops.cmd_cfg_set)
    p.add_argument('key'); p.add_argument('value')
    p.add_argument('-y', '--yes', action='store_true')

    ca = _group(sub, 'cache', '缓存')
    p = ca.add_parser('stat'); p.set_defaults(fn=cmd_ops.cmd_cache_stat)
    p = ca.add_parser('clear'); p.set_defaults(fn=cmd_ops.cmd_cache_clear)

    lg = _group(sub, 'log', '日志')
    p = lg.add_parser('tail'); p.set_defaults(fn=cmd_ops.cmd_log_tail)
    p.add_argument('-n', type=int, default=50)
    p = lg.add_parser('errors'); p.set_defaults(fn=cmd_ops.cmd_log_errors)
    p.add_argument('-n', type=int, default=20)

    db = _group(sub, 'db', '库信息 / 备份 / 压缩')
    p = db.add_parser('info'); p.set_defaults(fn=cmd_data.cmd_db_info)
    p = db.add_parser('backup'); p.set_defaults(fn=cmd_data.cmd_db_backup)
    p.add_argument('-o', '--out', default='')
    p = db.add_parser('vacuum'); p.set_defaults(fn=cmd_data.cmd_db_vacuum)

    ac = _group(sub, 'acct', '账号')
    p = ac.add_parser('list'); p.set_defaults(fn=cmd_data.cmd_acct_list)
    p = ac.add_parser('enable'); p.set_defaults(fn=cmd_data.cmd_acct_enable); p.add_argument('name')
    p = ac.add_parser('disable'); p.set_defaults(fn=cmd_data.cmd_acct_disable); p.add_argument('name')
    p = ac.add_parser('passwd'); p.set_defaults(fn=cmd_data.cmd_acct_passwd)
    p.add_argument('name'); p.add_argument('-y', '--yes', action='store_true')

    co = _group(sub, 'code', '激活码')
    p = co.add_parser('list'); p.set_defaults(fn=cmd_data.cmd_code_list)
    p = co.add_parser('revoke'); p.set_defaults(fn=cmd_data.cmd_code_revoke)
    p.add_argument('code')

    p = sub.add_parser('docs', help='文档站（随服务自动刷新）')
    p.set_defaults(fn=cmd_ops.cmd_docs_rebuild)

    p = sub.add_parser('shell', help='交互式，提示符 eink>')
    p.set_defaults(fn=None)
    return parser


def run(argv):
    context.ensure_path()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, 'cmd', None):
        parser.print_help()
        return 2
    fn = getattr(args, 'fn', None)
    if fn is None:
        # 组名后面没跟子命令：把该组的帮助打出来
        parser.parse_args([args.cmd, '--help'])
        return 2
    try:
        return fn(args) or 0
    except KeyboardInterrupt:
        print()
        return 1
    except Exception as exc:
        out.fail('%s: %s' % (type(exc).__name__, exc))
        return 1


def shell():
    """交互式：一行一条命令，`exit` / Ctrl-D 退出。"""
    context.ensure_path()
    parser = build_parser()
    print('eink> 输入 help 看命令，exit 退出')
    while True:
        try:
            raw = input('eink> ').strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not raw:
            continue
        if raw in ('exit', 'quit'):
            return 0
        if raw in ('help', '?'):
            parser.print_help()
            continue
        try:
            argv = shlex.split(raw)
        except ValueError as exc:
            print('参数解析失败：%s' % exc)
            continue
        run(argv)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == 'shell':
        return shell()
    return run(argv)