"""内容策略的服务层：校验归一化、视图选项、参数合成、目标解析与访问复核。

策略路由（`/strategy/<用户名>/<策略编号>`）、个人中心管理接口与设备取图三处共用这一份，
保证「保存时校验的」「网页端 URL 渲染的」「设备上刷新的」是同一套规则。
"""
import asyncio
import secrets

from modules.errors.errors import AccessDeniedError, ParamError
from modules.plugins.paths import plugin_dir as resolve_plugin_dir
from modules.plugins.plugin_loader import get_view_args_schema
from modules.plugins.route_scan import scan_plugin_routes
from modules.plugins.size_fit import rotate_for_fit, route_fits, size_key_for
from modules.plugins.view_args import validate_view_args
from modules.prerender.params import (
    GROUP_PARAM_KEYS, RESERVED_QUERY_PARAMS, explicit_value, resolve_view_params)
from modules.policy import resolver

MAX_RULES = 48
MAX_DATES_PER_RULE = 64
MAX_DIMENSION = 4096
MAX_NAME_LEN = 64


# ======================== 基础小工具 ========================

def truthy(value):
    """JSON / 表单里的布尔值归一（与面板 JS 的 truthy 口径一致）"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value or '').strip().lower() in ('1', 't', 'true', 'on', 'yes')


def new_rule_id():
    return 'r_' + secrets.token_hex(3)


def _fmt_hhmm(minutes):
    return f'{minutes // 60:02d}:{minutes % 60:02d}'


def _int_dimension(value, key):
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ParamError('policy.err_size')
    if number <= 0 or number > MAX_DIMENSION:
        raise ParamError('policy.err_size')
    return number


# ======================== 校验与归一化 ========================

def normalize_defaults(raw):
    """策略公共参数的归一化：rotate / invert / cmode / format，未设置的一律存空串"""
    raw = raw if isinstance(raw, dict) else {}
    out = {}

    rotate = str(raw.get('rotate') or '').strip()
    if rotate not in ('', 'c', 'cc', 'h'):
        raise ParamError('api.err_rotate')
    out['rotate'] = rotate

    invert = raw.get('invert')
    if isinstance(invert, bool):
        invert = 't' if invert else 'f'
    invert = str(invert or '').strip().lower()
    if invert not in ('', 't', 'f'):
        raise ParamError('api.err_invert')
    out['invert'] = invert

    cmode = str(raw.get('cmode') or '').strip()
    if cmode:
        from modules.generate_views.palette_mapper import CMODE_ARG_VALUES
        if cmode not in CMODE_ARG_VALUES:
            raise ParamError('api.err_cmode', values=' / '.join(CMODE_ARG_VALUES))
    out['cmode'] = cmode

    fmt = str(raw.get('format') or raw.get('fmt') or '').strip().lower()
    if fmt:
        from modules.generate_views.image_output import supported_formats
        if fmt not in supported_formats():
            raise ParamError('policy.err_format')
    out['format'] = fmt
    return out


def normalize_timezone(value):
    tz = str(value or '').strip()
    if not tz:
        return ''
    try:
        offset = float(tz)
    except ValueError:
        offset = None
    if offset is not None:
        if offset < -12 or offset > 14:
            raise ParamError('policy.err_timezone')
        return tz
    if resolver.tzinfo_of(tz) is None:
        raise ParamError('policy.err_timezone')
    return tz


def normalize_view(view, width, height):
    """校验并归一化一个目标视图，返回 `{'plugin_name','route_path','size','params'}`。

    校验项：插件路由存在且为 view 类型 → 尺寸适配 (width, height)（本尺寸或对调尺寸）
    → rotate 按基础方向归一化（宽高对调时必须带 90°/270°）→ 业务参数按插件
    VIEW_ARGS_SCHEMA 强转校验。校验不过直接抛 ParamError，保存时就挡掉而不是等取图 500。
    """
    if not isinstance(view, dict):
        raise ParamError('policy.err_view')
    plugin_name = str(view.get('plugin_name') or '').strip()
    route_path = str(view.get('route_path') or '').strip()
    size = str(view.get('size') or '').strip()
    params = view.get('params') if isinstance(view.get('params'), dict) else {}
    if not plugin_name or not route_path:
        raise ParamError('policy.err_view')
    routes = scan_plugin_routes(plugin_name)
    route = next((r for r in routes if r.get('path') == route_path), None)
    if route is None or route.get('kind') != 'view' or not route.get('sizes'):
        raise ParamError('policy.err_view')
    fits = dict(route_fits(route, width, height))
    if not size:
        if len(fits) == 1:
            size = next(iter(fits))
        else:
            raise ParamError('policy.err_view_size')
    if size not in fits:
        raise ParamError('policy.err_view_size')
    base = fits[size]

    # rotate 归一化：宽高对调（base=90）必须落在 90°/270°（没传时默认 90°），
    # 宽高一致只允许不转 / 180°；传错直接报错而不是得到一张宽高对不上的图
    rotate = rotate_for_fit(params.get('rotate'), base)

    clean_params = {}
    for key, value in params.items():
        if key in RESERVED_QUERY_PARAMS or value is None or value == '':
            continue
        clean_params[key] = value
    if rotate:
        clean_params['rotate'] = rotate

    schema = get_view_args_schema(plugin_name, resolve_plugin_dir(plugin_name))
    # 只校验 schema 里声明且确实传了的业务参数；传进来的都是 JSON 原生类型，先转文本再强转
    probe = {k: v for k, v in clean_params.items() if k not in RESERVED_QUERY_PARAMS}
    validate_view_args(schema, probe, RESERVED_QUERY_PARAMS)
    return {'plugin_name': plugin_name, 'route_path': route_path,
            'size': size, 'params': clean_params}


def normalize_rule(raw, width, height, seen_ids):
    """校验并归一化一条规则；id 缺省或重复时重新生成"""
    if not isinstance(raw, dict):
        raise ParamError('policy.err_rule')
    day_type = str(raw.get('day_type') or resolver.DAY_TYPE_ALL).strip().lower()
    if day_type not in resolver.DAY_TYPES:
        raise ParamError('policy.err_rule_days')
    dates = []
    if day_type == resolver.DAY_TYPE_DATES:
        raw_dates = raw.get('dates')
        if not isinstance(raw_dates, (list, tuple)) or not raw_dates \
                or len(raw_dates) > MAX_DATES_PER_RULE:
            raise ParamError('policy.err_rule_days')
        for item in raw_dates:
            parsed = resolver.parse_date(str(item))
            if parsed is None:
                raise ParamError('policy.err_rule_days')
            iso = parsed.isoformat()
            if iso not in dates:
                dates.append(iso)
        if not dates:
            raise ParamError('policy.err_rule_days')
    start_min = resolver.parse_hhmm(str(raw.get('start') or '').strip())
    end_min = resolver.parse_hhmm(str(raw.get('end') or '').strip())
    if start_min is None or end_min is None or start_min == end_min:
        raise ParamError('policy.err_rule_time')
    view = normalize_view(raw.get('view'), width, height)
    rule_id = str(raw.get('id') or '').strip()[:32]
    if not rule_id or rule_id in seen_ids:
        rule_id = new_rule_id()
    seen_ids.add(rule_id)
    rule = {'id': rule_id, 'day_type': day_type,
            'start': _fmt_hhmm(start_min), 'end': _fmt_hhmm(end_min), 'view': view}
    if dates:
        rule['dates'] = sorted(dates)
    return rule


def normalize_policy_payload(body, existing=None):
    """策略新增 / 更新的入参归一化。

    更新时（`existing` 非空）未出现的键沿用原值；改动宽高会拿新尺寸重新校验已有规则
    与兜底视图，尺寸变小后不适配的旧规则会在这里报错让用户重选，而不是悄悄留着。
    """
    if not isinstance(body, dict):
        raise ParamError('msg.bad_json')
    base = existing or {}

    raw_w = body.get('width', base.get('width'))
    raw_h = body.get('height', base.get('height'))
    width = _int_dimension(raw_w if raw_w not in (None, '') else 0, 'width')
    height = _int_dimension(raw_h if raw_h not in (None, '') else 0, 'height')

    slug_raw = body.get('slug', base.get('slug'))
    slug = str(slug_raw or '').strip()
    if not slug or not resolver_slug_ok(slug):
        raise ParamError('policy.err_slug')

    name_raw = body.get('name', base.get('name', ''))
    name = str(name_raw or '').strip()[:MAX_NAME_LEN] or slug

    tz_raw = body.get('timezone', base.get('timezone', ''))
    timezone = normalize_timezone(tz_raw)

    if 'defaults' in body:
        defaults = normalize_defaults(body.get('defaults'))
    elif existing is not None:
        defaults = normalize_defaults(base.get('defaults'))
    else:
        defaults = normalize_defaults({})

    raw_rules = body.get('rules') if 'rules' in body else base.get('rules')
    if raw_rules is None:
        raw_rules = []
    if not isinstance(raw_rules, list):
        raise ParamError('policy.err_rule')
    if len(raw_rules) > MAX_RULES:
        raise ParamError('policy.err_rules_limit')
    seen_ids = set()
    rules = [normalize_rule(item, width, height, seen_ids) for item in raw_rules]

    if 'fallback' in body:
        raw_fallback = body.get('fallback')
    else:
        raw_fallback = base.get('fallback')
    fallback = None
    if isinstance(raw_fallback, dict) and (raw_fallback.get('plugin_name')
                                           or raw_fallback.get('route_path')):
        fallback = normalize_view(raw_fallback, width, height)
    elif raw_fallback not in (None, '') and not isinstance(raw_fallback, dict):
        raise ParamError('policy.err_view')

    if not rules and not fallback:
        raise ParamError('policy.err_empty')

    if 'enabled' in body:
        enabled = truthy(body.get('enabled'))
    else:
        enabled = bool(base.get('enabled', True)) if existing is not None else True

    return {'slug': slug, 'name': name, 'width': width, 'height': height,
            'timezone': timezone, 'defaults': defaults, 'rules': rules,
            'fallback': fallback, 'enabled': enabled}


def resolver_slug_ok(slug):
    from modules.policy.store import SLUG_RE
    return bool(SLUG_RE.match(slug))


def policy_summary(policy, owner_name=''):
    """策略行 → 接口回包（含可访问的聚合 URL）"""
    return {
        'id': policy['id'],
        'slug': policy.get('slug') or '',
        'name': policy.get('name') or '',
        'width': int(policy.get('width') or 0),
        'height': int(policy.get('height') or 0),
        'size_key': size_key_for(policy.get('width'), policy.get('height')),
        'timezone': policy.get('timezone') or '',
        'defaults': policy.get('defaults') or {},
        'rules': policy.get('rules') or [],
        'fallback': policy.get('fallback'),
        'enabled': bool(policy.get('enabled')),
        'url': f'/strategy/{owner_name}/{policy.get("slug") or ""}' if owner_name else '',
        'created_at': policy.get('created_at') or '',
        'updated_at': policy.get('updated_at') or '',
    }


# ======================== 视图选项（按屏幕尺寸筛选） ========================

async def build_view_options(app, group_id, width=0, height=0):
    """按屏幕宽高与用户组权限筛出可用的视图路由（设备渲染项与策略编辑器共用）。

    返回 `{'plugins': [...], 'matched_size': '', 'size_unsupported': bool}`；
    给定宽高时每项路由带 `fit_rotates`（0 = 直接落屏，90 = 渲染后转 90°），只保留
    本尺寸或宽高对调的视图；宽高为 0 时不做尺寸过滤（策略编辑器先选尺寸再查选项时用）。
    """
    width, height = int(width or 0), int(height or 0)
    filter_size = width > 0 and height > 0
    from modules.database.access import check_user_plugin_access, check_user_route_access
    plugins = (getattr(app.state, 'plugin_result', {}) or {}).get('plugins', [])
    items = []
    matched_size = ''
    for plugin in plugins:
        name = plugin.get('name')
        if not name:
            continue
        has_plugin_access = check_user_plugin_access(group_id, name)
        routes = []
        for route in await asyncio.to_thread(scan_plugin_routes, name):
            if route['kind'] != 'view' or not route['sizes']:
                continue
            if filter_size:
                fits = route_fits(route, width, height)
                if not fits:
                    continue
                exact = next((s for s, r in fits if r == 0), '')
                matched_size = matched_size or exact or fits[0][0]
                route = dict(route, sizes=[s for s, _ in fits],
                             fit_rotates={s: r for s, r in fits})
            if not has_plugin_access or not check_user_route_access(group_id, route['path']):
                continue
            routes.append(route)
        if not routes:
            continue
        schema = await asyncio.to_thread(get_view_args_schema, name, resolve_plugin_dir(name))
        items.append({'name': name, 'description': plugin.get('description', '') or '',
                      'schema': schema, 'routes': routes})
    return {'plugins': items, 'matched_size': matched_size,
            'size_unsupported': filter_size and not matched_size}


# ======================== 访问复核与参数合成 ========================

def ensure_render_access(app_state, group_id, plugin_name, route_path, explicit_params=()):
    """复核目标视图是否可以渲染：插件/路由启用状态 + 用户组插件/路由/参数权限。

    与设备取图的 `_check_render_access` 同口径（设备路径也调用这里）；判定异常
    不在本函数吞掉——上层（异常处理器）会按 500 处理，属于 fail-closed。
    """
    states = getattr(app_state, 'plugin_states', {}) or {}
    if states.get(plugin_name) is not True:
        raise AccessDeniedError('device.err_plugin_off', plugin=plugin_name)
    disabled_routes = getattr(app_state, 'disabled_routes', set()) or set()
    if route_path in disabled_routes:
        raise AccessDeniedError('device.err_route_off', route=route_path)
    if group_id is not None:
        from modules.database.access import (
            check_group_param_access, check_user_plugin_access, check_user_route_access)
        if not check_user_plugin_access(group_id, plugin_name):
            raise AccessDeniedError('api.err_no_plugin', plugin=plugin_name)
        if not check_user_route_access(group_id, route_path):
            raise AccessDeniedError('api.err_no_route', route=route_path)
        for key in explicit_params or ():
            if not check_group_param_access(group_id, key):
                raise AccessDeniedError('api.err_group_param', key=key)


def build_render_query(policy, view, overrides=None, format_override='', device_invert=False):
    """合成交给 `resolve_view_params` 的查询字典 + 需要复核用户组开关的显式参数。

    优先级（低 → 高）：
        视图参数（业务参数 + 旋转） < 策略默认参数（rotate/invert/cmode/format）
        < URL 覆写（只认 rotate/invert/cmode/format/fmt 这些保留参数）
        < 设备级输出设置（format 随调色板；device.invert 为真时强制反色）
    业务参数一律以策略里保存的为准，URL 传了也不认——否则一个聚合 URL 会被查询串
    拼出任意视图。
    """
    defaults = policy.get('defaults') or {}
    view_params = view.get('params') if isinstance(view.get('params'), dict) else {}
    overrides = overrides or {}
    query = {}
    explicit = []

    for key, value in view_params.items():
        if key in RESERVED_QUERY_PARAMS or value is None or value == '':
            continue
        query[key] = value
    for key in GROUP_PARAM_KEYS:
        value = view_params.get(key)
        if value not in (None, ''):
            query[key] = value
            if key not in explicit:
                explicit.append(key)

    for key in ('rotate', 'invert', 'cmode'):
        value = defaults.get(key)
        if value:
            query[key] = value

    for key in GROUP_PARAM_KEYS:
        value = explicit_value(overrides, key)
        if value:
            query[key] = str(value).strip()
            if key not in explicit:
                explicit.append(key)

    fmt = (explicit_value(overrides, 'format') or explicit_value(overrides, 'fmt')
           or defaults.get('format') or '')
    if format_override:
        fmt = format_override
    if fmt:
        query['format'] = str(fmt).lower()

    # 设备级反色：只在「开」的时候强制覆盖（关的时候沿用策略默认 / 插件默认，不把策略反色关掉）
    if device_invert:
        query['invert'] = 't'

    query['size'] = str(view.get('size') or '')
    return query, explicit


def resolve_target(policy, now=None, tz=None, overrides=None, format_override='',
                   device_invert=False):
    """解析策略在某一时刻的目标：命中视图 + 合成查询参数。

    返回 None 表示此刻没有任何可用视图（无命中规则且无兜底）；
    否则返回 `{'plugin_name','route_path','size','query','explicit','rule_id',
    'from_fallback','now_local','next_switch_at','view'}`。
    """
    resolved = resolver.resolve(policy, now=now, tz=tz)
    if resolved is None:
        return None
    view = resolved['view']
    plugin_name = str(view.get('plugin_name') or '')
    route_path = str(view.get('route_path') or '')
    size = str(view.get('size') or '')
    if not plugin_name or not route_path or not size:
        return None
    query, explicit = build_render_query(
        policy, view, overrides=overrides, format_override=format_override,
        device_invert=device_invert)
    return {
        'plugin_name': plugin_name,
        'route_path': route_path,
        'kind': 'view',
        'size': size,
        'query': query,
        'explicit': explicit,
        'view': view,
        'rule_id': resolved['rule_id'],
        'from_fallback': resolved['from_fallback'],
        'now_local': resolved['now_local'],
        'next_switch_at': resolved['next_switch_at'],
    }


def resolve_view_params_for_target(target):
    """目标 → `resolve_view_params` 的最终参数（含 size/rotate/invert/cmode/fmt）"""
    return resolve_view_params(
        target['plugin_name'], resolve_plugin_dir(target['plugin_name']),
        target['size'], target['query'])


def policy_for_device_task(task, device):
    """设备的策略渲染项 → 策略行。

    策略必须属于设备所属账号（共享设备取属主账号的策略）且处于启用状态；
    不满足一律按「当前不可用」拒绝，让设备与面板都看到明确失败而不是旧图。
    """
    from modules.policy import store
    policy = store.get_policy(task.get('policy_id'))
    if policy is None:
        raise ParamError('policy.err_unavailable')
    if int(device.get('account_id') or 0) != int(policy.get('account_id') or 0):
        raise ParamError('policy.err_unavailable')
    if not policy.get('enabled'):
        raise AccessDeniedError('policy.err_disabled')
    return policy