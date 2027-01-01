"""入口壳：把 `einkviews` 放进 PATH。

首次启动自动安装（幂等，内容一致就不重写），也可以手动
`einkviews self install|uninstall|status`。壳只做一件事：
用当前解释器跑 modules/cli/__main__.py，参数原样带过去。

Windows 壳是 .cmd，落在 %LOCALAPPDATA%\\eInkViews\\bin 并追加进用户 PATH；
Linux 壳是 #!/bin/sh，落在 ~/.local/bin（默认已在 PATH，不在就只报不写 profile）。
"""
import os
import sys
from pathlib import Path

NAME = 'einkviews'


def entry_path():
    if os.name == 'nt':
        base = os.environ.get('LOCALAPPDATA') or str(Path.home())
        return Path(base) / 'eInkViews' / 'bin' / (NAME + '.cmd')
    return Path.home() / '.local' / 'bin' / NAME


def _cli_path():
    from modules.cli import context
    return Path(context.PROJECT_ROOT) / 'modules' / 'cli' / '__main__.py'


def _body():
    py, cli = sys.executable, _cli_path()
    if os.name == 'nt':
        return '@echo off\r\n"%s" -B "%s" %%*\r\n' % (py, cli)
    return '#!/bin/sh\nexec "%s" -B "%s" "$@"\n' % (py, cli)


def _norm(p):
    return os.path.normcase(str(p).rstrip('\\/'))


def in_path(dir_):
    """目录在不在 PATH 配置里：先看本进程环境，Windows 再查用户 PATH（注册表）。"""
    target = _norm(dir_)
    for part in os.environ.get('PATH', '').split(os.pathsep):
        if part and _norm(part) == target:
            return True
    if os.name == 'nt':
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as key:
                value, _ = winreg.QueryValueEx(key, 'Path')
            return any(_norm(p) == target for p in value.split(';') if p)
        except Exception:
            return False
    return False


def _broadcast_env():
    """Windows 通知资源管理器环境变量变了，新开的终端才会带上新 PATH。"""
    if os.name != 'nt':
        return
    try:
        import ctypes
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, 'Environment', 0x2, 5000, None)
    except Exception:
        pass


def ensure_user_path(dir_):
    """把目录追加进用户 PATH，只追加、不动存量顺序。返回「当前进程」是否已可见。

    Windows 写 HKCU\\Environment；Linux 不改 profile，只回报是否已在 PATH。
    """
    if os.name != 'nt':
        return in_path(dir_)
    import winreg
    want = str(dir_)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment', 0,
                        winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try:
            value, kind = winreg.QueryValueEx(key, 'Path')
        except FileNotFoundError:
            value, kind = '', winreg.REG_EXPAND_SZ
        parts = [p for p in value.split(';') if p]
        if not any(_norm(p) == _norm(want) for p in parts):
            parts.append(want)
            winreg.SetValueEx(key, 'Path', 0, kind or winreg.REG_EXPAND_SZ, ';'.join(parts))
            _broadcast_env()
            return False
    return in_path(dir_)


def install(force=False):
    path = entry_path()
    body = _body()
    path.parent.mkdir(parents=True, exist_ok=True)
    wrote = True
    if path.exists() and not force:
        try:
            old = path.read_text(encoding='utf-8', errors='ignore')
            wrote = old.replace('\r\n', '\n') != body.replace('\r\n', '\n')
        except Exception:
            wrote = True
    if wrote:
        path.write_text(body, encoding='utf-8', newline='')
        if os.name != 'nt':
            path.chmod(0o755)
    return {
        'path': str(path),
        'wrote': wrote,
        'dir': str(path.parent),
        'in_path': ensure_user_path(path.parent),
    }


def uninstall():
    path = entry_path()
    removed = False
    try:
        if path.exists():
            path.unlink()
            removed = True
    except Exception:
        removed = False
    return {'path': str(path), 'removed': removed}


def status():
    path = entry_path()
    return {'path': str(path), 'exists': path.exists(), 'dir': str(path.parent),
            'in_path': in_path(path.parent)}


def ensure(log=None):
    """启动时调用：装一次，失败只记一行，绝不拦启动。"""
    try:
        result = install()
        if log and result['wrote']:
            log('[cli] 已写入入口壳 %s' % result['path'])
        return result
    except Exception as exc:
        if log:
            log('[cli] 入口壳安装失败（不影响服务）：%s: %s' % (type(exc).__name__, exc))
        return None