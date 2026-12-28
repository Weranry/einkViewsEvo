"""`status` 与 `doctor`：一屏看服务现状、一键查最常见的七类故障。"""
import os
import shutil
import socket
import subprocess
import sys
import time

from modules.cli import context, out


def _counts():
    """账号 / 用户组 / 激活码 / 插件四项计数。库不可用时全部返回 None，命令照样能跑。"""
    data = {'accounts': None, 'groups': None, 'codes': None,
            'plugins_on': None, 'plugins_total': None}
    try:
        context.ensure_db()
        from modules.database import accounts, groups, activations
        data['accounts'] = len(accounts.get_all_accounts())
        data['groups'] = len(groups.get_all_groups())
        data['codes'] = len(activations.list_codes())
    except Exception:
        pass
    try:
        from modules.database.states import get_plugin_states
        states = get_plugin_states() or {}
        pdir = os.path.join(context.root(), 'plugins')
        names = []
        if os.path.isdir(pdir):
            names = [n for n in os.listdir(pdir)
                     if os.path.isfile(os.path.join(pdir, n, 'plugin.json'))]
        data['plugins_total'] = len(names)
        data['plugins_on'] = sum(1 for n in names if states.get(n, True))
    except Exception:
        pass
    return data


def _git_info():
    from modules import updater
    root = context.root()
    if not updater.is_git_repo(root):
        return None
    code, text, _err = updater._run_git(root, ['log', '-1', '--format=%h %s'])
    head = text.strip() if code == 0 else ''
    code, text, _err = updater._run_git(root, ['status', '--porcelain'])
    dirty = len([ln for ln in (text or '').splitlines() if ln.strip()]) if code == 0 else None
    return {'head': head, 'dirty': dirty}


def _service_alive():
    """端口能不能连：只看库里的会话会误判，进程被强杀时会留下未闭合的会话。"""
    try:
        with socket.create_connection(('127.0.0.1', context.port()), timeout=1):
            return True
    except OSError:
        return False


def _runtime():
    """本次运行 / 累计运行 / 首次启动。库不可用时全 None，status 照常输出其它行。"""
    data = {'uptime': None, 'total': None, 'since': None, 'session': None}
    try:
        context.ensure_db()
        from modules.database import stats as db_stats
        from modules.utils.timezone import fmt_duration, utc_string_to_local
        running = db_stats.get_running_session()
        data['session'] = running
        if running and _service_alive():
            data['uptime'] = fmt_duration(running['uptime_seconds'])
        elif running:
            data['uptime'] = '服务未运行（会话未闭合）'
        else:
            data['uptime'] = '-  服务未运行'
        data['total'] = fmt_duration(db_stats.get_total_uptime_seconds())
        since = db_stats.get_server_info('first_startup')
        data['since'] = utc_string_to_local(since) if since else '-'
    except Exception:
        pass
    return data


def cmd_uptime(args):
    """运行时间：本次、累计、首次启动 + 最近几次会话。"""
    context.ensure_db()
    from modules.database import stats as db_stats
    from modules.utils.timezone import fmt_duration, utc_string_to_local

    first = db_stats.get_server_info('first_startup')
    last = db_stats.get_server_info('last_startup')
    running = db_stats.get_running_session()
    alive = _service_alive()
    if running and alive:
        uptime = '%s  %s %s' % (fmt_duration(running['uptime_seconds']),
                                running['mode'], running['version'])
    elif running:
        uptime = '服务未运行（会话未闭合，%s 起）' % utc_string_to_local(running['start_time'])
    else:
        uptime = '-  服务未运行'
    pairs = [
        ('first_startup', utc_string_to_local(first) if first else '-'),
        ('last_startup', utc_string_to_local(last) if last else '-'),
        ('uptime', uptime),
        ('total_uptime', fmt_duration(db_stats.get_total_uptime_seconds())),
        ('sessions', db_stats.get_session_count()),
    ]
    out.kv(pairs)

    n = getattr(args, 'n', 5) or 5
    sessions = db_stats.get_session_stats(limit=n)
    if sessions:
        print()
        out.rows(
            [[utc_string_to_local(s['start_time']), s['mode'], s['version'],
              fmt_duration(s['uptime_seconds']), s['requests']] for s in sessions],
            head=['started', 'mode', 'version', 'uptime', 'requests'],
        )
    return 0


def cmd_status(args):
    from modules.app_core import FRAMEWORK_VERSION
    from modules import config_store

    version = FRAMEWORK_VERSION
    try:
        # get_mode() 在库还没被应用初始化过时返回 None，这里兜成 dev 而不是让整行消失
        mode = config_store.get_mode() or 'dev'
    except Exception:
        mode = '-'

    size = None
    path = '-'
    try:
        path = context.db_path()
        size = os.path.getsize(path) if os.path.isfile(path) else 0
    except Exception:
        pass

    data = _counts()
    git = _git_info()
    runtime = _runtime()

    pairs = [
        ('version', version),
        ('mode', mode),
        ('port', context.port()),
        ('python', '%s (%s)' % (sys.version.split()[0], 'venv' if sys.prefix != sys.base_prefix else 'system')),
        ('uptime', runtime['uptime']),
        ('total', runtime['total']),
        ('since', runtime['since']),
        ('db', '%s  %s' % (path, out.human_size(size)) if size is not None else path),
        ('accounts', data['accounts']),
        ('groups', data['groups']),
        ('codes', data['codes']),
        ('plugins', '%d / %d 已启用' % (data['plugins_on'], data['plugins_total'])
         if data['plugins_total'] is not None else None),
        ('git', ('%s  %s' % (git['head'], 'clean' if git['dirty'] == 0 else '%d 处改动' % git['dirty']))
         if git else None),
    ]
    out.kv(pairs)
    return 0


def _check_db():
    try:
        context.ensure_db()
        from modules.database import core
        conn = core._get_conn()
        row = conn.execute('PRAGMA integrity_check').fetchone()
        state = row[0] if row else 'unknown'
        size = out.human_size(os.path.getsize(context.db_path()))
        if state != 'ok':
            return 'fail', 'integrity %s  %s' % (state, size)
        conn.execute('SELECT 1 FROM accounts LIMIT 1')
        return 'ok', 'integrity ok  %s  %s' % (size, context.db_path())
    except Exception as exc:
        return 'fail', '%s: %s' % (type(exc).__name__, exc)


def _check_port():
    try:
        with socket.create_connection(('127.0.0.1', context.port()), timeout=2):
            return 'ok', '%d 可连接' % context.port()
    except OSError:
        return 'warn', '%d 无人监听（服务未启动？）' % context.port()


def _check_git():
    from modules import updater
    root = context.root()
    if not updater.is_git_repo(root):
        return 'fail', '不是 git 仓库，更新功能不可用'
    _code, text, _err = updater._run_git(root, ['remote', 'get-url', 'origin'])
    url = (text or '').strip()
    _code, tls, _err = updater._run_git(root, ['config', '--get', 'http.sslVersion'])
    tls = (tls or '').strip() or '未设置'
    info = _git_info()
    return 'ok', '%s  %s  ssl=%s' % (info['head'] if info else '-', url, tls)


def _check_deps():
    try:
        proc = subprocess.run([sys.executable, '-m', 'pip', 'check'],
                              capture_output=True, text=True, timeout=90)
        if proc.returncode == 0:
            return 'ok', '已安装依赖自洽'
        lines = [ln for ln in (proc.stdout or '').splitlines() if ln.strip()]
        return 'warn', lines[0] if lines else 'pip check 返回非 0'
    except Exception as exc:
        return 'warn', '无法执行 pip check: %s' % exc


def _check_plugins():
    pdir = os.path.join(context.root(), 'plugins')
    if not os.path.isdir(pdir):
        return 'warn', '没有 plugins 目录'
    good = bad = 0
    try:
        import json
        for name in os.listdir(pdir):
            path = os.path.join(pdir, name, 'plugin.json')
            if not os.path.isfile(path):
                continue
            try:
                with open(path, 'r', encoding='utf-8') as fh:
                    json.load(fh)
                good += 1
            except Exception:
                bad += 1
    except Exception as exc:
        return 'fail', str(exc)
    if bad:
        return 'warn', '%d 个清单可解析，%d 个损坏' % (good, bad)
    return 'ok', '%d 个清单全部可解析' % good


def _check_tz():
    try:
        import config
        offset = getattr(config, 'DEFAULT_TIMEZONE_OFFSET', None)
        local = time.strftime('%Z %z')
        return 'ok', 'offset=%s  本机=%s' % (offset, local)
    except Exception as exc:
        return 'warn', str(exc)


def _check_disk():
    try:
        usage = shutil.disk_usage(context.root())
        pct = usage.used * 100.0 / usage.total
        msg = '%s 可用 / %s 共  %.0f%% 已用' % (
            out.human_size(usage.free), out.human_size(usage.total), pct)
        return ('warn' if pct >= 90 else 'ok'), msg
    except Exception as exc:
        return 'warn', str(exc)


CHECKS = (
    ('db', _check_db),
    ('port', _check_port),
    ('git', _check_git),
    ('deps', _check_deps),
    ('plugins', _check_plugins),
    ('tz', _check_tz),
    ('disk', _check_disk),
)


def cmd_doctor(args):
    bad = 0
    for name, fn in CHECKS:
        try:
            state, msg = fn()
        except Exception as exc:
            state, msg = 'fail', '%s: %s' % (type(exc).__name__, exc)
        if state == 'fail':
            bad += 1
        out.line(name, state, msg)
    if bad:
        print()
        out.fail('%d 项需要处理' % bad)
        return 1
    return 0