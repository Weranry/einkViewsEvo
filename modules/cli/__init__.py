"""命令行入口：注册表 + 分发 + 交互式 shell。

设计约束：
  - 进程外运行，不启动 FastAPI；需要库的命令自己 `ensure_db()`。
  - 写操作一律先打印计划，`-y` 才落库/落盘。
  - 退出码 0 成功、1 失败、2 参数或确认问题（供 shell 脚本判断）。
"""
import argparse
import shlex
import sys

from modules.cli import cmd_data, cmd_ops, cmd_self, cmd_status, cmd_update, context, out

ENTRY = 'einkviews'

# 顶级命令名：服务内控制台（run_core.console_listener）拿它判断「这行该不该转给 CLI」
TOP_COMMANDS = ('status', 'uptime', 'doctor', 'update', 'svc', 'reload', 'plugin', 'cfg',
                'cache', 'log', 'db', 'acct', 'code', 'docs', 'self', 'shell')


def _group(sub, name, text):
    parser = sub.add_parser(name, help=text)
    parser.set_defaults(fn=None)
    return parser.add_subparsers(dest='sub')


def build_parser():
    parser = argparse.ArgumentParser(
        prog='einkviews',
        description='eInkViews 管理命令',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='''示例:
  %s status
  %s update check
  %s update apply -y --restart
''' % ((ENTRY,) * 3),
    )
    sub = parser.add_subparsers(dest='cmd', metavar='<命令>')

    sub.add_parser('status', help='版本 / 模式 / 端口 / 库 / 插件 / git 一屏状态'
                   ).set_defaults(fn=cmd_status.cmd_status)
    p = sub.add_parser('uptime', help='运行时间：本次、累计、首次启动、最近几次会话')
    p.set_defaults(fn=cmd_status.cmd_uptime)
    p.add_argument('-n', type=int, default=5, help='列出最近几次启动，默认 5')
    sub.add_parser('doctor', help='七项自检：库、端口、git、依赖、插件、时区、磁盘'
                   ).set_defaults(fn=cmd_status.cmd_doctor)

    up = _group(sub, 'update', '检查更新 / 应用更新 / 更新历史')
    p = up.add_parser('check', help='远端是否有更新：两侧提交、影响文件数、耗时')
    p.set_defaults(fn=cmd_update.cmd_update_check)
    p.add_argument('--remote', default='origin')
    p.add_argument('--branch', default='')
    p = up.add_parser('apply', help='应用更新（默认只预演）')
    p.set_defaults(fn=cmd_update.cmd_update_apply)
    p.add_argument('--remote', default='origin')
    p.add_argument('--branch', default='')
    p.add_argument('--dry-run', action='store_true', help='只列出将覆盖的文件')
    p.add_argument('--restart', action='store_true', help='更新后立刻重启服务')
    p.add_argument('-y', '--yes', action='store_true')
    p = up.add_parser('history', help='最近的版本提交记录')
    p.set_defaults(fn=cmd_update.cmd_update_history)
    p.add_argument('-n', type=int, default=10)

    svc = _group(sub, 'svc', '服务状态 / 重启 / 生成 unit')
    p = svc.add_parser('status', help='单元是否 active、MainPID、端口监听')
    p.set_defaults(fn=cmd_update.cmd_svc_status)
    p = svc.add_parser('restart', help='重启服务（无 sudo 时 kill MainPID 交给 systemd）')
    p.set_defaults(fn=cmd_update.cmd_svc_restart)
    p = svc.add_parser('install', help='打印可直接落地的 systemd unit')
    p.set_defaults(fn=cmd_update.cmd_svc_install)

    p = sub.add_parser('reload', help='等价于 svc restart')
    p.set_defaults(fn=cmd_update.cmd_svc_restart)

    pl = _group(sub, 'plugin', '插件启停与清单')
    p = pl.add_parser('list', help='插件清单：开关状态、版本、描述')
    p.set_defaults(fn=cmd_ops.cmd_plugin_list)
    p = pl.add_parser('on', help='启用插件（重启后生效）')
    p.set_defaults(fn=cmd_ops.cmd_plugin_on)
    p.add_argument('name')
    p = pl.add_parser('off', help='禁用插件（重启后生效）')
    p.set_defaults(fn=cmd_ops.cmd_plugin_off)
    p.add_argument('name')
    p = pl.add_parser('reload', help='热重载插件（进程外不可用，请用 svc restart）')
    p.set_defaults(fn=cmd_ops.cmd_plugin_reload)
    p.add_argument('name')

    cf = _group(sub, 'cfg', '配置读写')
    p = cf.add_parser('list', help='列出可改的配置项与当前值')
    p.set_defaults(fn=cmd_ops.cmd_cfg_list)
    p.add_argument('--show', action='store_true', help='显示密钥类明码')
    p = cf.add_parser('get', help='读一项配置（来源：库覆盖 / 代码默认）')
    p.set_defaults(fn=cmd_ops.cmd_cfg_get)
    p.add_argument('key')
    p.add_argument('--show', action='store_true', help='显示密钥类明码')
    p = cf.add_parser('set', help='写一项配置（默认只预演）')
    p.set_defaults(fn=cmd_ops.cmd_cfg_set)
    p.add_argument('key')
    p.add_argument('value')
    p.add_argument('-y', '--yes', action='store_true')

    ca = _group(sub, 'cache', '缓存统计与清空')
    p = ca.add_parser('stat', help='字体缓存条目数与占用')
    p.set_defaults(fn=cmd_ops.cmd_cache_stat)
    p = ca.add_parser('clear', help='清空缓存')
    p.set_defaults(fn=cmd_ops.cmd_cache_clear)

    lg = _group(sub, 'log', '日志查看')
    p = lg.add_parser('tail', help='最近 N 行日志')
    p.set_defaults(fn=cmd_ops.cmd_log_tail)
    p.add_argument('-n', type=int, default=50)
    p = lg.add_parser('errors', help='只打印含错误关键字的行')
    p.set_defaults(fn=cmd_ops.cmd_log_errors)
    p.add_argument('-n', type=int, default=20)

    db = _group(sub, 'db', '库信息 / 备份 / 整理')
    p = db.add_parser('info', help='表数、占用、integrity、journal 模式')
    p.set_defaults(fn=cmd_data.cmd_db_info)
    p = db.add_parser('backup', help='备份库到文件')
    p.set_defaults(fn=cmd_data.cmd_db_backup)
    p.add_argument('-o', '--out', default='')
    p = db.add_parser('vacuum', help='整理库、回收空间')
    p.set_defaults(fn=cmd_data.cmd_db_vacuum)

    ac = _group(sub, 'acct', '账号启停与改密')
    p = ac.add_parser('list', help='账号列表：ID、姓名、用户组、状态')
    p.set_defaults(fn=cmd_data.cmd_acct_list)
    p = ac.add_parser('enable', help='启用账号')
    p.set_defaults(fn=cmd_data.cmd_acct_enable)
    p.add_argument('name')
    p = ac.add_parser('disable', help='禁用账号')
    p.set_defaults(fn=cmd_data.cmd_acct_disable)
    p.add_argument('name')
    p = ac.add_parser('passwd', help='改密（交互输入，不回显）')
    p.set_defaults(fn=cmd_data.cmd_acct_passwd)
    p.add_argument('name')
    p.add_argument('-y', '--yes', action='store_true')

    co = _group(sub, 'code', '激活码列表与吊销')
    p = co.add_parser('list', help='激活码列表：状态、绑定账号、有效期')
    p.set_defaults(fn=cmd_data.cmd_code_list)
    p = co.add_parser('revoke', help='吊销一个激活码')
    p.set_defaults(fn=cmd_data.cmd_code_revoke)
    p.add_argument('code')

    p = sub.add_parser('docs', help='文档站，此处不重建')
    p.set_defaults(fn=cmd_ops.cmd_docs_rebuild)

    se = _group(sub, 'self', '入口壳：einkviews 命令本身')
    p = se.add_parser('status', help='壳文件在哪、存不存在、在不在 PATH')
    p.set_defaults(fn=cmd_self.cmd_self_status)
    p = se.add_parser('install', help='写壳并追加进用户 PATH')
    p.set_defaults(fn=cmd_self.cmd_self_install)
    p.add_argument('-f', '--force', action='store_true', help='内容一致也重写')
    p = se.add_parser('uninstall', help='删掉壳')
    p.set_defaults(fn=cmd_self.cmd_self_uninstall)

    p = sub.add_parser('shell', help='交互式会话，eink> 提示符')
    p.set_defaults(fn=None)
    return parser


def top_help():
    """[(命令, 一行说明)] —— 服务内控制台的菜谱就靠它，不另写第二份。"""
    parser = build_parser()
    rows = []
    for action in parser._subparsers._group_actions:
        for choice in action._choices_actions:
            rows.append((choice.dest, (choice.help or '').strip()))
    return rows


def run(argv):
    context.ensure_path()
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        if not getattr(args, 'cmd', None):
            parser.print_help()
            return 2
        fn = getattr(args, 'fn', None)
        if fn is None:
            # 组名后面没跟子命令：把该组的帮助打出来
            parser.parse_args([args.cmd, '--help'])
            return 2
        return fn(args) or 0
    except SystemExit as exc:
        # argparse 的 --help 与用法错误都以 SystemExit 收场：转成返回值，
        # 交互式里敲错一条命令不至于把整个 shell 带走
        return int(exc.code or 0)
    except KeyboardInterrupt:
        print()
        return 1
    except Exception as exc:
        out.fail('%s: %s' % (type(exc).__name__, exc))
        return 1


def shell():
    """交互式：一行一条命令，`exit` / Ctrl-D 退出。"""
    context.ensure_path()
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
            out.columns(top_help())
            print()
            out.note('直接写命令单次执行，如 update check；exit 退出')
            continue
        try:
            argv = shlex.split(raw)
        except ValueError as exc:
            print('参数解析失败：%s' % exc)
            continue
        if argv and argv[0] not in TOP_COMMANDS:
            out.fail("未知命令: '%s'，输入 help 看命令" % argv[0])
            continue
        run(argv)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    # 无参数直接进交互（与 redis-cli、mysql 一致）；--help 看命令
    if not argv or argv[0] == 'shell':
        return shell()
    return run(argv)