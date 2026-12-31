"""账号面「我的设备」接口：认领 / 列表 / 详情 / 更新 / 删除 / 渲染项管理。

与设备面契约（`modules/device/routes.py`，给 ESP 用、靠 `X-Device-Token` 鉴权）分开：
这里走登录态（`request.state.user`），两者共用 `modules/device/store.py` 这一份数据层
——名额、令牌、渲染项的口径只写一处，不会出现「设备端放行、账号端拒绝」的双份判定。

**本文件任何端点都不签发也不回传设备令牌**：明文令牌只在设备轮询 `/device/pair`
时出现一次，库里只存哈希（见 `store.hash_device_token`）。
"""
import asyncio
import json
import os

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

import config
from modules.admin.common import _body, _int_field, _parse_id
from modules.device import store
from modules.errors.errors import ParamError, error_response
from modules.i18n.registry import t_req
from modules.plugins.paths import plugin_dir as resolve_plugin_dir
from modules.plugins.route_scan import scan_plugin_routes
from modules.prerender.params import RESERVED_QUERY_PARAMS
from modules.utils.request_input import json_object

router = APIRouter()

# 屏幕尺寸上限：与设备面 `_dimension` 同一口径（脏值不该让渲染端算出天文数字的图）
_MAX_DIMENSION = 4096


# ======================== 通用 ========================

def _truthy(value):
    """宽松真值：前端发 JSON 布尔，也兼容 '0' / 'false' / 'no' 这类字符串写法"""
    if isinstance(value, str):
        return value.strip().lower() not in ('', '0', 'false', 'no')
    return bool(value)


def _not_found(request):
    return error_response(t_req(request, 'account.dev_not_found'), 404)


def _limits():
    """前端表单要用的取值区间与候选：间隔上下限、可选输出格式、可选调色板。

    全部从权威处现取（config / image_output / canvas_factory），不在前端另抄一份字面量
    ——注册表加一种格式而那边还在拒绝，是这类候选列表最典型的走偏方式。
    """
    from modules.generate_views.canvas_factory import (
        PALETTES, palette_specs_payload, sizes_payload)
    from modules.generate_views.array_formats import array_formats, format_for_palette
    palettes = sorted(PALETTES)
    return {
        'min_interval': int(getattr(config, 'DEVICE_MIN_SLEEP_SECONDS', 60)),
        # 0 = 不限：前端据此不设上限（间隔由用户自己定，1 分钟起）
        'max_interval': int(getattr(config, 'DEVICE_MAX_SLEEP_SECONDS', 0)),
        # 设备只走数组格式族（省设备端内存），且格式恒由调色板推导、不由用户手选：
        # `formats` 仍是数组族的全部名字，`palette_formats` 是「调色板 → 唯一格式」对照表，
        # `palette_colors` 给前端判断「哪些调色板属于降级」（颜色数不能超过上报值）。
        'formats': array_formats(),
        'palettes': palettes,
        'palette_formats': {p: format_for_palette(p) for p in palettes},
        'palette_colors': {p: len(PALETTES[p]) // 3 for p in palettes},
        # 调色板目录（颜色 / 数组格式 / 显示降级色）：前端色块与无设备体验共用，和 PALETTES 同源
        'palette_specs': palette_specs_payload(),
        # 标准屏幕尺寸：无设备体验的虚拟屏幕用它做尺寸预设（真实设备只用上报的宽高，不读这项）
        'sizes': sizes_payload(),
    }


# ======================== 守卫 ========================

async def _ctx(request):
    """取当前登录账号；未登录返回 `(None, 401 响应)`"""
    user = getattr(request.state, 'user', None)
    if not user:
        return None, error_response(t_req(request, 'msg.need_login'), 401)
    return user, None


async def _owned_device(request, device_id):
    """取当前账号**自有**的设备；不存在或不属于本人**一律 404**（不泄露存在性）。

    「自有」与「可编辑」是两条不同口径：共享进来的设备可以编辑，但只有属主能删除设备、
    解除共享，因此两个守卫分开（见 `_editable_device`）。
    """
    user, err = await _ctx(request)
    if err:
        return None, None, err
    did = _parse_id(device_id)
    device = await asyncio.to_thread(store.get_device, did) if did else None
    if not device or device.get('account_id') != user['id'] or int(device.get('locked') or 0):
        return None, None, _not_found(request)
    row = dict(device)
    row['owner'] = 1
    return user, row, None


async def _editable_device(request, device_id):
    """取当前账号**可编辑**的设备：本人所有，或被共享给本人；两者都不是一律 404。

    共享进来的行补上 `owner=0` 与 `shared_by_id` / `shared_by_name`，详情据此显示
    「由 XX 共享」——共享关系只在设备详情里出现，卡片上不展示。
    """
    user, err = await _ctx(request)
    if err:
        return None, None, err
    did = _parse_id(device_id)
    device = await asyncio.to_thread(store.get_device, did) if did else None
    if not device or int(device.get('locked') or 0):
        return None, None, _not_found(request)
    row = dict(device)
    if device.get('account_id') == user['id']:
        row['owner'] = 1
        return user, row, None
    if await asyncio.to_thread(store.is_device_shared_with, device['id'], user['id']):
        row['owner'] = 0
        row['shared_by_id'] = device.get('account_id')
        row['shared_by_name'] = await asyncio.to_thread(
            store.get_device_owner_name, device['id'])
        return user, row, None
    return None, None, _not_found(request)


async def _editable_task(request, task_id):
    """取当前账号**可编辑**的渲染项，返回 `(user, task, device, err)`（口径同 `_editable_device`）"""
    user, err = await _ctx(request)
    if err:
        return None, None, None, err
    tid = _parse_id(task_id)
    task = await asyncio.to_thread(store.get_device_task, tid) if tid else None
    device = await asyncio.to_thread(store.get_device, task.get('device_id')) if task else None
    if not device or int(device.get('locked') or 0):
        return None, None, None, _not_found(request)
    if device.get('account_id') != user['id']:
        if not await asyncio.to_thread(store.is_device_shared_with, device['id'], user['id']):
            return None, None, None, _not_found(request)
    return user, task, device, None


# ======================== 序列化 ========================

def _device_dims(device):
    return int(device.get('width') or 0), int(device.get('height') or 0)


def _device_size_key(device):
    """设备上报宽高 → 框架标准尺寸键；非标准尺寸返回 ''。

    自定义尺寸的键只对具体路由有意义（同一块屏可能被不同插件用不同键实现），
    由 `_route_fits` 在路由上匹配，不在这里按设备推导——否则每台自定义尺寸
    设备都要先扫一遍全部插件的视图。
    """
    from modules.plugins.size_fit import size_key_for
    width, height = _device_dims(device)
    return size_key_for(width, height)


def _route_fits(route, width, height):
    """这条路由能挂到该设备上的尺寸 → `[(尺寸键, 基础旋转角)]`，空列表 = 一个都不匹配。

    匹配规则只在 `modules.plugins.size_fit` 写一份（设备渲染项与内容策略共用）。
    """
    from modules.plugins.size_fit import route_fits
    return route_fits(route, width, height)


def _rotate_for_fit(value, base):
    """基础旋转角 + 是否翻转 → 规范化 rotate 参数；非法组合抛 ParamError（规则同 size_fit）"""
    from modules.plugins.size_fit import rotate_for_fit
    return rotate_for_fit(value, base)


def _device_summary(device, task_count=0):
    from modules.device.schedule import compute_next_refresh_at
    return {
        'id': device['id'],
        'name': device.get('name') or '',
        'model': device.get('model') or '',
        'firmware': device.get('firmware') or '',
        'hw_uid': device.get('hw_uid') or '',
        'width': int(device.get('width') or 0),
        'height': int(device.get('height') or 0),
        # 标准尺寸键；自定义尺寸的键只对具体路由有意义，由 device-options 按路由匹配后下发
        'size_key': _device_size_key(device),
        'palette': device.get('palette') or 'bw',
        'palette_override': device.get('palette_override') or '',
        'format': device.get('format') or 'array',
        'invert': bool(device.get('invert')),
        'enabled': bool(device.get('enabled')),
        'schedule_type': device.get('schedule_type') or 'interval',
        'interval_seconds': int(device.get('interval_seconds') or 0),
        'daily_times': device.get('daily_times') or '',
        'cron_expr': device.get('cron_expr') or '',
        'timezone': device.get('timezone') or '',
        # 轮播切换方式：sequence = 按顺序，random = 每次随机
        'carousel_mode': device.get('carousel_mode') or 'sequence',
        'last_seen_at': device.get('last_seen_at'),
        # 下次回连时刻（估算）：上次回连 + 当次下发的睡眠秒数；从未上线为空串
        'next_refresh_at': compute_next_refresh_at(device),
        'last_status': device.get('last_status') or '',
        'last_error': device.get('last_error') or '',
        # 最近一次遥测快照（0 = 设备还没上报过，不是真实读数）
        'battery_mv': int(device.get('battery_mv') or 0),
        'rssi': int(device.get('rssi') or 0),
        'wake_ms': int(device.get('wake_ms') or 0),
        'refresh_count': int(device.get('refresh_count') or 0),
        # 已认领但设备还没来换过令牌：面板据此显示「等待设备上线」
        'paired': bool(device.get('token_hash')),
        'task_count': int(task_count or 0),
        # 设备屏幕缩略图版本：取最近成功图 ETag 的前 16 位（图一变版本就变，卡片据此换 `?v=` 防缓存）；
        # 空串 = 设备还没成功取过图，卡片显示占位框不发请求
        'thumb_version': str(device.get('last_image_etag') or '').strip('"')[:16],
        # 共享：owner=False 表示这台是别人共享进来的，shared_by_name 即共享者名。
        # 只在设备详情里展示，卡片上不显示（列表接口照样带出来，由前端决定用不用）。
        'owner': True if device.get('owner') is None else bool(device.get('owner')),
        'shared_by_id': device.get('shared_by_id'),
        'shared_by_name': device.get('shared_by_name') or '',
    }


def _task_summary(task, device=None):
    return {
        'id': task['id'],
        'name': task.get('name') or '',
        'plugin_name': task.get('plugin_name') or '',
        'route_path': task.get('route_path') or '',
        'route_kind': task.get('route_kind') or 'view',
        'size': task.get('size') or '',
        # 策略渲染项（route_kind='policy'）指向的 policies.id；普通视图渲染项为 0
        'policy_id': int(task.get('policy_id') or 0),
        'params': store.load_task_params(task),
        'enabled': bool(task.get('enabled')),
        'sort_order': int(task.get('sort_order') or 0),
    }


async def _detail_payload(device):
    """设备详情的统一回包：摘要 + 渲染项 + 表单区间；属主再附上「共享给了谁」。

    `shares` 只对属主出现——被共享方不需要（也无权）知道这台还共享给了哪些人。
    """
    tasks = await asyncio.to_thread(store.list_device_tasks, device['id'])
    detail = _device_summary(device, len(tasks))
    detail['tasks'] = [_task_summary(task, device) for task in tasks]
    # 最近 20 条遥测（新的在前）：详情弹窗按 5 条一页翻，其余不占版面
    detail['telemetry'] = await asyncio.to_thread(store.list_device_telemetry, device['id'], 20)
    detail['limits'] = _limits()
    if detail['owner']:
        detail['shares'] = await asyncio.to_thread(store.list_shares_for_device, device['id'])
    return detail


# ======================== 渲染项校验 ========================

def _size_error(request, device):
    return error_response(t_req(
        request, 'account.dev_size_unsupported',
        w=int(device.get('width') or 0), h=int(device.get('height') or 0)), 400)


async def _validate_task(request, user, device, plugin_name, route_path, params, size=''):
    """渲染项写入前的三重校验：插件可达 → 路由与尺寸可用 → 参数符合插件 schema。

    尺寸由请求体显式给出（`size`），但只接受两类：与设备宽高一致的尺寸，以及与设备宽高
    对调的尺寸（渲染后转 90° 落进设备坐标系）。一台 400×300 的设备因此既能挂 h2xl 也能
    挂 v2xl，不再要求设备上报成 300×400。

    返回 `(尺寸键, 错误响应)`：校验通过时错误为 None。`rotate` 也在这里归一化——
    「基础方向 + 是否翻转 180°」只允许两种合法结果，传错会得到宽高对不上的图。

    偏「让用户当场改对」：取图路径（`/device/image`）每次都会再复核一遍插件与路由权限，
    所以这里漏了也不会越权，但会让用户在设备上看到一张模糊的 404 而不是一条明确的 400。
    """
    if not plugin_name or not route_path:
        return '', error_response(t_req(request, 'account.dev_task_incomplete'), 400)
    if not isinstance(params, dict):
        params = {}
    width, height = _device_dims(device)
    if width <= 0 or height <= 0:
        return '', _size_error(request, device)
    from modules.database.access import check_user_plugin_access, check_user_route_access
    group_id = user.get('group_id')
    if not check_user_plugin_access(group_id, plugin_name):
        return '', error_response(t_req(request, 'account.dev_task_no_perm'), 403)
    routes = await asyncio.to_thread(scan_plugin_routes, plugin_name)
    route = next((r for r in routes if r['path'] == route_path), None)
    if route is None or route['kind'] != 'view' or not route['sizes']:
        return '', error_response(t_req(request, 'account.dev_task_bad_route'), 400)
    fits = dict(_route_fits(route, width, height))
    if not fits:
        return '', _size_error(request, device)
    chosen = str(size or '').strip()
    if chosen:
        if chosen not in fits:
            return '', error_response(t_req(request, 'account.dev_task_bad_route'), 400)
    elif len(fits) == 1:
        # 旧客户端不传 size：只有唯一候选时才允许沿用，多候选必须明确选一个
        chosen = next(iter(fits))
    else:
        return '', error_response(t_req(request, 'account.dev_task_pick_view'), 400)
    base = fits[chosen]
    try:
        rotate = _rotate_for_fit((params or {}).get('rotate'), base)
    except ParamError as exc:
        return '', error_response(str(exc), 400)
    if rotate:
        params['rotate'] = rotate
    else:
        params.pop('rotate', None)
    if not check_user_route_access(group_id, route_path):
        return '', error_response(t_req(request, 'account.dev_task_no_perm'), 403)
    from modules.plugins.plugin_loader import get_view_args_schema
    from modules.plugins.view_args import validate_view_args
    schema = await asyncio.to_thread(get_view_args_schema, plugin_name, resolve_plugin_dir(plugin_name))
    try:
        validate_view_args(schema, params or {}, RESERVED_QUERY_PARAMS)
    except ParamError as exc:
        return '', error_response(str(exc), 400)
    return chosen, None


# ======================== 端点 ========================

@router.get('/api/my/devices')
async def my_devices(request: Request):
    """我的设备列表 = 自有的 ∪ 别人共享给我的（含每台的渲染项数量与「已认领待上线」计数）。

    `current`（已用名额）与 `pending_claim` **只统计自有的**：共享进来的设备不占接收方
    名额，也不该让接收方看到属主那台的「等待上线」提示。
    """
    user, err = await _ctx(request)
    if err:
        return err
    devices = await asyncio.to_thread(store.list_devices_owned_and_shared, user['id'])
    items = []
    current = 0
    pending_claim = 0
    for device in devices:
        tasks = await asyncio.to_thread(store.list_device_tasks, device['id'])
        summary = _device_summary(device, len(tasks))
        if summary['owner']:
            current += 1
            if not summary['paired']:
                pending_claim += 1
        items.append(summary)
    max_devices = await asyncio.to_thread(store.group_max_devices, user.get('group_id'))
    return JSONResponse({
        'devices': items,
        'current': current,
        'max': max_devices,
        'pending_claim': pending_claim,
    })


@router.post('/api/my/devices/claim')
async def claim_device(request: Request):
    """输入设备屏上的 8 位配对码完成认领。

    **只绑定归属，不签发令牌**：设备下次轮询 `/device/pair` 时才拿到明文令牌（只出现一次）。
    因此认领成功后设备仍显示「等待设备上线」，直到它回来换令牌。
    """
    user, err = await _ctx(request)
    if err:
        return err
    from modules.utils.rate_limiter import check_scoped
    # 8 位码的空间不算小，但接口未鉴权就能探测账号归属，限流不能省；
    # 批量录入设备时允许连续认领，额度按账号单独配置
    claim_limit = int(getattr(config, 'DEVICE_CLAIM_RATE_PER_MINUTE', 60) or 0)
    allowed, _ = await check_scoped(f'claim:{user["id"]}', claim_limit, 60)
    if not allowed:
        return error_response(t_req(request, 'account.dev_claim_rate_limited'), 429)

    body = await _body(request)
    code = str((body or {}).get('pair_code') or '') if isinstance(body, dict) else ''
    bad = t_req(request, 'account.dev_claim_bad')
    pairing = await asyncio.to_thread(store.get_pending_pairing_by_code, code)
    if not pairing:
        return error_response(bad, 400)
    if store.is_pairing_expired(pairing):
        await asyncio.to_thread(store.set_pairing_status, pairing['id'], 'expired')
        # 与「码不存在」同一句：不泄露「码存在但过期」
        return error_response(bad, 400)

    owner = pairing.get('account_id')
    if owner:
        if owner != user['id']:
            return error_response(t_req(request, 'account.dev_claim_taken'), 409)
        # 同一账号重复提交同一码：幂等返回成功，不重复占用名额
        return JSONResponse({'success': True, 'device_id': pairing.get('device_id'),
                             'message': t_req(request, 'account.dev_claim_ok')})

    hw_uid = str(pairing.get('hw_uid') or '')
    payload = json_object(pairing.get('payload_json'))

    # 关闭「自动加入」时转人工审批：只落一条待审记录，不绑定、也不占名额——
    # 名额在管理员批准、真正绑定的那一刻再复核（期间上限可能被调小）。
    import config as cfg
    if getattr(cfg, 'DEVICE_APPROVAL_REQUIRED', False):
        await asyncio.to_thread(store.create_signin, user['id'], hw_uid, pairing['id'], payload)
        return JSONResponse({'success': True, 'pending': True,
                             'message': t_req(request, 'account.dev_claim_pending')})

    denied = await asyncio.to_thread(store.device_quota_error, user['id'], hw_uid)
    if denied:
        # 名额已满：store 回的是取词键，文案按请求语言在这儿拼（与 /device/pair、管理端审批同一组键）
        return error_response(t_req(request, denied[0], **denied[1]), 400)

    device_id = await asyncio.to_thread(store.bind_device_to_account, hw_uid, user['id'], payload)
    written = await asyncio.to_thread(
        store.attach_pairing_account, pairing['id'], user['id'], device_id)
    # 写后回读复核归属：两次认领撞在一起时条件写会落空，落空就得回报冲突而不是假装成功
    fresh = await asyncio.to_thread(store.get_device, device_id)
    if not written or not fresh or fresh.get('account_id') != user['id']:
        return error_response(t_req(request, 'account.dev_claim_taken'), 409)
    # 同一台设备的旧码一并作废：否则旧码还能被别的账号认领，把归属改走
    await asyncio.to_thread(store.cancel_other_pairings, hw_uid, pairing['id'])
    return JSONResponse({'success': True, 'device_id': device_id,
                         'message': t_req(request, 'account.dev_claim_ok')})


@router.get('/api/my/device-options')
async def my_device_options(request: Request):
    """渲染项表单的可选项：插件 → 视图路由 → 参数 schema，外加取值区间。

    传 `device_id` 时按该设备上报的宽高过滤：本尺寸与宽高对调的尺寸都保留，
    每项尺寸带上 `fit_rotates`（0 = 直接落屏，90 = 渲染后转 90°），前端据此让用户选横竖。
    """
    device_id = (request.query_params.get('device_id') or '').strip()
    device = None
    if device_id:
        user, device, err = await _editable_device(request, device_id)
        if err:
            return err
    else:
        user, err = await _ctx(request)
        if err:
            return err
    size_key = _device_size_key(device) if device else ''
    width, height = _device_dims(device) if device else (0, 0)
    if device is not None and (width <= 0 or height <= 0):
        # 没上报过屏幕参数：无法匹配任何视图，直接回空清单让前端给出提示
        return JSONResponse({
            'plugins': [], 'limits': _limits(), 'device_size': '',
            'device_width': int(device.get('width') or 0),
            'device_height': int(device.get('height') or 0),
            'size_unsupported': True,
        })

    # 无设备体验（个人中心虚拟设备）：没有 device_id，但前端会传自定义屏幕的宽高，
    # 走同一套尺寸过滤与回包口径，设置弹窗里的渲染项选择与真实设备完全一致
    if device is None:
        width = max(0, min(_int_field(request.query_params, 'width', 0), _MAX_DIMENSION))
        height = max(0, min(_int_field(request.query_params, 'height', 0), _MAX_DIMENSION))
        if width > 0 and height > 0:
            from modules.plugins.size_fit import size_key_for
            size_key = size_key_for(width, height)
        else:
            width = height = 0

    group_id = user.get('group_id')
    from modules.policy import service as policy_service
    # 视图选项（按屏幕宽高 + 用户组权限过滤）与内容策略编辑器共用 `build_view_options`
    options = await policy_service.build_view_options(request.app, group_id, width, height)
    payload = {'plugins': options['plugins'], 'limits': _limits(),
               'device_size': size_key or options['matched_size']}
    if device is not None or (width > 0 and height > 0):
        payload['device_width'] = int(width)
        payload['device_height'] = int(height)
        # 没有任何路由实现这个像素尺寸时才提示「不支持」；只是没权限不算
        payload['size_unsupported'] = options['size_unsupported']
    return JSONResponse(payload)


@router.get('/api/my/devices/{device_id}')
async def get_my_device(device_id: str, request: Request):
    """设备详情（含全部渲染项与表单取值区间）；被共享的设备同样能看"""
    user, device, err = await _editable_device(request, device_id)
    if err:
        return err
    return JSONResponse(await _detail_payload(device))


def _if_none_match(request, etag):
    """If-None-Match 弱校验（与设备面 `_etag_matches` 同口径，这里独立一份免得跨面依赖）"""
    header = (request.headers.get('If-None-Match') or '').strip()
    if not header or not etag:
        return False
    if header == '*':
        return True
    for item in header.split(','):
        candidate = item.strip()
        if candidate.startswith('W/'):
            candidate = candidate[2:].strip()
        if candidate == etag:
            return True
    return False


@router.get('/api/my/devices/{device_id}/thumb')
async def get_my_device_thumb(device_id: str, request: Request):
    """设备屏幕缩略图（最近一张成功图缩小后的 WebP），给设备卡片展示「屏幕现在显示什么」。

    权限同设备详情（属主与被共享者都能看）。版本号取最近成功图 ETag 前 16 位：
    缩略图文件缺失时从 `last_image_path` 懒生成一次（老设备补图）；一次图都没出过 → 404。
    """
    user, device, err = await _editable_device(request, device_id)
    if err:
        return err
    version = str(device.get('last_image_etag') or '').strip('"')[:16]
    if not version:
        return error_response(t_req(request, 'account.dev_thumb_none'), 404)
    etag = '"t-' + version + '"'
    headers = {
        'ETag': etag,
        'Cache-Control': 'private, max-age=300, must-revalidate',
    }
    if _if_none_match(request, etag):
        return Response(status_code=304, headers=headers)
    from modules.device import thumbs
    data = await asyncio.to_thread(thumbs.read_thumb, device['id'], device.get('account_id'))
    if data is None:
        path = str(device.get('last_image_path') or '')
        if path and await asyncio.to_thread(os.path.isfile, path):
            try:
                with open(path, 'rb') as fh:
                    body = await asyncio.to_thread(fh.read)
            except OSError as exc:
                from modules.utils import plog
                plog.exception(f'设备缩略图懒生成读取最近图片失败: {exc}')
                body = b''
            if body:
                data = await asyncio.to_thread(thumbs.make_thumb_bytes, body) or None
                if data:
                    await asyncio.to_thread(
                        thumbs.write_thumb, device['id'], body, device.get('account_id'))
    if not data:
        return error_response(t_req(request, 'account.dev_thumb_none'), 404)
    return Response(content=data, media_type='image/webp', headers=headers)


def _apply_schedule(request, body, fields):
    """排期字段写入：三种模式各按既有解析器校验，非法返回错误响应，合法返回 None。

    间隔钳到 `DEVICE_MIN/MAX_SLEEP_SECONDS`（上限 0 = 不限，只校验下限），每日时刻走
    `normalize_daily_times`，cron 走 `normalize_cron`——三个解析器就是取图链路用的同一份，
    落库的写法必然一致。
    """
    if 'schedule_type' not in body:
        return None
    kind = str(body.get('schedule_type') or '').lower()
    invalid = error_response(t_req(request, 'account.dev_sched_invalid'), 400)
    if kind == 'interval':
        seconds = _int_field(body, 'interval_seconds', 0)
        low = int(getattr(config, 'DEVICE_MIN_SLEEP_SECONDS', 60))
        high = int(getattr(config, 'DEVICE_MAX_SLEEP_SECONDS', 0))
        if seconds < low or (high > 0 and seconds > high):
            return invalid
        fields.update(schedule_type='interval', interval_seconds=seconds)
        return None
    if kind == 'daily':
        from modules.prerender.scheduler import normalize_daily_times
        value = normalize_daily_times(body.get('daily_times'))
        if not value:
            return invalid
        fields.update(schedule_type='daily', daily_times=value)
        return None
    if kind == 'cron':
        from modules.prerender.scheduler import normalize_cron
        value = normalize_cron(body.get('cron_expr'))
        if not value:
            return invalid
        fields.update(schedule_type='cron', cron_expr=value)
        return None
    return invalid


@router.put('/api/my/devices/{device_id}')
async def update_my_device(device_id: str, request: Request):
    """更新设备：基础信息 + 刷新策略（排期三分支）；共享进来的设备也能改，但不改归属"""
    user, device, err = await _editable_device(request, device_id)
    if err:
        return err
    body = await _body(request)
    if not isinstance(body, dict):
        return error_response(t_req(request, 'msg.bad_json'), 400)

    fields = {}
    for key in ('name', 'model'):
        if key in body:
            fields[key] = str(body.get(key) or '')[:64]
    if 'timezone' in body:
        fields['timezone'] = str(body.get('timezone') or '')[:64]
    if 'width' in body:
        fields['width'] = max(0, min(_int_field(body, 'width', 0), _MAX_DIMENSION))
    if 'height' in body:
        fields['height'] = max(0, min(_int_field(body, 'height', 0), _MAX_DIMENSION))
    if 'enabled' in body:
        fields['enabled'] = 1 if _truthy(body.get('enabled')) else 0
    # 设备级反色：整机输出统一反转，取图时由 _task_query 强制注入（覆盖插件默认值）
    if 'invert' in body:
        fields['invert'] = 1 if _truthy(body.get('invert')) else 0
    # 轮播切换方式：单图（只启用一项）时也允许写，存下来不影响取图，下次切回轮播还能沿用
    if 'carousel_mode' in body:
        mode = str(body.get('carousel_mode') or '').strip().lower()
        if mode not in ('sequence', 'random'):
            return error_response(t_req(request, 'account.dev_bad_value', name=mode), 400)
        fields['carousel_mode'] = mode
    # 颜色能力由设备上报，用户只能「降级」：palette_override 留空 = 跟随上报值。
    # 兼容老调用方把降级意图写在 palette 里（此前该字段可直写），统一落到 override 列。
    grade = body.get('palette_override', body.get('palette', None))
    if grade is not None:
        value = str(grade or '').strip()
        limits = _limits()
        if value and value not in limits['palettes']:
            return error_response(t_req(request, 'account.dev_bad_value', name=value), 400)
        reported = str(device.get('palette') or '')
        colors = limits['palette_colors']
        if value and reported in colors and colors[value] > colors[reported]:
            return error_response(t_req(request, 'account.dev_palette_grade'), 400)
        fields['palette_override'] = value

    invalid = _apply_schedule(request, body, fields)
    if invalid is not None:
        return invalid

    if fields:
        await asyncio.to_thread(store.update_device, device['id'], **fields)
    fresh = await asyncio.to_thread(store.get_device, device['id'])
    dirty = dict(fresh)
    dirty['owner'] = device.get('owner')
    dirty['shared_by_id'] = device.get('shared_by_id')
    dirty['shared_by_name'] = device.get('shared_by_name')
    return JSONResponse({'success': True, 'device': await _detail_payload(dirty)})


@router.delete('/api/my/devices/{device_id}')
async def delete_my_device(device_id: str, request: Request):
    """解绑并删除设备（渲染项随外键级联清掉，旧令牌立即失效）。

    只有**属主**能删：被共享者可以改设置与渲染项，但删设备等于动别人的资产。
    删掉一台未锁定设备后，store 会按添加时间解锁一台被锁定的设备。
    """
    user, device, err = await _owned_device(request, device_id)
    if err:
        return err
    await asyncio.to_thread(store.delete_device, device['id'])
    return JSONResponse({'success': True, 'message': t_req(request, 'account.dev_unbound')})


@router.post('/api/my/devices/{device_id}/shares')
async def share_my_device(device_id: str, request: Request):
    """把设备共享给对方账号（**仅属主**）：body 传 `account_id` 或 `account_name`。

    只能共享给已存在且启用的账号；不能共享给自己（自己是属主时根本没意义）。
    共享后对方即可在「我的设备」里看到这台、共同编辑设置与渲染项，但不能删除。
    """
    user, device, err = await _owned_device(request, device_id)
    if err:
        return err
    body = await _body(request)
    if not isinstance(body, dict):
        return error_response(t_req(request, 'msg.bad_json'), 400)
    from modules.database.accounts import get_account_by_name, get_account_row
    target = None
    raw_id = body.get('account_id')
    if raw_id not in (None, ''):
        tid = _parse_id(raw_id)
        target = await asyncio.to_thread(get_account_row, tid) if tid else None
    else:
        name = str(body.get('account_name') or '').strip()
        target = await asyncio.to_thread(get_account_by_name, name) if name else None
    if not target:
        return error_response(t_req(request, 'account.dev_share_not_found'), 404)
    if target['id'] == user['id']:
        return error_response(t_req(request, 'account.dev_share_self'), 400)
    added = await asyncio.to_thread(store.share_device, device['id'], target['id'])
    if not added:
        return error_response(t_req(request, 'account.dev_share_exists',
                                   name=target.get('name') or ''), 400)
    shares = await asyncio.to_thread(store.list_shares_for_device, device['id'])
    return JSONResponse({'success': True, 'shares': shares,
                         'message': t_req(request, 'account.dev_share_ok',
                                          name=target.get('name') or '')})


@router.delete('/api/my/devices/{device_id}/shares/{account_id}')
async def unshare_my_device(device_id: str, account_id: str, request: Request):
    """解除一台设备对某账号的共享（**仅属主**）"""
    user, device, err = await _owned_device(request, device_id)
    if err:
        return err
    removed = await asyncio.to_thread(store.unshare_device, device['id'], _parse_id(account_id))
    if not removed:
        return _not_found(request)
    shares = await asyncio.to_thread(store.list_shares_for_device, device['id'])
    return JSONResponse({'success': True, 'shares': shares,
                         'message': t_req(request, 'account.dev_share_removed')})


async def _create_policy_task(request, body, device, existing):
    """把设备的一条内容策略渲染项落库（独占：先清空已有渲染项）。

    校验：策略存在且属于设备所属账号（共享设备取属主账号的策略）→ 已启用 →
    策略屏幕尺寸与设备宽高完全一致。策略任务不参与轮播，取图时按时间规则实时解析。
    """
    from modules.policy import store as policy_store
    policy_id = _parse_id(body.get('policy_id'))
    policy = await asyncio.to_thread(policy_store.get_policy, policy_id) if policy_id else None
    if not policy or int(policy.get('account_id') or 0) != int(device.get('account_id') or 0):
        return error_response(t_req(request, 'policy.err_not_found'), 404)
    if not policy.get('enabled'):
        return error_response(t_req(request, 'policy.err_disabled'), 400)
    width, height = _device_dims(device)
    if (int(policy.get('width') or 0), int(policy.get('height') or 0)) != (width, height):
        return error_response(t_req(request, 'account.dev_task_policy_size'), 400)
    for row in existing:
        await asyncio.to_thread(store.delete_device_task, row['id'])
    name = (str(body.get('name') or '').strip()[:64]
            or policy.get('name') or policy.get('slug') or 'policy')
    task_id = await asyncio.to_thread(
        store.create_device_task, device['id'], 'policy', '', name, 'policy',
        size='', policy_id=policy['id'], params={}, cache_key='', sort_order=1,
        enabled=1 if _truthy(body.get('enabled', True)) else 0)
    # 只有这一条任务，游标归零（以后就算切回多视图也从第一张开始）
    await asyncio.to_thread(store.update_device, device['id'], carousel_index=0)
    task = await asyncio.to_thread(store.get_device_task, task_id)
    return JSONResponse({'success': True, 'task': _task_summary(task, device)})


@router.post('/api/my/devices/{device_id}/tasks')
async def create_my_device_task(device_id: str, request: Request):
    """给设备新增一条渲染项（三重校验见 `_validate_task`）；被共享者同样可加。

    两种类型：`view` 普通视图渲染项（可多条轮播）；`policy` 内容策略渲染项
    （独占整台设备：先清空已有渲染项只留这一条，设备端按策略规则实时解析、不轮播）。
    """
    user, device, err = await _editable_device(request, device_id)
    if err:
        return err
    body = await _body(request)
    if not isinstance(body, dict):
        return error_response(t_req(request, 'msg.bad_json'), 400)
    kind = str(body.get('route_kind') or body.get('kind') or 'view').strip().lower()
    existing = await asyncio.to_thread(store.list_device_tasks, device['id'])
    if kind == 'policy':
        return await _create_policy_task(request, body, device, existing)
    if kind != 'view':
        return error_response(t_req(request, 'api.err_not_view_item'), 400)
    if any(str(t.get('route_kind') or 'view') == 'policy' for t in existing):
        return error_response(t_req(request, 'account.dev_task_policy_exclusive'), 400)
    plugin_name = str(body.get('plugin_name') or '').strip()
    route_path = str(body.get('route_path') or '').strip()
    params = body.get('params')
    if not isinstance(params, dict):
        params = {}
    # 尺寸由前端从「本尺寸 / 对调尺寸」里显式选一个，服务端只校验它确实能落到设备坐标系
    size, invalid = await _validate_task(request, user, device, plugin_name, route_path,
                                          params, str(body.get('size') or '').strip())
    if invalid is not None:
        return invalid
    existing = await asyncio.to_thread(store.list_device_tasks, device['id'])
    sort_order = max([int(row.get('sort_order') or 0) for row in existing] or [0]) + 1
    task_id = await asyncio.to_thread(
        store.create_device_task, device['id'], plugin_name, route_path,
        str(body.get('name') or '').strip()[:64], 'view', size, params, '',
        sort_order, 1 if _truthy(body.get('enabled', True)) else 0)
    task = await asyncio.to_thread(store.get_device_task, task_id)
    return JSONResponse({'success': True, 'task': _task_summary(task, device)})


@router.post('/api/my/devices/{device_id}/tasks/reorder')
async def reorder_my_device_tasks(device_id: str, request: Request):
    """按给定 id 顺序重排本设备的渲染项（不做拖拽，前端用上移 / 下移后整体提交）"""
    user, device, err = await _editable_device(request, device_id)
    if err:
        return err
    body = await _body(request)
    ids = (body or {}).get('ids') if isinstance(body, dict) else None
    if not isinstance(ids, list):
        return error_response(t_req(request, 'msg.missing_field', name='ids'), 400)
    await asyncio.to_thread(store.reorder_device_tasks, device['id'], ids)
    tasks = await asyncio.to_thread(store.list_device_tasks, device['id'])
    fresh = await asyncio.to_thread(store.get_device, device['id'])
    return JSONResponse({'success': True,
                         'tasks': [_task_summary(task, fresh) for task in tasks]})


@router.put('/api/my/device-tasks/{task_id}')
async def update_my_device_task(task_id: str, request: Request):
    """更新渲染项（改插件 / 路由 / 参数 / 名称 / 启用）；被共享者同样可改"""
    user, task, device, err = await _editable_task(request, task_id)
    if err:
        return err
    body = await _body(request)
    if not isinstance(body, dict):
        return error_response(t_req(request, 'msg.bad_json'), 400)
    if str(task.get('route_kind') or 'view') == 'policy':
        # 策略渲染项只允许改名称 / 启用；换策略走新建（独占语义：会替换整台设备的渲染项）
        fields = {}
        if 'name' in body:
            fields['name'] = str(body.get('name') or '').strip()[:64]
        if 'enabled' in body:
            fields['enabled'] = 1 if _truthy(body.get('enabled')) else 0
        if fields:
            await asyncio.to_thread(store.update_device_task, task['id'], **fields)
        fresh = await asyncio.to_thread(store.get_device_task, task['id'])
        return JSONResponse({'success': True, 'task': _task_summary(fresh, device)})
    plugin_name = str(body.get('plugin_name') or task.get('plugin_name') or '').strip()
    route_path = str(body.get('route_path') or task.get('route_path') or '').strip()
    params = body.get('params')
    if not isinstance(params, dict):
        params = store.load_task_params(task)
    # 尺寸与方向都由前端显式给出，服务端重新校验并归一化 rotate（基础方向 + 翻转 180°）
    size, invalid = await _validate_task(request, user, device, plugin_name, route_path,
                                          params, str(body.get('size') or '').strip())
    if invalid is not None:
        return invalid
    fields = {
        'plugin_name': plugin_name, 'route_path': route_path, 'size': size,
        'params_json': json.dumps(params, ensure_ascii=False),
    }
    if 'name' in body:
        fields['name'] = str(body.get('name') or '').strip()[:64]
    if 'enabled' in body:
        fields['enabled'] = 1 if _truthy(body.get('enabled')) else 0
    await asyncio.to_thread(store.update_device_task, task['id'], **fields)
    fresh = await asyncio.to_thread(store.get_device_task, task['id'])
    return JSONResponse({'success': True, 'task': _task_summary(fresh, device)})


@router.delete('/api/my/device-tasks/{task_id}')
async def delete_my_device_task(task_id: str, request: Request):
    """删除渲染项（归属复核在 `_editable_task`）"""
    user, task, device, err = await _editable_task(request, task_id)
    if err:
        return err
    await asyncio.to_thread(store.delete_device_task, task['id'])
    return JSONResponse({'success': True})
