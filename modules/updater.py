"""框架热更新：从 git 远端拉取新代码 → 覆盖框架文件 → 清掉上一版的残留 → 按需装依赖。

一次更新做四件事，顺序不能换：

1. 需要新依赖时**先**装（按远端那份清单），装不上就整体放弃，代码保持旧版；
2. `git checkout <ref> -- <白名单>` 用远端内容覆盖框架文件；
3. 删掉白名单里「远端已经没有」的文件——React 产物带 content hash，每版换名字，
   只覆盖不删就会在 `modules/admin_ui/web` 里一代代堆积；
4. `git reset --mixed <ref>` 把 HEAD 与索引推到远端（工作区文件不动）。不推 HEAD 的话
   「本地提交」永远停在更新前的版本，面板会一直报有更新、影响文件数越滚越大。

范围是刻意划死的：**只动框架与 requirements，不碰 `plugins/` 与 `data/`**。
插件目录是使用方自己写/自己装的，`data/` 是运行数据（数据库、备份、上传），
被一次自动更新覆盖掉就是事故。唯一例外是 `data/docs/CLI.md`——它是随框架
发布的文档源，不随数据变化，需要跟着框架一起更新。更新完框架代码必须重启进程才生效（插件热重载只覆盖
`plugins/**`），因此本模块只负责「把文件换好」，重启由调用方决定（见 `restart_process`）。

所有函数都是同步阻塞的（git / pip 都是外部进程），调用方负责放进 worker 线程。
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from modules.utils import plog

# 允许被更新覆盖的路径（相对仓库根）。显式白名单而不是「排除 plugins/data」：
# 仓库里将来多出一个目录时，白名单的失效方式是「更新不到它」，黑名单的失效方式是
# 「把使用方的私有文件覆盖掉」——两者的代价不对等。
FRAMEWORK_PATHS = (
    'modules',
    'run.py',
    'app.py',
    'config.py',
    'requirements.txt',
    'requirements-local.txt',
    'public',
    'data/docs/CLI.md',
)

# 清残留的范围：只有 modules。public/ 里可能放着使用方自己的站点资源，删错就是事故；
# 而「每次构建都换文件名」的垃圾只产生在 modules/admin_ui 下，清 modules 就够。
_CLEAN_PATHS = ('modules',)

# 依赖清单：requirements-local.txt 里有一行 `-r requirements.txt`，装上它就同时覆盖两者。
# 它缺失（老版本仓库）时退回 requirements.txt。
_REQUIREMENTS_CANDIDATES = ('requirements-local.txt', 'requirements.txt')

# git 命令超时（秒）：fetch 走网络，给宽一点；其余都是本地操作
_FETCH_TIMEOUT = 25
# 兜底那次带 TLS1.2 与低速阈值，链路更慢，多给一点时间
_FETCH_TIMEOUT_TLS = 45
# 覆盖与清理由 checkout/clean 完成，本地磁盘操作，跟网络无关，给足时间
_APPLY_TIMEOUT = 120
_GIT_TIMEOUT = 30
_PIP_TIMEOUT = 900

# 「检查更新」结果的内存缓存（秒）。`/admin/api/runtime` 每次打开「关于」页都会带上更新
# 状态，而一次实时检查要跑 `git fetch`（网络，实测 1.9s，无网络时几十秒）。
# 因此：页面打开只读缓存（`cached_check_update`），用户点「检查更新」才实时 fetch 并刷新缓存。
# 缓存的是整份结果（含 fetch_failed 这类失败原因）：失败也缓存，避免每次开页都重等一遍。
_CHECK_CACHE_SECONDS = 600
_check_cache = {}      # (root, remote, branch) → (时间戳, 结果)
_check_lock = threading.Lock()

# 分支名白名单：只允许 git 分支名里的常规字符。`git fetch` / `git checkout` 会把以 `-`
# 开头的参数当成选项，`..` 还能构造 rev 区间，所以这两个形态单独排除。
_BRANCH_RE = re.compile(r'^[A-Za-z0-9._/\-]+$')


def list_remotes(root=None):
    """当前仓库已配置的 git remote 名（取不到时返回空列表）"""
    code, out, _ = _run_git(root or project_root(), ['remote'])
    if code != 0:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def validate_update_target(remote, branch, root=None):
    """校验更新目标；返回错误文案（None = 通过）。

    `remote` 只接受 `git remote` 里真实存在的名字：git 命令本身也接受 URL，直接拼进
    `git fetch` 就能让服务端向任意远端发起连接。`branch` 为空表示沿用当前分支（由
    `current_branch()` 从本地 ref 解析，属可信来源），非空时必须是合法分支名。
    """
    remotes = list_remotes(root)
    if not remote or remote not in remotes:
        return f'远端 {remote!r} 不在 git remote 列表中'
    if branch:
        if (not _BRANCH_RE.match(branch)
                or branch.startswith('-')
                or '..' in branch):
            return f'分支名 {branch!r} 不合法'
    return None


def project_root():
    """仓库根：本文件位于 <root>/modules/updater.py"""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _run_git(root, args, timeout=_GIT_TIMEOUT):
    """执行一条 git 命令，返回 (returncode, stdout, stderr)。git 不存在时返回 (-1, '', 原因)。

    环境里显式关掉交互式凭据提示：更新是后台/一键触发的，弹出凭据输入会一直挂到超时。
    """
    env = dict(os.environ)
    env['GIT_TERMINAL_PROMPT'] = '0'
    env.setdefault('GIT_ASKPASS', 'echo')
    try:
        proc = subprocess.run(
            ['git'] + list(args), cwd=root, env=env, timeout=timeout,
            capture_output=True, text=True, encoding='utf-8', errors='replace',
        )
    except FileNotFoundError:
        return -1, '', 'git 不可用'
    except subprocess.TimeoutExpired:
        return -2, '', 'git 命令超时'
    except Exception as exc:
        return -3, '', str(exc)
    return proc.returncode, (proc.stdout or '').strip(), (proc.stderr or '').strip()


def is_git_repo(root=None):
    """当前部署是不是一个 git 检出。打包分发（zip / Docker 镜像）里没有 .git，更新不可用"""
    code, out, _ = _run_git(root or project_root(), ['rev-parse', '--is-inside-work-tree'])
    return code == 0 and out.strip() == 'true'


def current_branch(root=None):
    """当前分支名；处于游离 HEAD 或取不到时返回空串"""
    code, out, _ = _run_git(root or project_root(), ['rev-parse', '--abbrev-ref', 'HEAD'])
    if code != 0:
        return ''
    name = out.strip()
    return '' if name in ('', 'HEAD') else name


def _ref(remote, branch):
    return f'{remote}/{branch}'


def _check_update_uncached(root=None, remote='origin', branch=''):
    """检查是否有更新（实时执行，含一次 `git fetch`）。返回结构：

    {available, reason, detail, branch, remote, local, remote_rev, local_subject, remote_subject, changed}

    `reason` 是给前端做映射的稳定串（not_git / git_missing / no_branch / fetch_failed /
    up_to_date / update_available），`detail` 是原始报错文本（排障用，不做取词）。
    """
    root = root or project_root()
    if not os.path.isdir(os.path.join(root, '.git')):
        return _result(reason='not_git')
    if not is_git_repo(root):
        return _result(reason='not_git')

    branch = branch or current_branch(root)
    if not branch:
        return _result(reason='no_branch')

    # 更新目标必须来自可信白名单：remote 只能是已配置的 git remote，branch 只能是合法分支名。
    # 否则请求体里的 `remote` 可以是任意 URL，`branch` 还能伪造 git 选项。
    problem = validate_update_target(remote, branch, root)
    if problem:
        return _result(reason='invalid_target', detail=problem,
                       branch=branch, remote=remote)

    # 本地信息不需要网络：先取出来，即使 fetch 失败面板也有东西可显示，
    # 不必整页都是「-」
    local = _git_rev(root, 'HEAD')
    local_subject = _git_subject(root, 'HEAD')
    here = {'branch': branch, 'remote': remote,
            'local': local, 'local_subject': local_subject}

    code, err, spent = _fetch(root, remote, branch)
    if code == -1:
        return _result(reason='git_missing', **here)
    if code != 0:
        return _result(reason='fetch_failed',
                       detail=f'{err}（{spent:.0f}s 后放弃）', **here)

    ref = _ref(remote, branch)
    remote_rev = _git_rev(root, ref)
    if not local or not remote_rev:
        return _result(reason='fetch_failed', detail=err, **here)

    changed = _changed_files(root, ref)
    return {
        'available': local != remote_rev,
        'reason': 'update_available' if local != remote_rev else 'up_to_date',
        'detail': '',
        'branch': branch,
        'remote': remote,
        'local': local,
        'remote_rev': remote_rev,
        'local_subject': local_subject,
        'remote_subject': _git_subject(root, ref),
        'changed': changed,
    }


def _fetch(root, remote, branch):
    """取远端：先直连，不行再带 TLS 兜底参数重试一次。返回 (code, 报错, 总耗时秒)。

    国内机器连 GitHub 常见两种死法：TLS 握手被掐（GnuTLS -110）、或者速度低到
    一直不返回。所以第二次显式指定 tls1.2 并设低速阈值，超时也更短；
    两次都失败时把两段原因都带上，排障时能看出是卡在哪一步。
    """
    t0 = time.time()
    code, _out, err = _run_git(root, ['fetch', '--prune', remote, branch],
                               timeout=_FETCH_TIMEOUT)
    if code == 0:
        return 0, err, time.time() - t0

    code2, _out2, err2 = _run_git(
        root,
        ['-c', 'http.sslVersion=tlsv1.2', '-c', 'http.lowSpeedLimit=1000',
         '-c', 'http.lowSpeedTime=20', 'fetch', '--prune', remote, branch],
        timeout=_FETCH_TIMEOUT_TLS,
    )
    if code2 == 0:
        return 0, err2, time.time() - t0

    detail = '；'.join(x for x in (err, err2) if x)
    return (code2 if code2 not in (0,) else code), detail, time.time() - t0


def _remember_check(root, remote, branch, result):
    """记下本次结果供 `cached_check_update` 读取；键里的 remote/branch 可以被面板改来改去，
    因此只保留最近几条，不做无界累积"""
    key = (os.path.abspath(root or project_root()), remote, branch)
    with _check_lock:
        if len(_check_cache) >= 8:
            _check_cache.clear()
        _check_cache[key] = (time.time(), result)


def check_update(root=None, remote='origin', branch=''):
    """检查更新：实时跑一次 `git fetch`，成功后把结果写进缓存（供 `/api/runtime` 只读复用）"""
    result = _check_update_uncached(root, remote, branch)
    _remember_check(root, remote, branch, result)
    return result


def cached_check_update(root=None, remote='origin', branch=''):
    """只读缓存：TTL 内返回上一次检查结果，没有 / 已过期返回 None。

    绝不发起 git fetch——「关于」页打开时不该为了一行状态等一次网络往返。
    """
    key = (os.path.abspath(root or project_root()), remote, branch)
    with _check_lock:
        item = _check_cache.get(key)
    if not item:
        return None
    if time.time() - item[0] > _CHECK_CACHE_SECONDS:
        return None
    return item[1]


def _git_rev(root, ref):
    code, out, _ = _run_git(root, ['rev-parse', ref])
    return out if code == 0 else ''


def _git_subject(root, ref):
    code, out, _ = _run_git(root, ['log', '-1', '--pretty=%s', ref])
    return out if code == 0 else ''


def _changed_files(root, ref):
    """相对 HEAD，远端在这批框架路径上改了哪些文件（用于展示与判断 requirements 是否变化）"""
    code, out, _ = _run_git(root, ['diff', '--name-only', 'HEAD', ref, '--'] + list(FRAMEWORK_PATHS))
    if code != 0 or not out:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def _requirements_changed(changed):
    return [name for name in _REQUIREMENTS_CANDIDATES if name in changed]


def _present_paths(root, ref):
    """远端这棵树里真实存在的白名单路径。

    `git checkout <ref> -- <paths>` 只要有一个 pathspec 匹配不到就整条命令失败、工作区
    一个文件都不改。仓库里删掉某个白名单目录后，更新就会变成这种「假失败」——所以先探
    一遍 `ls-tree`，只 checkout 远端确实有的那些路径。
    """
    code, out, _ = _run_git(root, ['ls-tree', ref, '--'] + list(FRAMEWORK_PATHS))
    if code != 0:
        return list(FRAMEWORK_PATHS)
    present = {line.rsplit('\t', 1)[-1].strip() for line in out.splitlines() if line.strip()}
    return [path for path in FRAMEWORK_PATHS if path in present]


def _bad_requirement_lines(content):
    """找出「两条依赖写在同一行」这类格式错误，返回 [(行号, 原文)]。

    清单是一行一条，漏掉换行会把两条拼成一个包名（`a==1.2.3b==4.5.6`）。pip 只会报
    `No matching distribution found for a==1.2.3b==4.5.6`，指向的是那个假包名，
    完全看不出问题其实在清单里，所以更新前先在本地按行挡掉。
    """
    bad = []
    for i, raw in enumerate(content.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        if line.count('==') > 1:
            bad.append((i, line))
    return bad


def _install_requirements(root, ref, names):
    """按**远端版本**的依赖清单装依赖，语义是「先保证依赖装得上，再换代码」。

    清单从 `git show <ref>:<file>` 取，不动工作区：这样 pip 失败时工作区代码还是旧的、
    依赖也还是旧的，两边一致（若先覆盖代码再装依赖，中途失败会留下「新代码 + 旧依赖」
    这种半截状态）。

    清单之间会互相引用（`requirements-local.txt` 第一行就是 `-r requirements.txt`），
    pip 把 `-r` 的相对路径解析成「相对当前清单所在目录」——只把一份清单丢进 /tmp，
    嵌套引用就会去找 `/tmp/requirements.txt` 并报 `Could not open requirements file`。
    所以这里把远端存在的几份清单一并写进**同一个临时目录**，保持相对位置再交给 pip。
    """
    tmpdir = None
    try:
        tmpdir = tempfile.mkdtemp(prefix='einkviews-req-')
    except OSError as exc:
        return str(exc)
    try:
        paths = {}
        for name in _REQUIREMENTS_CANDIDATES:
            code, content, _err = _run_git(root, ['show', f'{ref}:{name}'])
            if code != 0 or not content:
                continue
            bad = _bad_requirement_lines(content)
            if bad:
                return f'{name} 第 {bad[0][0]} 行把两条依赖写在同一行（漏了换行）：{bad[0][1][:80]}'
            path = os.path.join(tmpdir, name)
            with open(path, 'w', encoding='utf-8') as f:
                f.write(content + '\n')
            paths[name] = path
        if not paths:
            return '依赖清单读取失败'

        errors = []
        for name in names:
            path = paths.get(name)
            if not path:
                errors.append(f'{name} 读取失败')
                continue
            try:
                proc = subprocess.run(
                    [sys.executable, '-m', 'pip', 'install', '-r', path],
                    cwd=root, timeout=_PIP_TIMEOUT,
                    capture_output=True, text=True, encoding='utf-8', errors='replace',
                )
                if proc.returncode == 0:
                    # 成功一份即可：requirements-local.txt 内含 `-r requirements.txt`，两者都覆盖
                    return ''
                errors.append((proc.stderr or proc.stdout or '').strip()[-500:])
            except Exception as exc:
                errors.append(str(exc))
        return '；'.join(e for e in errors if e)[-500:]
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _prune_removed(root):
    """删掉清残留范围内「远端已经没有、工作区还留着」的文件，返回删掉的个数。

    失败返回 None。只动 `_CLEAN_PATHS`，不碰 plugins/ 与 data/。不用 `-x`：
    被 .gitignore 忽略的运行时文件（`__pycache__` 等）不属于「上一版留下的垃圾」。
    """
    code, out, _err = _run_git(root, ['clean', '-nd', '--'] + list(_CLEAN_PATHS))
    if code != 0:
        return None
    count = len([line for line in out.splitlines() if line.strip()])
    if not count:
        return 0
    code, _out, _err = _run_git(root, ['clean', '-fdq', '--'] + list(_CLEAN_PATHS))
    return count if code == 0 else None


def apply_update(root=None, remote='origin', branch='', download_only=False):
    """拉取更新并（可选）覆盖框架文件。

    download_only=True 时只做 fetch——把远端对象取回本地备用，工作区一行不改。
    返回 {success, reason, detail, changed, requirements, branch, remote}。
    """
    root = root or project_root()
    info = check_update(root, remote=remote, branch=branch)
    if info['reason'] in ('not_git', 'git_missing', 'no_branch', 'invalid_target'):
        return _apply_result(info, success=False)
    if info['reason'] == 'fetch_failed':
        return _apply_result(info, success=False)
    if download_only:
        # fetch 已在 check_update 里完成，「仅下载」到这一步就是成功
        return _apply_result(info, success=True, reason='downloaded' if info['available'] else 'up_to_date')

    if not info['available']:
        return _apply_result(info, success=True, reason='up_to_date')

    ref = _ref(info['remote'], info['branch'])
    req_files = _requirements_changed(info['changed'])
    if req_files:
        err = _install_requirements(root, ref, req_files)
        if err:
            return _apply_result(info, success=False, reason='pip_failed', detail=err)

    # 只覆盖白名单路径：`git checkout <ref> -- <paths>` 把远端那棵树里这些路径的内容
    # 写进工作区，其余文件（plugins/、data/、使用方自己的改动）原样不动。
    # 先过滤出远端真实存在的路径：checkout 碰到任何一个不存在的 pathspec 就会整条失败
    paths = _present_paths(root, ref)
    if not paths:
        return _apply_result(info, success=False, reason='checkout_failed',
                             detail='远端没有可更新的框架路径')
    code, _out, err = _run_git(root, ['checkout', ref, '--'] + paths, timeout=_APPLY_TIMEOUT)
    if code != 0:
        return _apply_result(info, success=False, reason='checkout_failed', detail=err)

    # 推进 HEAD：checkout 只改工作区，不动 HEAD。HEAD 不跟着走的话，「本地提交」会永远
    # 停在更新前的版本——面板一直报「有可用更新」、影响文件数从那一版起越滚越大，
    # 用户点一次「更新」等于把同一段历史重放一遍。reset --mixed 只改 HEAD 与索引，
    # 工作区文件一个不碰，plugins/ 里用户删掉的插件也不会被复活。
    code, _out, err = _run_git(root, ['reset', '--mixed', ref], timeout=_APPLY_TIMEOUT)
    if code != 0:
        return _apply_result(info, success=False, reason='checkout_failed', detail=err)

    # 清残留：远端这次删掉的文件必须跟着从工作区消失。React 产物带 content hash，
    # 每版文件名都换，只覆盖不删的话 web/ 会一代代往下堆（线上实测堆到 20 个，正常 10 个）。
    # 必须排在 reset 之后：checkout 只覆盖内容、不动索引，旧 chunk 此刻还算「跟踪文件」，
    # clean 根本不碰；reset 把索引对齐到远端之后它们才成为未跟踪文件，这一步才删得掉。
    removed = _prune_removed(root)
    if removed is None:
        return _apply_result(info, success=False, reason='checkout_failed',
                             detail='清理旧文件失败')

    plog.info(f'[更新] 已更新到 {ref} · {len(info["changed"])} 个文件'
              + (f' · 清掉旧文件 {removed} 个' if removed else '')
              + (f' · 依赖已安装 {req_files}' if req_files else ''))
    return _apply_result(info, success=True, reason='updated', requirements=req_files)


def _result(reason, detail='', branch='', remote='', **extra):
    out = {
        'available': False, 'reason': reason, 'detail': detail, 'branch': branch,
        'remote': remote, 'local': '', 'remote_rev': '', 'local_subject': '',
        'remote_subject': '', 'changed': [],
    }
    out.update(extra)
    return out


def _apply_result(info, success, reason=None, detail=None, requirements=None):
    return {
        'success': bool(success),
        'reason': reason or info.get('reason', ''),
        'detail': info.get('detail', '') if detail is None else detail,
        'branch': info.get('branch', ''),
        'remote': info.get('remote', ''),
        'available': info.get('available', False),
        'changed': info.get('changed', []),
        'requirements': requirements or [],
        'remote_rev': info.get('remote_rev', ''),
        'remote_subject': info.get('remote_subject', ''),
    }


# ---- 自动更新（由调度循环驱动，只有 leader 实例执行） ----

def update_mode():
    """当前更新模式：off / download / auto（非法值一律当 off）"""
    import config
    value = str(getattr(config, 'UPDATE_MODE', 'off') or '').strip().lower()
    if value in ('download', 'auto'):
        return value
    return 'off'


def update_settings():
    """面板「关于」页要回显的更新设置（不含检查结果）"""
    import config
    return {
        'mode': update_mode(),
        'remote': str(getattr(config, 'UPDATE_REMOTE', 'origin') or 'origin').strip() or 'origin',
        'branch': str(getattr(config, 'UPDATE_BRANCH', '') or '').strip(),
        'auto_times': str(getattr(config, 'UPDATE_AUTO_TIMES', '') or '').strip(),
    }


def _auto_step(app):
    """自动更新的一轮（同步，跑在 worker 线程）：到点了就按模式拉取/更新，更新成功则重启"""
    mode = update_mode()
    if mode == 'off':
        return None
    from modules.database.core import is_db_available
    if not is_db_available():
        return None
    from modules.database.stats import get_server_info, set_server_info
    from modules.prerender.scheduler import last_daily_occurrence

    settings = update_settings()
    occurrence = last_daily_occurrence(settings['auto_times'])
    if not occurrence:
        return None
    if occurrence <= (get_server_info('update_auto_last') or ''):
        return None

    error = ''
    restarted = False
    try:
        result = apply_update(
            remote=settings['remote'], branch=settings['branch'],
            download_only=(mode == 'download'),
        )
        if not result['success']:
            error = result['detail'] or result['reason']
        elif mode == 'auto' and result['reason'] == 'updated':
            restarted = True
    except Exception as exc:
        error = str(exc)
        plog.exception('自动更新失败')
    # 无论成败都记已处理：不记的话调度循环每 10 秒重试一次，网络不通会变成高频失败风暴
    set_server_info('update_auto_last', occurrence)
    set_server_info('update_auto_error', error or '')
    if error:
        plog.error(f'[更新] {error}')
    if restarted:
        # 放在最后：重启是终态动作，先记完「上次执行」再重启，否则重启后这条记录丢了会重复更新
        from modules.utils.restart import restart_process
        restart_process(app)
    return occurrence


async def maybe_run_scheduled_update(app):
    """调度循环每轮调用一次；由 leader 实例执行（与自动备份共用同一个循环）"""
    import asyncio
    await asyncio.to_thread(_auto_step, app)


__all__ = [
    'FRAMEWORK_PATHS', 'project_root', 'is_git_repo', 'current_branch',
    'check_update', 'cached_check_update', 'apply_update', 'update_mode', 'update_settings',
    'maybe_run_scheduled_update',
]