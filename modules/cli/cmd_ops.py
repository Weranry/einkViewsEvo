"""`plugin` / `cfg` / `cache` / `log`：日常运维最常碰的四类操作。"""
import json
import os
import subprocess

from modules.cli import context, out


# ---------------------------------------------------------------- 插件

def _plugin_dirs():
    pdir = os.path.join(context.root(), 'plugins')
    if not os.path.isdir(pdir):
        return []
    return sorted(n for n in os.listdir(pdir)
                  if os.path.isfile(os.path.join(pdir, n, 'plugin.json')))


def _manifest(name):
    path = os.path.join(context.root(), 'plugins', name, 'plugin.json')
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            return json.load(fh)
    except Exception:
        return {}


def _states():
    context.ensure_db()
    from modules.database.states import get_plugin_states
    return get_plugin_states() or {}


def cmd_plugin_list(args):
    states = _states()
    names = _plugin_dirs()
    if not names:
        out.note('没有找到插件')
        return 0
    items = []
    for name in names:
        meta = _manifest(name)
        on = states.get(name, True)
        items.append(['on' if on else 'off', name,
                      meta.get('version') or '-', (meta.get('description') or '')[:44]])
    out.rows(items)
    print()
    out.kv([('total', len(names)),
            ('enabled', sum(1 for i in items if i[0] == 'on'))])
    return 0


def _set_plugin(name, enabled):
    if name not in _plugin_dirs():
        out.fail('没有这个插件：%s' % name)
        return 1
    context.ensure_db()
    from modules.database.states import save_plugin_state
    save_plugin_state(name, bool(enabled))
    out.done('插件 %s 已%s（重启服务后生效）' % (name, '启用' if enabled else '禁用'))
    return 0


def cmd_plugin_on(args):
    return _set_plugin(args.name, True)


def cmd_plugin_off(args):
    return _set_plugin(args.name, False)


def cmd_plugin_reload(args):
    out.note('插件改动需要重启服务：`einkviews svc restart`（进程外无法热替换模块）')
    return 2


# ---------------------------------------------------------------- 配置

def _config_default(key):
    import config
    return getattr(config, key, None)


def _effective():
    """每个键的生效值：库里的覆盖优先，没有覆盖就取 config.py 的默认值。"""
    context.ensure_db()
    from modules.database.states import get_config_overrides
    overrides = get_config_overrides() or {}
    from modules.admin.config_schema import CONFIG_LABELS
    values = {}
    for key in CONFIG_LABELS:
        if key in overrides:
            values[key] = (overrides[key], 'db')
        else:
            values[key] = (_config_default(key), 'config')
    return values


def _fmt(value):
    if isinstance(value, (list, tuple)):
        return ', '.join(str(v) for v in value)
    if isinstance(value, bool):
        return 'true' if value else 'false'
    return '' if value is None else str(value)


def cmd_cfg_list(args):
    from modules.admin.config_schema import CONFIG_LABELS, SENSITIVE_KEYS
    values = _effective()
    show = getattr(args, 'show', False)
    items = []
    for key in sorted(values):
        value, source = values[key]
        text = out.mask(_fmt(value), show) if key in SENSITIVE_KEYS else _fmt(value)
        items.append([key, text, source, CONFIG_LABELS.get(key) or ''])
    out.rows(items, head=['key', 'value', 'from', 'label'])
    return 0


def cmd_cfg_get(args):
    from modules.admin.config_schema import SENSITIVE_KEYS
    values = _effective()
    key = args.key.upper()
    if key not in values:
        out.fail('没有这个配置项：%s' % key)
        return 1
    value, source = values[key]
    text = out.mask(_fmt(value), getattr(args, 'show', False)) if key in SENSITIVE_KEYS else _fmt(value)
    out.kv([('key', key), ('value', text), ('from', source)])
    return 0


def _coerce(key, raw):
    """按默认值的类型把命令行字符串转成该配置项要的类型。"""
    default = _config_default(key)
    if isinstance(default, bool):
        return str(raw).lower() in ('1', 'true', 'yes', 'on', '是', '开')
    if isinstance(default, int) and not isinstance(default, bool):
        try:
            return int(str(raw).strip())
        except ValueError:
            raise ValueError('期望整数，收到 %r' % raw)
    if isinstance(default, float):
        try:
            return float(str(raw).strip())
        except ValueError:
            raise ValueError('期望小数，收到 %r' % raw)
    if isinstance(default, (list, tuple)):
        return [part for part in str(raw).replace('，', ',').split(',') if part.strip()]
    return str(raw)


def cmd_cfg_set(args):
    from modules.admin.config_schema import CONFIG_LABELS
    from modules.admin.config_routes import _validate_config_value
    key = args.key.upper()
    if key not in CONFIG_LABELS:
        out.fail('没有这个配置项：%s' % key)
        return 1
    if not args.yes:
        out.note('将写入 %s = %s，确认请加 -y' % (key, args.value))
        return 2
    try:
        value = _coerce(key, args.value)
    except ValueError as exc:
        out.fail(str(exc))
        return 2
    problem = _validate_config_value(key, value)
    if problem:
        out.fail(problem[0])
        return 1
    context.ensure_db()
    from modules.database.states import save_config_override
    save_config_override(key, value)
    out.done('%s = %s 已写入（重启服务后生效）' % (key, _fmt(value)))
    return 0


# ---------------------------------------------------------------- 缓存

def cmd_cache_stat(args):
    from modules.cache import cache
    data = cache.stats()
    out.kv([('entries', '%s / %s' % (data.get('size'), data.get('maxsize'))),
            ('hits', data.get('hits')),
            ('misses', data.get('misses')),
            ('hit_rate', '%s%%' % data.get('hit_rate'))])
    return 0


def cmd_cache_clear(args):
    from modules.cache import cache
    cache.clear()
    out.done('缓存已清除')
    return 0


# ---------------------------------------------------------------- 日志

def _log_path():
    import config
    raw = (getattr(config, 'LOG_FILE', '') or '').strip()
    if not raw:
        return None
    return raw if os.path.isabs(raw) else os.path.join(context.root(), raw)


def _tail(path, count):
    rows = []
    with open(path, 'r', encoding='utf-8', errors='replace') as fh:
        for ln in fh:
            rows.append(ln.rstrip('\n'))
    return rows[-count:]


def _journal_hint():
    if context.systemd_available():
        out.note('没有配置文件日志出口；用 `journalctl -u %s -n 50 --no-pager` 看服务日志'
                 % context.UNIT_NAME)
    else:
        out.note('config.LOG_FILE 未设置，进程日志只写 stdout')


def cmd_log_tail(args):
    path = _log_path()
    if not path or not os.path.isfile(path):
        _journal_hint()
        return 1
    for ln in _tail(path, args.n or 50):
        print(ln)
    return 0


def cmd_log_errors(args):
    path = _log_path()
    if not path or not os.path.isfile(path):
        _journal_hint()
        return 1
    hits = [ln for ln in _tail(path, 4000) if '[ERROR]' in ln or '[WARN]' in ln]
    if not hits:
        out.done('最近没有 ERROR / WARN')
        return 0
    for ln in hits[-max(1, args.n or 20):]:
        print(ln)
    return 0


# ---------------------------------------------------------------- 文档站

def cmd_docs_rebuild(args):
    """重建文档站：需要一份 app.state（权限分组要读库），这里用 vercel 模式轻量构建。"""
    out.note('文档站由服务启动与权限变更自动增量刷新，命令行不单独重建')
    return 2