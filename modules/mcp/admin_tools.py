"""MCP 日常管理工具：内容策略、预渲染、插件/公告/设备/账号/日志/配置等。

所有处理器只做参数整理，具体业务全部走 `admin_request` 调用既有后台接口，
权限口径与网页后台一致；删除/清空类操作要求显式 `confirm=true`。
"""
import json
from urllib.parse import quote

from modules.errors.errors import AccessDeniedError, ParamError
from modules.mcp.admin_bridge import admin_request, json_text


def _text(payload):
    return json_text(payload)


def _require_str(args, name):
    value = args.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ParamError(f'缺少必填字符串参数: {name}')
    return value.strip()


def _require_id(args, name):
    value = args.get(name)
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        raise ParamError(f'{name} 必须是正整数')
    if parsed <= 0:
        raise ParamError(f'{name} 必须是正整数')
    return parsed


def _require_confirm(args, action):
    if args.get('confirm') is not True:
        raise ParamError(f'{action} 属于高风险操作，必须显式传 confirm=true 确认')


def _bool_arg(args, name, default=None):
    value = args.get(name, default)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'yes', 'on')
    if value is None:
        return default
    return bool(value)


def _pick(args, keys):
    return {k: args[k] for k in keys if k in args and args[k] is not None}


# ======================== 内容策略（账号自己的策略） ========================

POLICY_FIELDS = ('slug', 'name', 'width', 'height', 'timezone',
                 'defaults', 'rules', 'fallback', 'enabled')


async def tool_list_policies(ctx, args):
    query = _pick(args, ('width', 'height'))
    return _text(await admin_request(ctx, 'GET', '/admin/api/my/policies', query=query))


async def tool_get_policy_options(ctx, args):
    query = _pick(args, ('width', 'height'))
    return _text(await admin_request(ctx, 'GET', '/admin/api/my/policy-options', query=query))


async def tool_get_policy(ctx, args):
    policy_id = _require_id(args, 'policy_id')
    return _text(await admin_request(ctx, 'GET', f'/admin/api/my/policies/{policy_id}'))


async def tool_create_policy(ctx, args):
    body = _pick(args, POLICY_FIELDS)
    if not body.get('slug'):
        raise ParamError('缺少必填字符串参数: slug')
    return _text(await admin_request(ctx, 'POST', '/admin/api/my/policies', body=body))


async def tool_update_policy(ctx, args):
    policy_id = _require_id(args, 'policy_id')
    body = _pick(args, POLICY_FIELDS)
    if not body:
        raise ParamError('至少提供一个要修改的策略字段')
    return _text(await admin_request(ctx, 'PUT', f'/admin/api/my/policies/{policy_id}', body=body))


async def tool_delete_policy(ctx, args):
    policy_id = _require_id(args, 'policy_id')
    _require_confirm(args, '删除内容策略')
    return _text(await admin_request(ctx, 'DELETE', f'/admin/api/my/policies/{policy_id}'))


async def tool_resolve_policy(ctx, args):
    policy_id = _require_id(args, 'policy_id')
    query = _pick(args, ('at',))
    return _text(await admin_request(ctx, 'GET', f'/admin/api/my/policies/{policy_id}/resolve', query=query))


# ======================== 预渲染任务 ========================

PRERENDER_FIELDS = ('plugin_name', 'route_path', 'name', 'params', 'schedule_type',
                    'interval_seconds', 'daily_time', 'cron_expr', 'cache_ttl_hours', 'enabled')


async def tool_list_prerender_tasks(ctx, args):
    return _text(await admin_request(ctx, 'GET', '/admin/api/prerender/tasks'))


async def tool_create_prerender_task(ctx, args):
    body = _pick(args, PRERENDER_FIELDS)
    for name in ('plugin_name', 'route_path'):
        if not body.get(name):
            raise ParamError(f'缺少必填字符串参数: {name}')
    if not isinstance(body.get('params', {}), dict):
        raise ParamError('params 必须是对象')
    return _text(await admin_request(ctx, 'POST', '/admin/api/prerender/tasks', body=body))


async def tool_update_prerender_task(ctx, args):
    task_id = _require_id(args, 'task_id')
    from modules.prerender import store
    import asyncio
    task = await asyncio.to_thread(store.get_task, task_id)
    if not task:
        raise ParamError(f'预渲染任务不存在: {task_id}')
    raw_params = task.get('params_json') or '{}'
    try:
        params = raw_params if isinstance(raw_params, dict) else json.loads(raw_params)
    except (TypeError, ValueError):
        params = {}
    # params_json 是运行时落库的最终参数（混有 rotate/invert/cmode/fmt 等后处理键），
    # 更新接口只接受查询参数文本；剔除后处理键，否则会把业务参数解析器喂炸。
    from modules.prerender.params import POSTPROCESS_PARAM_KEYS
    if isinstance(params, dict):
        params = {k: v for k, v in params.items()
                  if k not in POSTPROCESS_PARAM_KEYS and v is not None}
    else:
        params = {}
    body = {
        'name': task.get('name') or '',
        'plugin_name': task.get('plugin_name') or '',
        'route_path': task.get('route_path') or '',
        'params': params if isinstance(params, dict) else {},
        'schedule_type': task.get('schedule_type') or 'interval',
        'interval_seconds': task.get('interval_seconds') or 0,
        'daily_time': task.get('daily_time') or '',
        'cron_expr': task.get('cron_expr') or '',
        'cache_ttl_hours': task.get('cache_ttl_hours') or 0,
        'enabled': bool(task.get('enabled')),
    }
    body.update(_pick(args, PRERENDER_FIELDS))
    if not isinstance(body.get('params'), dict):
        raise ParamError('params 必须是对象')
    return _text(await admin_request(ctx, 'PUT', f'/admin/api/prerender/tasks/{task_id}', body=body))


async def tool_delete_prerender_task(ctx, args):
    task_id = _require_id(args, 'task_id')
    _require_confirm(args, '删除预渲染任务')
    return _text(await admin_request(ctx, 'DELETE', f'/admin/api/prerender/tasks/{task_id}'))


async def tool_run_prerender_task(ctx, args):
    task_id = _require_id(args, 'task_id')
    return _text(await admin_request(ctx, 'POST', f'/admin/api/prerender/tasks/{task_id}/run', body={}))


async def tool_clear_prerender_cache(ctx, args):
    _require_confirm(args, '清空预渲染缓存')
    return _text(await admin_request(ctx, 'POST', '/admin/api/prerender/tasks/clear-cache', body={}))


async def tool_preview_prerender_task(ctx, args):
    task_id = _require_id(args, 'task_id')
    data = await admin_request(ctx, 'GET', f'/admin/api/prerender/tasks/{task_id}/preview', query={'meta': '1'})
    return _text({'task_id': task_id, **data})


# ======================== 插件与路由 ========================

async def tool_admin_list_plugins(ctx, args):
    return _text(await admin_request(ctx, 'GET', '/admin/api/plugins'))


async def tool_reload_plugins(ctx, args):
    return _text(await admin_request(ctx, 'POST', '/admin/api/plugins/reload', body={}))


async def tool_toggle_plugin(ctx, args):
    name = _require_str(args, 'name')
    enabled = _bool_arg(args, 'enabled')
    if enabled is None:
        raise ParamError('缺少必填布尔参数: enabled')
    states = getattr(ctx['app'].state, 'plugin_states', {}) or {}
    if name not in states:
        raise ParamError(f'插件不存在: {name}')
    current = bool(states.get(name))
    if current == enabled:
        return _text({'success': True, 'plugin': name, 'enabled': enabled, 'unchanged': True})
    data = await admin_request(ctx, 'POST', f'/admin/api/plugins/{quote(name, safe="")}/toggle', body={})
    return _text({'plugin': name, **data})


async def tool_toggle_route(ctx, args):
    path = _require_str(args, 'path')
    enabled = _bool_arg(args, 'enabled')
    if enabled is None:
        raise ParamError('缺少必填布尔参数: enabled')
    data = await admin_request(ctx, 'POST', '/admin/api/routes/toggle', body={'path': path, 'enabled': enabled})
    return _text({'path': path, 'enabled': enabled, **data})


async def tool_get_plugin_config(ctx, args):
    name = _require_str(args, 'name')
    return _text(await admin_request(ctx, 'GET', f'/admin/api/plugins/{quote(name, safe="")}/config'))


async def tool_save_plugin_config(ctx, args):
    name = _require_str(args, 'name')
    key = _require_str(args, 'key')
    if 'value' not in args:
        raise ParamError('缺少必填参数: value（传 null 可还原默认）')
    return _text(await admin_request(ctx, 'POST', f'/admin/api/plugins/{quote(name, safe="")}/config',
                                    body={'key': key, 'value': args.get('value')}))


async def tool_delete_plugin_config(ctx, args):
    name = _require_str(args, 'name')
    key = _require_str(args, 'key')
    _require_confirm(args, '删除插件配置覆盖')
    return _text(await admin_request(ctx, 'DELETE', f'/admin/api/plugins/{quote(name, safe="")}/config',
                                    query={'key': key}))


async def tool_test_route(ctx, args):
    path = _require_str(args, 'path')
    body = {
        'path': path,
        'params': args.get('params') or {},
        'mode': args.get('mode') or 'single',
        'count': args.get('count') or 1,
        'concurrency': args.get('concurrency') or 4,
    }
    if not isinstance(body['params'], dict):
        raise ParamError('params 必须是对象')
    return _text(await admin_request(ctx, 'POST', '/admin/api/test-route', body=body))


# ======================== 公告 / 设备 / 账号 / 观测 / 配置 ========================

async def tool_list_announcements(ctx, args):
    query = _pick(args, ('limit', 'offset'))
    return _text(await admin_request(ctx, 'GET', '/admin/api/announcements', query=query))


async def tool_create_announcement(ctx, args):
    body = {'title': _require_str(args, 'title'), 'content': str(args.get('content') or ''),
            'group_ids': args.get('group_ids') or []}
    if not isinstance(body['group_ids'], list):
        raise ParamError('group_ids 必须是数组')
    return _text(await admin_request(ctx, 'POST', '/admin/api/announcements', body=body))


async def tool_delete_announcement(ctx, args):
    ann_id = _require_id(args, 'announcement_id')
    _require_confirm(args, '删除公告')
    return _text(await admin_request(ctx, 'DELETE', f'/admin/api/announcements/{ann_id}'))


async def tool_list_device_signins(ctx, args):
    return _text(await admin_request(ctx, 'GET', '/admin/api/device-signins'))


async def tool_decide_device_signin(ctx, args):
    signin_id = _require_id(args, 'signin_id')
    action = _require_str(args, 'action')
    if action not in ('approve', 'reject'):
        raise ParamError('action 只能是 approve 或 reject')
    return _text(await admin_request(ctx, 'POST', f'/admin/api/device-signins/{signin_id}/{action}',
                                    body={'note': str(args.get('note') or '')}))


async def tool_list_admin_devices(ctx, args):
    return _text(await admin_request(ctx, 'GET', '/admin/api/devices'))


async def tool_get_admin_device_account(ctx, args):
    account_id = _require_id(args, 'account_id')
    return _text(await admin_request(ctx, 'GET', f'/admin/api/devices/{account_id}'))


async def tool_set_device_enabled(ctx, args):
    device_id = _require_id(args, 'device_id')
    enabled = _bool_arg(args, 'enabled')
    if enabled is None:
        raise ParamError('缺少必填布尔参数: enabled')
    return _text(await admin_request(ctx, 'PUT', f'/admin/api/devices/{device_id}', body={'enabled': enabled}))


async def tool_list_accounts(ctx, args):
    query = args.get('query') or {}
    if not isinstance(query, dict):
        raise ParamError('query 必须是对象')
    return _text(await admin_request(ctx, 'GET', '/admin/api/accounts', query=query))


async def tool_list_groups(ctx, args):
    return _text(await admin_request(ctx, 'GET', '/admin/api/groups'))


async def tool_get_status(ctx, args):
    return _text(await admin_request(ctx, 'GET', '/admin/api/status'))


async def tool_get_statistics(ctx, args):
    query = args.get('query') or {}
    if not isinstance(query, dict):
        raise ParamError('query 必须是对象')
    return _text(await admin_request(ctx, 'GET', '/admin/api/statistics', query=query))


async def tool_get_request_logs(ctx, args):
    query = args.get('query') or {}
    if not isinstance(query, dict):
        raise ParamError('query 必须是对象')
    return _text(await admin_request(ctx, 'GET', '/admin/api/request-logs', query=query))


async def tool_get_audit_logs(ctx, args):
    query = args.get('query') or {}
    if not isinstance(query, dict):
        raise ParamError('query 必须是对象')
    return _text(await admin_request(ctx, 'GET', '/admin/api/audit-logs', query=query))


async def tool_get_config(ctx, args):
    return _text(await admin_request(ctx, 'GET', '/admin/api/config'))


async def tool_get_cache(ctx, args):
    return _text(await admin_request(ctx, 'GET', '/admin/api/cache'))


async def tool_clear_cache(ctx, args):
    _require_confirm(args, '清空渲染缓存')
    return _text(await admin_request(ctx, 'POST', '/admin/api/cache/clear', body={}))


async def tool_get_runtime(ctx, args):
    return _text(await admin_request(ctx, 'GET', '/admin/api/runtime'))


# ======================== 配置导出 / 导入（预演 + 确认） ========================

async def tool_export_config(ctx, args):
    return _text(await admin_request(ctx, 'GET', '/admin/api/config/export'))


def _preview_config_import(pkg, current):
    from modules.admin.config_routes import (
        CONFIG_SCHEMA, CONFIG_SCHEMA_VERSION, _GROUP_IMPORT_FIELDS,
    )
    if pkg.get('schema') != CONFIG_SCHEMA:
        raise ParamError(f'配置包 schema 必须是 {CONFIG_SCHEMA}')
    try:
        version = int(pkg.get('version'))
    except (TypeError, ValueError):
        version = None
    if version is None or version > CONFIG_SCHEMA_VERSION:
        raise ParamError(f'不支持的配置包版本，当前支持 version ≤ {CONFIG_SCHEMA_VERSION}')
    from modules.admin.config_schema import CONFIG_LABELS
    incoming_cfg = pkg.get('config') if isinstance(pkg.get('config'), dict) else {}
    current_cfg = current.get('config') if isinstance(current.get('config'), dict) else {}
    cfg_known, cfg_unknown = [], []
    cfg_changed = []
    for key, value in incoming_cfg.items():
        if key not in CONFIG_LABELS:
            cfg_unknown.append(key)
            continue
        cfg_known.append(key)
        if current_cfg.get(key) != value:
            cfg_changed.append(key)
    incoming_plugins = pkg.get('plugins') if isinstance(pkg.get('plugins'), dict) else {}
    current_plugins = current.get('plugins') if isinstance(current.get('plugins'), dict) else {}
    plugin_changed = []
    for pname, kv in incoming_plugins.items():
        if not isinstance(kv, dict) or pname not in current_plugins:
            continue
        for key, value in kv.items():
            if str(current_plugins[pname].get(key)) != str(value):
                plugin_changed.append(f'{pname}.{key}')
    incoming_groups = pkg.get('groups') if isinstance(pkg.get('groups'), list) else []
    cur_groups = {g.get('id'): g for g in (current.get('groups') or []) if isinstance(g, dict)}
    group_matched, group_missing, group_changed = [], [], []
    for item in incoming_groups:
        if not isinstance(item, dict) or item.get('id') not in cur_groups:
            group_missing.append(item.get('id') if isinstance(item, dict) else None)
            continue
        gid = item.get('id')
        group_matched.append(gid)
        for key, value in item.items():
            if key not in _GROUP_IMPORT_FIELDS:
                continue
            if cur_groups[gid].get(key) != value:
                group_changed.append(f'{gid}.{key}')
    return {
        'dry_run': True,
        'schema': pkg.get('schema'),
        'version': pkg.get('version'),
        'config': {'known': len(cfg_known), 'unknown_skipped': cfg_unknown, 'changed': cfg_changed},
        'plugins': {'changed': plugin_changed},
        'groups': {'matched': group_matched, 'missing_skipped': group_missing, 'changed': group_changed},
        'note': '以上为预演结果，未写入数据库；确认无误后传 dry_run=false 且 confirm=true 执行导入。',
    }


async def tool_import_config(ctx, args):
    pkg = args.get('package')
    if not isinstance(pkg, dict):
        raise ParamError('package 必须是配置包对象')
    dry_run = _bool_arg(args, 'dry_run', True)
    if dry_run:
        current = await admin_request(ctx, 'GET', '/admin/api/config/export')
        return _text(_preview_config_import(pkg, current))
    _require_confirm(args, '导入配置包')
    return _text(await admin_request(ctx, 'POST', '/admin/api/config/import', body=pkg))


# ======================== 工具注册表 ========================

def _schema(properties=None, required=()):
    return {'type': 'object', 'properties': properties or {}, 'required': list(required),
            'additionalProperties': False}


_POLICY_PROPS = {
    'slug': {'type': 'string', 'description': '策略编号，只允许字母数字下划线连字符，最长 32'},
    'name': {'type': 'string', 'description': '显示名称'},
    'width': {'type': 'integer', 'description': '屏幕宽度像素'},
    'height': {'type': 'integer', 'description': '屏幕高度像素'},
    'timezone': {'type': 'string', 'description': '时区，如 Asia/Shanghai'},
    'defaults': {'type': 'object', 'description': '默认查询参数', 'additionalProperties': True},
    'rules': {'type': 'array', 'description': '规则列表', 'items': {'type': 'object', 'additionalProperties': True}},
    'fallback': {'type': 'object', 'description': '兜底视图配置', 'additionalProperties': True},
    'enabled': {'type': 'boolean', 'description': '是否启用'},
}


def _prerender_props():
    return {
        'plugin_name': {'type': 'string', 'description': '插件名'},
        'route_path': {'type': 'string', 'description': '路由路径，如 /github/view/summary'},
        'name': {'type': 'string', 'description': '任务显示名'},
        'params': {'type': 'object', 'description': '查询参数（视图必须含 size）', 'additionalProperties': True},
        'schedule_type': {'type': 'string', 'enum': ['interval', 'daily', 'cron'], 'description': '调度类型'},
        'interval_seconds': {'type': 'integer', 'description': '间隔秒数'},
        'daily_time': {'type': 'string', 'description': '每日时刻，如 08:00,20:00'},
        'cron_expr': {'type': 'string', 'description': 'cron 表达式（5 段）'},
        'cache_ttl_hours': {'type': 'integer', 'description': '缓存有效期小时，0=不过期'},
        'enabled': {'type': 'boolean', 'description': '是否启用'},
    }


ADMIN_TOOLS = {
    # 内容策略
    'list_policies': {
        'description': '列出当前账号的内容策略，可按屏幕 width/height 过滤。',
        'inputSchema': _schema({'width': {'type': 'integer'}, 'height': {'type': 'integer'}}),
        'handler': tool_list_policies,
    },
    'get_policy_options': {
        'description': '获取当前账号做策略时可选的插件/视图选项，按 width/height 过滤。',
        'inputSchema': _schema({'width': {'type': 'integer'}, 'height': {'type': 'integer'}}),
        'handler': tool_get_policy_options,
    },
    'get_policy': {
        'description': '读取单个内容策略详情。',
        'inputSchema': _schema({'policy_id': {'type': ['string', 'integer']}}, ('policy_id',)),
        'handler': tool_get_policy,
    },
    'create_policy': {
        'description': '新建内容策略：按屏幕尺寸设置规则与兜底视图；至少要有 rules 或 fallback 之一。',
        'inputSchema': _schema({**_POLICY_PROPS,
                                'policy_id': {'type': ['string', 'integer'], 'description': '仅更新时使用'}},
                               ('slug',)),
        'handler': tool_create_policy,
    },
    'update_policy': {
        'description': '修改内容策略；未传字段沿用原值。',
        'inputSchema': _schema({'policy_id': {'type': ['string', 'integer']}, **_POLICY_PROPS},
                               ('policy_id',)),
        'handler': tool_update_policy,
    },
    'delete_policy': {
        'description': '删除内容策略（仍被设备渲染项引用时会被拒绝）；需 confirm=true。',
        'inputSchema': _schema({'policy_id': {'type': ['string', 'integer']},
                                'confirm': {'type': 'boolean'}}, ('policy_id', 'confirm')),
        'handler': tool_delete_policy,
    },
    'resolve_policy': {
        'description': '时刻预览：不传 at=现在，返回此刻命中的规则、视图与下一个切换点。',
        'inputSchema': _schema({'policy_id': {'type': ['string', 'integer']},
                                'at': {'type': 'string', 'description': 'ISO 时间，如 2026-12-28T08:00:00+08:00'}},
                               ('policy_id',)),
        'handler': tool_resolve_policy,
    },
    # 预渲染
    'list_prerender_tasks': {
        'description': '列出预渲染任务、运行中任务与成品缓存概览（需要预渲染分页权限）。',
        'inputSchema': _schema(),
        'handler': tool_list_prerender_tasks,
    },
    'create_prerender_task': {
        'description': '创建定时预渲染任务：plugin_name/route_path/params（视图参数含 size）+ 调度方式。',
        'inputSchema': _schema(_prerender_props(), ('plugin_name', 'route_path')),
        'handler': tool_create_prerender_task,
    },
    'update_prerender_task': {
        'description': '修改预渲染任务；只需传要改的字段，其余沿用当前任务值。',
        'inputSchema': _schema({'task_id': {'type': ['string', 'integer']}, **_prerender_props()}, ('task_id',)),
        'handler': tool_update_prerender_task,
    },
    'delete_prerender_task': {
        'description': '删除预渲染任务并清掉其成品缓存；需 confirm=true。',
        'inputSchema': _schema({'task_id': {'type': ['string', 'integer']},
                                'confirm': {'type': 'boolean'}}, ('task_id', 'confirm')),
        'handler': tool_delete_prerender_task,
    },
    'run_prerender_task': {
        'description': '立即执行一次指定预渲染任务并返回本次结果。',
        'inputSchema': _schema({'task_id': {'type': ['string', 'integer']}}, ('task_id',)),
        'handler': tool_run_prerender_task,
    },
    'clear_prerender_cache': {
        'description': '清空全部预渲染成品缓存（任务保留）；需 confirm=true。',
        'inputSchema': _schema({'confirm': {'type': 'boolean'}}, ('confirm',)),
        'handler': tool_clear_prerender_cache,
    },
    'preview_prerender_task': {
        'description': '查看预渲染任务最近一次成品缓存的元信息（JSON 任务附带文本预览）。',
        'inputSchema': _schema({'task_id': {'type': ['string', 'integer']}}, ('task_id',)),
        'handler': tool_preview_prerender_task,
    },
    # 插件与路由
    'admin_list_plugins': {
        'description': '后台视角列出全部插件（含停用、路由、配置状态），需要插件/用户分页权限。',
        'inputSchema': _schema(),
        'handler': tool_admin_list_plugins,
    },
    'reload_plugins': {
        'description': '重新扫描并热重载插件（需要插件分页权限）。',
        'inputSchema': _schema(),
        'handler': tool_reload_plugins,
    },
    'toggle_plugin': {
        'description': '启用或停用指定插件。',
        'inputSchema': _schema({'name': {'type': 'string'},
                                'enabled': {'type': 'boolean'}}, ('name', 'enabled')),
        'handler': tool_toggle_plugin,
    },
    'toggle_route': {
        'description': '启用或禁用指定插件路由。',
        'inputSchema': _schema({'path': {'type': 'string', 'description': '如 /github/view/summary'},
                                'enabled': {'type': 'boolean'}}, ('path', 'enabled')),
        'handler': tool_toggle_route,
    },
    'get_plugin_config': {
        'description': '读取插件默认配置、标签与当前覆盖项。',
        'inputSchema': _schema({'name': {'type': 'string'}}, ('name',)),
        'handler': tool_get_plugin_config,
    },
    'save_plugin_config': {
        'description': '保存插件配置覆盖；value 传 null 表示还原该项默认值。',
        'inputSchema': _schema({'name': {'type': 'string'}, 'key': {'type': 'string'},
                                'value': {'description': '任意 JSON 值，可为 null'}}, ('name', 'key', 'value')),
        'handler': tool_save_plugin_config,
    },
    'delete_plugin_config': {
        'description': '删除插件配置覆盖（还原默认）；需 confirm=true。',
        'inputSchema': _schema({'name': {'type': 'string'}, 'key': {'type': 'string'},
                                'confirm': {'type': 'boolean'}}, ('name', 'key', 'confirm')),
        'handler': tool_delete_plugin_config,
    },
    'test_route': {
        'description': ('插件路由测试（与后台「接口测试」同一实现）：mode=single/sequence/concurrent，'
                        'count 最多 200，concurrency 最多 50；返回每次请求状态码、耗时、大小与错误。'),
        'inputSchema': _schema({
            'path': {'type': 'string', 'description': '要测的本服务路由，如 /github/view/summary?size=hxl 的路径部分'},
            'params': {'type': 'object', 'additionalProperties': True},
            'mode': {'type': 'string', 'enum': ['single', 'sequence', 'concurrent']},
            'count': {'type': 'integer'},
            'concurrency': {'type': 'integer'},
        }, ('path',)),
        'handler': tool_test_route,
    },
    # 公告 / 设备 / 账号
    'list_announcements': {
        'description': '查看站内公告列表。',
        'inputSchema': _schema({'limit': {'type': 'integer'}, 'offset': {'type': 'integer'}}),
        'handler': tool_list_announcements,
    },
    'create_announcement': {
        'description': '新建站内公告；group_ids 为空数组表示全体可见。',
        'inputSchema': _schema({'title': {'type': 'string'}, 'content': {'type': 'string'},
                                'group_ids': {'type': 'array', 'items': {'type': 'integer'}}}, ('title',)),
        'handler': tool_create_announcement,
    },
    'delete_announcement': {
        'description': '删除站内公告；需 confirm=true。',
        'inputSchema': _schema({'announcement_id': {'type': ['string', 'integer']},
                                'confirm': {'type': 'boolean'}}, ('announcement_id', 'confirm')),
        'handler': tool_delete_announcement,
    },
    'list_device_signins': {
        'description': '查看待审批的设备签入列表。',
        'inputSchema': _schema(),
        'handler': tool_list_device_signins,
    },
    'decide_device_signin': {
        'description': '审批设备签入申请：action=approve 或 reject。',
        'inputSchema': _schema({'signin_id': {'type': ['string', 'integer']},
                                'action': {'type': 'string', 'enum': ['approve', 'reject']},
                                'note': {'type': 'string'}}, ('signin_id', 'action')),
        'handler': tool_decide_device_signin,
    },
    'list_admin_devices': {
        'description': '设备总览：每个账号的设备数量与上限。',
        'inputSchema': _schema(),
        'handler': tool_list_admin_devices,
    },
    'get_admin_device_account': {
        'description': '查看指定账号名下的设备列表。',
        'inputSchema': _schema({'account_id': {'type': ['string', 'integer']}}, ('account_id',)),
        'handler': tool_get_admin_device_account,
    },
    'set_device_enabled': {
        'description': '启用或停用指定设备。',
        'inputSchema': _schema({'device_id': {'type': ['string', 'integer']},
                                'enabled': {'type': 'boolean'}}, ('device_id', 'enabled')),
        'handler': tool_set_device_enabled,
    },
    'list_accounts': {
        'description': '查看账号列表；query 为后台列表筛选/分页参数对象。',
        'inputSchema': _schema({'query': {'type': 'object', 'additionalProperties': True}}),
        'handler': tool_list_accounts,
    },
    'list_groups': {
        'description': '查看用户组列表。',
        'inputSchema': _schema(),
        'handler': tool_list_groups,
    },
    # 观测 / 配置
    'get_status': {
        'description': '查看系统概览状态。',
        'inputSchema': _schema(),
        'handler': tool_get_status,
    },
    'get_statistics': {
        'description': '查看统计信息；query 可传时间范围等参数。',
        'inputSchema': _schema({'query': {'type': 'object', 'additionalProperties': True}}),
        'handler': tool_get_statistics,
    },
    'get_request_logs': {
        'description': '查看请求日志；query 可传分页与筛选参数。',
        'inputSchema': _schema({'query': {'type': 'object', 'additionalProperties': True}}),
        'handler': tool_get_request_logs,
    },
    'get_audit_logs': {
        'description': '查看操作审计日志；query 可传分页与筛选参数。',
        'inputSchema': _schema({'query': {'type': 'object', 'additionalProperties': True}}),
        'handler': tool_get_audit_logs,
    },
    'get_config': {
        'description': '读取后台设置项（敏感值按后台接口原样返回，仅管理组可调用）。',
        'inputSchema': _schema(),
        'handler': tool_get_config,
    },
    'get_cache': {
        'description': '读取渲染缓存概况。',
        'inputSchema': _schema(),
        'handler': tool_get_cache,
    },
    'clear_cache': {
        'description': '清空渲染缓存；需 confirm=true。',
        'inputSchema': _schema({'confirm': {'type': 'boolean'}}, ('confirm',)),
        'handler': tool_clear_cache,
    },
    'get_runtime': {
        'description': '查看服务运行时信息。',
        'inputSchema': _schema(),
        'handler': tool_get_runtime,
    },
    'export_config': {
        'description': '导出配置包 JSON（全局配置、插件配置覆盖、用户组限额/配额），用于迁移或备份。',
        'inputSchema': _schema(),
        'handler': tool_export_config,
    },
    'import_config': {
        'description': ('导入配置包；默认 dry_run=true 只预演差异不写库，'
                        '正式导入需 dry_run=false 且 confirm=true。'),
        'inputSchema': _schema({
            'package': {'type': 'object', 'description': 'export_config 导出的配置包', 'additionalProperties': True},
            'dry_run': {'type': 'boolean', 'description': '默认 true：只预演'},
            'confirm': {'type': 'boolean', 'description': '正式导入时必填 true'},
        }, ('package',)),
        'handler': tool_import_config,
    },
}