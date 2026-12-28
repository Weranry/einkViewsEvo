"""MCP 工具集：把现有的插件目录 / 渲染流水线 / 设备渲染项 / 预渲染任务薄封装成工具。

原则：
- 每个工具都按调用方账号（Bearer evkey 解析出的身份）做权限与归属校验，口径与
  设备取图（`modules/device/routes.py::_check_render_access`）和后台设备接口一致；
- 渲染、落图、任务写入全部复用原模块，不在 MCP 层另写一套逻辑；
- 参数校验失败一律抛 `ApiError` 子类（文案为中文成品文案），由路由层转成
  `isError: true` 的工具结果，而不是 JSON-RPC 协议错误。
"""
import asyncio
import base64
import json

from modules.errors.errors import (
    AccessDeniedError, NotFoundError, ParamError,
)
from modules.plugins.paths import plugin_dir
from modules.plugins.route_scan import scan_plugin_routes
from modules.prerender.params import (
    GROUP_PARAM_KEYS, RESERVED_QUERY_PARAMS, resolve_view_params,
)

# `list_plugins` 的说明里要提醒 agent 一次工具调用的完整链路
_WORKFLOW_HINT = (
    '推荐流程：list_plugins / list_views 查可用插件、视图、尺寸与参数 → '
    'render_preview 预览出图 → push_to_device 推送到设备（设备下次唤醒拉图时生效）。'
)


# ======================== 通用辅助 ========================

def _text(payload):
    """任意可 JSON 序列化对象 → MCP text content 列表"""
    return [{'type': 'text', 'text': json.dumps(payload, ensure_ascii=False)}]


def _parse_id(value, label):
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        raise ParamError(f'{label} 必须是正整数')
    if parsed <= 0:
        raise ParamError(f'{label} 必须是正整数')
    return parsed


def _req_str(args, name):
    value = args.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ParamError(f'缺少必填字符串参数: {name}')
    return value.strip()


def _bool_arg(args, name, default):
    value = args.get(name, default)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'yes', 'on')
    return bool(value)


def _size_dims(size, route):
    """标准尺寸以框架 SIZES 为准，插件自定义尺寸取路由声明的宽高"""
    from modules.generate_views.canvas_factory import SIZES
    if size in SIZES:
        return tuple(SIZES[size])
    dims = (route.get('size_dims') or {}).get(size)
    return tuple(dims) if dims else None


def _check_plugin_route(app, group_id, plugin, route_path=None, explicit_query=None):
    """与设备取图同口径的权限校验：插件启用 → 路由未禁用 → 用户组插件/路由/参数权限"""
    states = getattr(app.state, 'plugin_states', {}) or {}
    if states.get(plugin) is not True:
        raise AccessDeniedError(f'插件未启用或不存在: {plugin}')
    if route_path:
        disabled = getattr(app.state, 'disabled_routes', None) or set()
        if route_path in disabled:
            raise AccessDeniedError(f'路由已禁用: {route_path}')
    if group_id is None:
        return
    from modules.database.access import (
        check_group_param_access, check_user_plugin_access, check_user_route_access)
    if not check_user_plugin_access(group_id, plugin):
        raise AccessDeniedError(f'当前账号所在用户组无权访问插件: {plugin}')
    if route_path and not check_user_route_access(group_id, route_path):
        raise AccessDeniedError(f'当前账号所在用户组无权访问路由: {route_path}')
    for key in GROUP_PARAM_KEYS:
        value = (explicit_query or {}).get(key)
        if value not in (None, '') and not check_group_param_access(group_id, key):
            raise AccessDeniedError(f'当前账号所在用户组未开放参数: {key}')


def _collect_plugins(app, group_id, only=None, with_routes=True):
    """同步收集可见插件信息（放线程池里跑：要扫目录、导入视图模块、读配置）"""
    from modules.plugins.plugin_loader import (
        get_plugin_default_args, get_view_args_schema)
    states = getattr(app.state, 'plugin_states', {}) or {}
    meta_rows = (getattr(app.state, 'plugin_result', {}) or {}).get('plugins') or []
    meta = {row.get('name'): row for row in meta_rows if isinstance(row, dict)}
    out = []
    for name in sorted(states):
        if states.get(name) is not True:
            continue
        if only and name != only:
            continue
        if group_id is not None:
            from modules.database.access import check_user_plugin_access
            if not check_user_plugin_access(group_id, name):
                continue
        pdir = plugin_dir(name)
        info = meta.get(name) or {}
        item = {
            'plugin': name,
            'description': str(info.get('description') or ''),
            'version': str(info.get('version') or ''),
            'author': str(info.get('author') or ''),
        }
        if not with_routes:
            out.append(item)
            continue
        try:
            routes = scan_plugin_routes(name)
        except Exception:
            routes = []
        views, jsons = [], []
        for route in routes:
            if group_id is not None and route['kind'] in ('view', 'json'):
                from modules.database.access import check_user_route_access
                if not check_user_route_access(group_id, route['path']):
                    continue
            if route['kind'] == 'view':
                sizes = {}
                for size in route.get('sizes') or []:
                    dims = _size_dims(size, route)
                    sizes[size] = list(dims) if dims else None
                views.append({'kind': route['name'], 'route_path': route['path'],
                              'sizes': sizes})
            elif route['kind'] == 'json':
                jsons.append({'name': route['name'], 'route_path': route['path']})
        try:
            defaults = get_plugin_default_args(name, pdir) or {}
            param_names = [k for k in sorted(defaults) if k not in RESERVED_QUERY_PARAMS]
        except Exception:
            param_names = []
        try:
            schema = get_view_args_schema(name, pdir) or {}
        except Exception:
            schema = {}
        item.update({
            'views': views,
            'json_endpoints': jsons,
            'default_params': param_names,
            'view_args_schema': schema,
        })
        out.append(item)
    return out


def _account_id(ctx):
    if ctx['account_id'] is None:
        raise AccessDeniedError('当前访问密钥不对应任何账号，无法执行设备相关操作')
    return ctx['account_id']


async def _account_device(ctx, raw_id):
    """当前账号自有或被共享的设备；不存在/无权一律同一句 404 文案（不泄露存在性）"""
    from modules.device import store
    account_id = _account_id(ctx)
    device_id = _parse_id(raw_id, 'device_id')
    rows = await asyncio.to_thread(store.list_devices_owned_and_shared, account_id)
    row = next((r for r in rows if int(r.get('id') or 0) == device_id), None)
    if row is None:
        raise NotFoundError(f'设备不存在或无权访问: {device_id}')
    return dict(row)


def _device_summary(row, task_count=None):
    owner = int(row.get('owner') or 0) == 1
    out = {
        'device_id': int(row['id']),
        'name': str(row.get('name') or ''),
        'model': str(row.get('model') or ''),
        'width': int(row.get('width') or 0),
        'height': int(row.get('height') or 0),
        'palette': str(row.get('palette') or ''),
        'format': str(row.get('format') or ''),
        'firmware': str(row.get('firmware') or ''),
        'enabled': bool(int(row.get('enabled') or 0)),
        'owner': 'owned' if owner else 'shared',
        'carousel_mode': str(row.get('carousel_mode') or 'sequence'),
        'last_seen_at': str(row.get('last_seen_at') or ''),
        'last_status': str(row.get('last_status') or ''),
        'last_error': str(row.get('last_error') or ''),
        'battery_mv': int(row.get('battery_mv') or 0),
        'rssi': int(row.get('rssi') or 0),
        'wake_ms': int(row.get('wake_ms') or 0),
        'refresh_count': int(row.get('refresh_count') or 0),
    }
    if not owner:
        out['shared_by'] = str(row.get('shared_by_name') or '')
    if task_count is not None:
        out['task_count'] = task_count
    return out


def _task_summary(row):
    from modules.device.store import load_task_params
    return {
        'task_id': int(row['id']),
        'name': str(row.get('name') or ''),
        'plugin': str(row.get('plugin_name') or ''),
        'route_path': str(row.get('route_path') or ''),
        'kind': str(row.get('route_kind') or 'view'),
        'size': str(row.get('size') or ''),
        'params': load_task_params(row),
        'sort_order': int(row.get('sort_order') or 0),
        'enabled': bool(int(row.get('enabled') or 0)),
    }


# ======================== 插件目录 ========================

async def tool_list_plugins(ctx, args):
    plugins = await asyncio.to_thread(
        _collect_plugins, ctx['app'], ctx['group_id'], None, False)
    return _text({'plugins': plugins, 'hint': _WORKFLOW_HINT})


async def tool_list_views(ctx, args):
    only = args.get('plugin')
    only = only.strip() if isinstance(only, str) and only.strip() else None
    plugins = await asyncio.to_thread(
        _collect_plugins, ctx['app'], ctx['group_id'], only, True)
    return _text({
        'plugins': plugins,
        'postprocess_params': {
            'rotate': 'c=270° / cc=90° / h=180°',
            'invert': 't / f',
            'cmode': '调色板映射模式，取值由插件与运行库决定',
            'format': '输出格式（png/jpg/bmp/webp/tiff/gif 或数组格式）',
        },
        'hint': _WORKFLOW_HINT,
    })


# ======================== 渲染预览 ========================

async def tool_render_preview(ctx, args):
    app = ctx['app']
    group_id = ctx['group_id']
    plugin = _req_str(args, 'plugin')
    kind = _req_str(args, 'kind')
    size = _req_str(args, 'size')
    params = args.get('params') or {}
    if not isinstance(params, dict):
        raise ParamError('params 必须是对象')
    fmt_arg = args.get('format')

    query = {str(k): ('' if v is None else str(v)) for k, v in params.items() if v is not None}
    if isinstance(fmt_arg, str) and fmt_arg.strip():
        query['format'] = fmt_arg.strip().lower()
    query['size'] = size

    route_path = f'/{plugin}/view/{kind}'
    _check_plugin_route(app, group_id, plugin, route_path, query)
    pdir = plugin_dir(plugin)
    # 与视图路由 / 设备取图共用同一份参数解析（默认值合并、类型强转、枚举/范围校验）
    resolved = await asyncio.to_thread(resolve_view_params, plugin, pdir, size, query)
    img_format = resolved['fmt']

    from modules.generate_views.image_output import check_format_allowed, save_image
    check_format_allowed(img_format, group_id)
    from modules.generate_views.render_pipeline import render_view
    img = await render_view(
        app, plugin, kind, size, resolved, group_id,
        account_id=ctx['account_id'], log_label='MCP 渲染失败')
    response = await asyncio.to_thread(
        save_image, img, img_format, [plugin, kind, size], group_id=group_id)
    body = getattr(response, 'body', b'') or b''
    mime = (response.headers.get('content-type') or 'application/octet-stream') \
        .split(';')[0].strip() or 'application/octet-stream'
    width, height = getattr(img, 'size', (0, 0))
    meta = {
        'plugin': plugin, 'kind': kind, 'size': size, 'format': img_format,
        'mime': mime, 'bytes': len(body), 'width': width, 'height': height,
    }
    encoded = base64.b64encode(body).decode('ascii')
    if mime.startswith('image/'):
        return [
            {'type': 'image', 'data': encoded, 'mimeType': mime},
            {'type': 'text', 'text': json.dumps(meta, ensure_ascii=False)},
        ]
    # 数组格式等非图片字节：MCP 没有对应的内容类型，作为嵌入资源返回
    return [
        {'type': 'resource', 'resource': {
            'uri': f'einkviews://render/{plugin}/{kind}/{size}', 'mimeType': mime,
            'blob': encoded,
        }},
        {'type': 'text', 'text': json.dumps(meta, ensure_ascii=False)},
    ]


# ======================== 设备 ========================

async def tool_list_devices(ctx, args):
    from modules.device import store
    account_id = _account_id(ctx)
    rows = await asyncio.to_thread(store.list_devices_owned_and_shared, account_id)
    devices = []
    for row in rows:
        tasks = await asyncio.to_thread(store.list_device_tasks, row['id'])
        devices.append(_device_summary(dict(row), task_count=len(tasks)))
    return _text({'devices': devices})


async def tool_get_device_status(ctx, args):
    from modules.device import store
    row = await _account_device(ctx, args.get('device_id'))
    tasks = await asyncio.to_thread(store.list_device_tasks, row['id'])
    current = await asyncio.to_thread(store.current_device_task, row['id'])
    telemetry = await asyncio.to_thread(store.list_device_telemetry, row['id'], 10)
    return _text({
        'device': _device_summary(row, task_count=len(tasks)),
        'tasks': [_task_summary(t) for t in tasks],
        'current_task_id': int(current['id']) if current else None,
        'recent_telemetry': [{
            'battery_mv': int(t.get('battery_mv') or 0),
            'rssi': int(t.get('rssi') or 0),
            'wake_ms': int(t.get('wake_ms') or 0),
            'refresh_count': int(t.get('refresh_count') or 0),
            'firmware': str(t.get('firmware') or ''),
            'created_at': str(t.get('created_at') or ''),
        } for t in telemetry],
    })


async def tool_push_to_device(ctx, args):
    from modules.device import store
    from modules.generate_views.image_output import check_format_allowed
    app = ctx['app']
    group_id = ctx['group_id']
    device = await _account_device(ctx, args.get('device_id'))
    plugin = _req_str(args, 'plugin')
    kind = _req_str(args, 'kind')
    size = _req_str(args, 'size')
    params = args.get('params') or {}
    if not isinstance(params, dict):
        raise ParamError('params 必须是对象')
    route_path = f'/{plugin}/view/{kind}'

    # 1) 插件/路由存在、尺寸与设备屏幕匹配
    routes = await asyncio.to_thread(scan_plugin_routes, plugin)
    route = next((r for r in routes if r['path'] == route_path and r['kind'] == 'view'), None)
    if route is None:
        raise ParamError(f'视图不存在: {route_path}（先用 list_views 确认 kind 与 size）')
    if size not in (route.get('sizes') or []):
        raise ParamError(f'该视图不支持尺寸 {size}，可选: {", ".join(route.get("sizes") or [])}')
    dims = _size_dims(size, route)
    dev_w, dev_h = int(device.get('width') or 0), int(device.get('height') or 0)
    if dims and (dev_w, dev_h) != dims:
        raise ParamError(
            f'尺寸 {size}（{dims[0]}×{dims[1]}）与设备屏幕 {dev_w}×{dev_h} 不匹配')

    # 2) 权限与参数校验（与渲染时同一份 resolve_view_params）
    str_query = {str(k): ('' if v is None else str(v)) for k, v in params.items()
                 if v is not None}
    str_query['size'] = size
    _check_plugin_route(app, group_id, plugin, route_path, str_query)
    pdir = plugin_dir(plugin)
    await asyncio.to_thread(resolve_view_params, plugin, pdir, size, str_query)
    dev_format = str(device.get('format') or '').lower()
    if dev_format:
        check_format_allowed(dev_format, group_id)

    # 3) 写入渲染项：replace=True 替换整张列表并从头轮播；False 追加并立即指向新项
    business_params = {k: v for k, v in params.items() if k not in RESERVED_QUERY_PARAMS}
    replace = _bool_arg(args, 'replace', True)
    name = str(args.get('name') or '').strip()[:64] or f'{plugin} {kind}'
    existing = await asyncio.to_thread(store.list_device_tasks, device['id'])
    if replace:
        for row in existing:
            await asyncio.to_thread(store.delete_device_task, row['id'])
        sort_order = 1
    else:
        sort_order = max([int(r.get('sort_order') or 0) for r in existing] or [0]) + 1
    task_id = await asyncio.to_thread(
        store.create_device_task, device['id'], plugin, route_path, name,
        'view', size, business_params, '', sort_order, 1)
    task = await asyncio.to_thread(store.get_device_task, task_id)

    enabled_rows = await asyncio.to_thread(
        store.list_device_tasks, device['id'], True)
    index = next((i for i, r in enumerate(enabled_rows) if int(r['id']) == int(task_id)), 0)
    await asyncio.to_thread(store.update_device, device['id'], carousel_index=index)
    return _text({
        'success': True,
        'device_id': int(device['id']),
        'replaced': replace,
        'task': _task_summary(task),
        'note': '设备为拉取模型：下次唤醒取图时生效，服务端无法主动唤醒设备',
    })


# ======================== 预渲染任务 ========================

async def tool_list_prerender_tasks(ctx, args):
    from modules.prerender import store as prerender_store
    tasks = await asyncio.to_thread(prerender_store.list_tasks)
    fields = ('id', 'name', 'plugin_name', 'route_path', 'route_kind', 'size', 'enabled',
              'schedule_type', 'interval_seconds', 'daily_time', 'cron_expr',
              'cache_ttl_hours', 'next_run_at', 'last_run_at', 'last_status', 'last_error',
              'hit_count', 'run_count')
    return _text({'tasks': [{k: t.get(k) for k in fields} for t in tasks]})


async def tool_run_prerender_task(ctx, args):
    from modules.prerender import store as prerender_store
    from modules.prerender import scheduler
    task_id = _parse_id(args.get('task_id'), 'task_id')
    task = await asyncio.to_thread(prerender_store.get_task, task_id)
    if not task:
        raise NotFoundError(f'预渲染任务不存在: {task_id}')
    result = await scheduler.run_now(ctx['app'], task) or {}
    keep = ('id', 'last_status', 'last_error', 'last_run_at', 'next_run_at',
            'run_count', 'hit_count')
    return _text({'success': True, 'task_id': task_id,
                  'task': {k: result.get(k) for k in keep}})


# ======================== 工具注册表 ========================

_EMPTY_SCHEMA = {'type': 'object', 'properties': {}, 'additionalProperties': False}


def _schema(properties=None, required=()):
    return {
        'type': 'object',
        'properties': properties or {},
        'required': list(required),
        'additionalProperties': False,
    }


TOOLS = {
    'list_plugins': {
        'description': '列出当前账号可见的已启用插件（名称、描述、版本）。' + _WORKFLOW_HINT,
        'inputSchema': _EMPTY_SCHEMA,
        'handler': tool_list_plugins,
    },
    'list_views': {
        'description': ('列出当前账号可见插件的视图种类、可选尺寸（键 → 像素宽高）、'
                        'JSON 端点与参数 schema（default_params / view_args_schema）。'
                        '可传 plugin 只查单个插件。'),
        'inputSchema': _schema({
            'plugin': {'type': 'string', 'description': '可选，只看某个插件'},
        }),
        'handler': tool_list_views,
    },
    'render_preview': {
        'description': ('按插件/视图/尺寸/参数渲染一张预览图并返回图片内容与尺寸信息；'
                        'postprocess 参数（rotate/invert/cmode/format）也可放进 params。'
                        'render_preview 只出图不消耗设备计次额度、不写入设备任务。'),
        'inputSchema': _schema({
            'plugin': {'type': 'string', 'description': '插件名'},
            'kind': {'type': 'string', 'description': '视图种类，如 summary / detail'},
            'size': {'type': 'string', 'description': '尺寸键，如 hxl / h2xl'},
            'params': {'type': 'object', 'description': '业务参数（见 list_views 的 schema）',
                       'additionalProperties': True},
            'format': {'type': 'string', 'description': '可选，输出格式，默认 png/jpg 取决于配置'},
        }, ('plugin', 'kind', 'size')),
        'handler': tool_render_preview,
    },
    'list_devices': {
        'description': '列出当前账号自有与被共享的设备（尺寸、调色板、电量、在线状态、渲染项数量）',
        'inputSchema': _EMPTY_SCHEMA,
        'handler': tool_list_devices,
    },
    'get_device_status': {
        'description': '查看单台设备详情：基本信息、全部渲染项、当前轮播项与最近遥测',
        'inputSchema': _schema({
            'device_id': {'type': ['string', 'integer'], 'description': '设备 ID'},
        }, ('device_id',)),
        'handler': tool_get_device_status,
    },
    'push_to_device': {
        'description': ('给设备设置要显示的视图。replace=true（默认）会用这一张替换设备全部渲染项；'
                        'replace=false 追加为一项并立即让设备下次取图显示它。设备为拉取模型，'
                        '下次唤醒取图时生效，服务端无法主动唤醒设备。'),
        'inputSchema': _schema({
            'device_id': {'type': ['string', 'integer'], 'description': '设备 ID'},
            'plugin': {'type': 'string', 'description': '插件名'},
            'kind': {'type': 'string', 'description': '视图种类'},
            'size': {'type': 'string', 'description': '尺寸键，必须与设备屏幕宽高匹配'},
            'params': {'type': 'object', 'description': '业务参数',
                       'additionalProperties': True},
            'name': {'type': 'string', 'description': '可选，渲染项显示名'},
            'replace': {'type': 'boolean', 'description': '默认 true：替换该设备全部渲染项'},
        }, ('device_id', 'plugin', 'kind', 'size')),
        'handler': tool_push_to_device,
    },
    'list_prerender_tasks': {
        'description': '列出定时预渲染任务（调度、下次执行、最近状态、命中次数）',
        'inputSchema': _EMPTY_SCHEMA,
        'handler': tool_list_prerender_tasks,
    },
    'run_prerender_task': {
        'description': '立即执行一次指定预渲染任务并返回本次结果（成功/跳过/失败与耗时）',
        'inputSchema': _schema({
            'task_id': {'type': ['string', 'integer'], 'description': '预渲染任务 ID'},
        }, ('task_id',)),
        'handler': tool_run_prerender_task,
    },
}


# 日常管理工具（内容策略 / 预渲染 / 插件 / 公告 / 设备 / 观测 / 配置导出导入）
# 放在末尾合并，同名的 list_prerender_tasks / run_prerender_task 用带后台权限校验的版本覆盖。
from modules.mcp.admin_tools import ADMIN_TOOLS as _ADMIN_TOOLS  # noqa: E402

TOOLS.update(_ADMIN_TOOLS)


def tool_catalog():
    """tools/list 的返回项（剥掉 handler，只留协议字段）"""
    return [{'name': name, 'description': spec['description'],
             'inputSchema': spec['inputSchema']} for name, spec in TOOLS.items()]