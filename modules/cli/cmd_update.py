"""`update` 与 `svc`：检查/应用更新、重启服务。

两件事的共同点：都只调用项目里已有的实现（`modules.updater` / systemd），
CLI 自己不算任何一份「更新该怎么落」的第二套逻辑。
"""
import os
import signal
import subprocess
import sys
import time

from modules.cli import context, out


def _target(args):
    return (getattr(args, 'remote', None) or 'origin',
            getattr(args, 'branch', None) or '')


def _print_check(info):
    pairs = [
        ('remote', '%s/%s' % (info.get('remote') or '', info.get('branch') or '')),
        ('local', '%s  %s' % (info.get('local_subject') or '-', (info.get('local') or '-')[:7])),
        ('remote_rev', '%s  %s' % (info.get('remote_subject') or '-',
                                   (info.get('remote_rev') or '-')[:7])),
        ('state', info.get('reason')),
        ('files', len(info.get('changed') or [])),
    ]
    if info.get('detail'):
        pairs.append(('detail', info['detail']))
    out.kv(pairs)


def cmd_update_check(args):
    from modules import updater
    remote, branch = _target(args)
    started = time.time()
    info = updater.check_update(remote=remote, branch=branch)
    _print_check(info)
    print('spent    %.1fs' % (time.time() - started))
    return 0 if info.get('reason') in ('up_to_date', 'update_available') else 1


def _print_plan(info):
    changed = info.get('changed') or []
    print('将更新到 %s/%s  %s' % (info.get('remote'), info.get('branch'),
                                  (info.get('remote_rev') or '')[:7]))
    print('影响文件 %d 个：' % len(changed))
    for path in changed[:40]:
        print('  %s' % path)
    if len(changed) > 40:
        print('  … 另有 %d 个' % (len(changed) - 40))


def cmd_update_apply(args):
    from modules import updater
    remote, branch = _target(args)
    info = updater.check_update(remote=remote, branch=branch)
    if info.get('reason') not in ('up_to_date', 'update_available'):
        out.fail('检查失败：%s' % info.get('detail') or info.get('reason'))
        return 1
    if info.get('reason') == 'up_to_date':
        out.done('已是最新（%s %s），无需更新'
                 % (info.get('local_subject') or '-', (info.get('local') or '')[:7]))
        return 0

    _print_plan(info)
    if getattr(args, 'dry_run', False):
        out.note('这是预演，没有改动任何文件。去掉 --dry-run 才执行。')
        return 0
    if not args.yes:
        out.note('确认执行请加 -y（会覆盖 modules/public/run.py 等白名单路径并安装依赖）')
        return 2

    result = updater.apply_update(remote=remote, branch=branch)
    if not result.get('success'):
        out.fail('更新失败：%s' % (result.get('detail') or result.get('reason')))
        return 1
    out.done('更新完成（%s），清掉旧文件 %s 个'
             % (result.get('reason'),
                (len(result.get('changed') or []) if result.get('reason') == 'updated' else 0)))
    if result.get('requirements'):
        out.done('依赖已安装：%s' % ', '.join(result['requirements']))
    if getattr(args, 'restart', False):
        return cmd_svc_restart(args)
    out.note('前端与后端文件已换，服务未重启；要生效请再跑 `einkviews svc restart`')
    return 0


def cmd_update_history(args):
    from modules import updater
    root = context.root()
    count = getattr(args, 'n', 10) or 10
    code, text, err = updater._run_git(root, ['log', '-%d' % count, '--format=%h  %ad  %s',
                                              '--date=short'])
    if code != 0:
        out.fail(err or '读取 git 历史失败')
        return 1
    lines = [ln for ln in (text or '').splitlines() if ln.strip()]
    if not lines:
        out.note('没有历史记录')
        return 0
    for ln in lines:
        print('  ' + ln)
    return 0


# ---------------------------------------------------------------- 服务

def _systemctl(*argv):
    try:
        proc = subprocess.run(['systemctl'] + list(argv), capture_output=True,
                              text=True, timeout=30)
        return proc.returncode, (proc.stdout or '').strip(), (proc.stderr or '').strip()
    except Exception as exc:
        return 127, '', str(exc)


def _unit_pid():
    code, text, _err = _systemctl('show', '-p', 'MainPID', '--value', context.UNIT_NAME)
    if code != 0:
        return None
    try:
        pid = int(text.strip() or 0)
    except ValueError:
        return None
    return pid or None


def cmd_svc_status(args):
    if not context.systemd_available():
        pairs = [('systemd', '不可用（本机没有 %s 单元）' % context.UNIT_NAME),
                 ('port', context.port())]
        out.kv(pairs)
        return 1
    code, text, _err = _systemctl('is-active', context.UNIT_NAME)
    active = (text or '').strip() or 'unknown'
    pid = _unit_pid()
    out.kv([('unit', context.UNIT_NAME),
            ('active', active),
            ('pid', pid or '-'),
            ('port', context.port())])
    return 0 if code == 0 else 1


def cmd_svc_restart(args):
    """重启服务。

    systemd 机器上先试 `systemctl restart`；没有 sudo 权限时它必然失败，
    于是退化成 `kill MainPID` 让 `Restart=always` 把进程拉起来——和面板走同一条路。
    """
    if not context.systemd_available():
        out.fail('本机没有 %s 单元，无法从这里重启' % context.UNIT_NAME)
        return 1
    code, _text, err = _systemctl('restart', context.UNIT_NAME)
    if code == 0:
        out.done('已通过 systemctl 重启 %s' % context.UNIT_NAME)
        return 0

    pid = _unit_pid()
    if not pid:
        out.fail('systemctl 重启失败（%s），也拿不到 MainPID' % (err or '权限不足'))
        return 1
    try:
        os.kill(pid, signal.SIGTERM)
    except Exception as exc:
        out.fail('kill %d 失败：%s' % (pid, exc))
        return 1
    out.done('已终止进程 %d，等待 systemd 拉起' % pid)
    for _ in range(20):
        time.sleep(0.5)
        if _unit_pid():
            break
    code, text, _err = _systemctl('is-active', context.UNIT_NAME)
    out.kv([('active', (text or '').strip()), ('pid', _unit_pid() or '-')])
    return 0 if code == 0 else 1


def cmd_svc_install(args):
    """打印一份可直接落地的 unit 文件（写 /etc 需要 root，这里不代劳）。"""
    root = context.root()
    python = os.path.join(root, '.venv', 'bin', 'python')
    unit = f"""[Unit]
Description=eInkViews
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User={os.environ.get('USER') or 'weranry'}
WorkingDirectory={root}
Environment=PYTHONUNBUFFERED=1
ExecStart={python} -B run.py -prod
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
"""
    print(unit)
    out.note('把上面内容写到 /etc/systemd/system/%s，再执行 '
             '`sudo systemctl daemon-reload && sudo systemctl enable --now %s`'
             % (context.UNIT_NAME, context.UNIT_NAME))
    return 0