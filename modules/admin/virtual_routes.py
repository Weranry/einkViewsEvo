"""无设备体验（个人中心虚拟设备）取图接口：`POST /admin/api/my/virtual/render`。

虚拟设备没有 `X-Device-Token`（它不是真设备），但刷新要和真机同一口径：

- 输出格式由虚拟屏幕**生效的调色板**推导成数组格式族位流（`array` / `bwrarray` / …）：
  用户做了颜色降级（`palette_override`）时按降级值推导，与设备档案 `format` 的推导
  口径一致（`device/store._derived_format`）；数组格式族无论输出格式黑名单、用户组
  `format_*` 权限怎么关，一律放行（那两项只约束 URL 请求能要哪种格式）；
- 反色走设备级开关（视图渲染项显式下发 `invert=t|f`；策略同 `/device/image`，
  只在开启时强制覆盖，不抹掉策略自己的反色）；
- 视图渲染项走设备渲染项的三重校验（`admin.device_routes._validate_task`）：插件可达、
  路由真实存在且是视图、尺寸适配虚拟屏宽高（含 90° 旋转）、参数符合插件 schema；
  策略目标同样复核路由与尺寸。`kind` 只在路由通过校验后才从路径推导，客户端传什么
  都不会被直接采信；
- 插件启用 / 路由启用 / 用户组插件·路由·参数权限照常复核；同样消耗账号计次额度。

鉴权走登录态（`request.state.user`），属于后台面板，不进 Serverless。
响应体就是设备会拿到的位流字节，解码元数据（格式 / 调色板 / 位深 / 像素宽高 /
目标视图）放在 `X-Image-*` 与 `X-Target-*` 响应头里。`X-Image-Palette` 给的是
**生效调色板**（降级值优先）：前端据此解位流，降级后才不会拿错色表。
"""
import asyncio

from fastapi import APIRouter, Request

from modules.admin.common import _body, _int_field, _parse_id
from modules.errors.errors import ParamError, error_response
from modules.i18n.registry import t_req
from modules.utils.request_input import json_object

router = APIRouter()

# 屏幕尺寸上限：与设备面 `_dimension` 同一口径（脏值不该让渲染端算出天文数字的图）
_MAX_DIMENSION = 4096


async def _ctx(request):
    """取当前登录账号；未登录返回 `(None, 401 响应)`"""
    user = getattr(request.state, 'user', None)
    if not user:
        return None, error_response(t_req(request, 'msg.need_login'), 401)
    return user, None


async def _guard_policy_target(plugin_name, route_path, size, width, height):
    """策略解析出来的目标视图也要过路由与尺寸复核。

    策略按自己的规则挑视图，可能是给另一块屏幕配的；直接渲染会得到宽高对不上的图，
    甚至一个不存在的路由。尺寸匹配规则与设备渲染项共用 `modules.plugins.size_fit`。
    """
    from modules.plugins.route_scan import scan_plugin_routes
    from modules.plugins.size_fit import route_fits

    routes = await asyncio.to_thread(scan_plugin_routes, plugin_name)
    route = next((r for r in routes if r['path'] == route_path), None)
    if route is None or route['kind'] != 'view' or not route['sizes']:
        raise ParamError('account.dev_task_bad_route')
    if size not in dict(route_fits(route, width, height)):
        raise ParamError('account.dev_size_unsupported', w=width, h=height)


@router.post('/api/my/virtual/render')
async def virtual_render(request: Request):
    """虚拟设备取图：参数 = 虚拟屏幕（宽高 / 调色板 / 降级 / 反色 / 时区）+ 选中的渲染项或策略。"""
    import config
    if not getattr(config, 'VIRTUAL_DEVICE_ENABLED', True):
        # 总开关关闭时这一整块功能不存在：页面里已经没有入口，直接访问接口同样按 404 处理，
        # 与关闭固件刷写后 /flash 的表现一致（不让「看不到入口但接口还能用」的缝存在）
        return error_response(t_req(request, 'virtual.err_disabled'), 404)
    user, err = await _ctx(request)
    if err:
        return err
    body = await _body(request)
    if not isinstance(body, dict):
        body = {}

    from modules.generate_views.array_formats import format_for_palette
    from modules.generate_views.canvas_factory import PALETTES
    from modules.generate_views.image_output import save_image
    from modules.generate_views.render_pipeline import render_view
    from modules.plugins.paths import plugin_dir
    from modules.prerender.params import (
        GROUP_PARAM_KEYS, explicit_value, resolve_view_params)

    width = min(max(_int_field(body, 'width', 0), 0), _MAX_DIMENSION)
    height = min(max(_int_field(body, 'height', 0), 0), _MAX_DIMENSION)
    if width <= 0 or height <= 0:
        raise ParamError('virtual.err_size')
    reported = str(body.get('palette') or 'bw').strip().lower()
    if reported not in PALETTES:
        raise ParamError('virtual.err_palette', palette=reported)
    # 颜色降级（用户选项）优先于设备上报值：设备档案的 format 也是这样推导的
    override = str(body.get('palette_override') or '').strip().lower()
    if override and override not in PALETTES:
        raise ParamError('virtual.err_palette', palette=override)
    palette = override or reported
    img_format = format_for_palette(palette) or 'array'
    invert = bool(body.get('invert'))
    account_id = user.get('id')
    group_id = user.get('group_id')

    target = None
    next_switch_at = None
    if str(body.get('kind') or '') == 'policy':
        from modules.policy import service as policy_service
        pid = _parse_id(body.get('policy_id'))
        if not pid:
            raise ParamError('policy.err_unavailable')
        policy = await asyncio.to_thread(
            policy_service.policy_for_device_task, {'policy_id': pid},
            {'account_id': account_id})
        tz = str(body.get('timezone') or '').strip() or None
        # 与 /device/image 同一调用口径：格式取生效调色板推导的 array 格式，
        # 反色只在开启时强制覆盖
        target = await asyncio.to_thread(
            policy_service.resolve_target, policy,
            None, tz, None, img_format, invert)
        if target is None:
            raise ParamError('policy.err_unavailable')
        plugin_name = target['plugin_name']
        route_path = target['route_path']
        size = str(target['size'] or '')
        query = target['query']
        explicit_params = list(target['explicit'])
        next_switch_at = target['next_switch_at']
        await _guard_policy_target(plugin_name, route_path, size, width, height)
    else:
        task = body.get('task')
        task = task if isinstance(task, dict) else {}
        plugin_name = str(task.get('plugin_name') or '').strip()
        route_path = str(task.get('route_path') or '').strip()
        if not plugin_name or not route_path:
            raise ParamError('api.err_item_incomplete')
        task_params = json_object(task.get('params'))
        # 三重校验：插件可达 → 路由是视图且尺寸适配（含旋转归一化）→ 参数符合 schema。
        # 不传客户端的 size 原值，校验返回的才是这条路由在这个屏幕上的合法尺寸键。
        from modules.admin.device_routes import _validate_task
        size, bad = await _validate_task(
            request, user, {'width': width, 'height': height},
            plugin_name, route_path, task_params, str(task.get('size') or '').strip())
        if bad is not None:
            return bad
        explicit_params = [k for k in GROUP_PARAM_KEYS
                           if explicit_value(task_params, k) is not None]
        query = dict(task_params)
        query['size'] = size
        query['format'] = img_format
        # 始终显式下发：用户在设备设置里关掉反色时不会被插件默认值翻回去（同 `/device/image`）
        query['invert'] = 't' if invert else 'f'

    # 只有通过校验的路由才由路径推导插件子目录名（view.<kind>.<size> 的模块布局）
    kind = route_path.rstrip('/').split('/')[-1]
    params = resolve_view_params(plugin_name, plugin_dir(plugin_name), size, query)
    resolved_fmt = str(params.get('fmt') or img_format).lower()

    # 插件启用 / 路由启用 / 用户组插件·路由·参数权限：与设备取图同口径复核。
    # 输出格式不调 check_format_allowed(device=False)：设备取图的数组格式族一律放行，
    # 由 save_image(device=True) 按设备口径校验。
    from modules.policy.service import ensure_render_access
    ensure_render_access(request.app.state, group_id, plugin_name, route_path, explicit_params)
    # 总日志里要能看出这次实际渲染的是哪个插件路由
    request.state.log_route = route_path

    # 虚拟设备刷新同样计入账号的计次额度（与 `/device/image` 同口径：放在权限校验之后、取图之前）
    from modules.utils.rate_limiter import consume_account_quota
    allowed, quota_msg, _limit = await consume_account_quota(group_id, account_id)
    if not allowed:
        return error_response(quota_msg, 429)

    img = await render_view(
        request.app, plugin_name, kind, size, params, group_id,
        account_id=account_id, log_label='无设备体验渲染失败')
    response = await asyncio.to_thread(
        save_image, img, resolved_fmt, [plugin_name, kind, size],
        group_id=group_id, device=True)

    pixel_w, pixel_h = img.size
    color_count = len(PALETTES[palette]) // 3
    headers = {
        # 位流解码元数据（虚拟屏幕在浏览器里按这些把数组位流还原成像素）
        'X-Image-Format': resolved_fmt,
        'X-Image-Palette': palette,
        'X-Image-Bits': str(max(1, (color_count - 1).bit_length())),
        'X-Image-Width': str(int(pixel_w)),
        'X-Image-Height': str(int(pixel_h)),
        'X-Image-Invert': 't' if invert else 'f',
        # 这次实际命中的目标视图（个人中心的命中信息直接读这些头，不再另发一次 resolve）
        'X-Target-Plugin': plugin_name,
        'X-Target-Route': route_path,
        'X-Target-Size': size,
    }
    if next_switch_at is not None:
        headers['X-Target-Next-Switch'] = next_switch_at.isoformat(timespec='seconds')
    if target is not None:
        headers['X-Target-Now'] = target['now_local'].isoformat(timespec='seconds')
    response.headers.update(headers)
    return response
