import asyncio
import random
from fastapi import APIRouter, Request
from modules.errors.errors import ParamError
from modules.generate_views.image_output import save_image

router = APIRouter()


def parse_routes_param(param):
    if not param:
        raise ParamError('api.err_routes_empty')
    items = []
    parts = param.split(',')
    for part in parts:
        part = part.strip()
        if not part:
            continue
        segs = part.split(':')
        if len(segs) < 2:
            continue
        view_path = segs[0]
        size = segs[1]
        # view_path 必须是「插件.种类」两段式、size 必须非空且是合法模块名：否则后面
        # split('.', 1) 会直接抛 ValueError 变成 500，拼出来的模块路径也不可能是插件视图
        if view_path.count('.') != 1 or not size \
                or not size.isidentifier() or size.startswith('_'):
            continue
        weight = 1.0
        param_dict = {}
        param_start = 2
        if len(segs) > 2 and '=' not in segs[2]:
            try:
                weight = float(segs[2])
                param_start = 3
            except ValueError:
                pass
        for s in segs[param_start:]:
            if '=' in s:
                k, v = s.split('=', 1)
                param_dict[k] = v
        items.append(((view_path, size), weight, param_dict))
    filtered = [i for i in items if i[1] > 0]
    if not filtered:
        raise ParamError('api.err_weight_zero')
    return filtered


def _allowed_choices(request, choices, group_id):
    """剔除不可用的候选视图，返回还能参与随机的候选列表。

    本端点挂在 /random 下，中间件是按 URL 首段判插件与路由权限的，看不到真正被
    随机到的目标视图；不在这里自己过滤，被禁用的插件/路由、以及用户组无权访问的
    视图都能靠 `routes=weather.summary:hxl` 绕过。
    """
    state = request.app.state
    states = getattr(state, 'plugin_states', {}) or {}
    disabled_routes = getattr(state, 'disabled_routes', set()) or set()
    allowed = []
    for (view_path, size), weight, param_dict in choices:
        plugin, kind = view_path.split('.', 1)
        route_path = f'/{plugin}/view/{kind}'
        # 未注册的插件（目录被删 / 加载失败）与显式禁用的路由一律不给
        if states.get(plugin) is not True or route_path in disabled_routes:
            continue
        if group_id is not None:
            from modules.database.access import (
                check_user_plugin_access, check_user_route_access,
            )
            if not check_user_plugin_access(group_id, plugin) \
                    or not check_user_route_access(group_id, route_path):
                continue
        allowed.append(((view_path, size), weight, param_dict))
    if not allowed:
        raise ParamError('api.err_no_view')
    return allowed


@router.get('/random/views')
async def random_views(request: Request):
    routes_param = request.query_params.get('routes')
    if not routes_param:
        raise ParamError('api.err_routes_missing')

    group_id = getattr(request.state, 'user_group_id', None)
    choices = _allowed_choices(request, parse_routes_param(routes_param), group_id)
    view_size_pairs = [vc for vc, _, _ in choices]
    weights = [weight for _, weight, _ in choices]
    params_list = [param_dict for _, _, param_dict in choices]

    idx = random.choices(range(len(view_size_pairs)), weights=weights, k=1)[0]
    (view_path, size) = view_size_pairs[idx]
    params = params_list[idx]
    plugin, kind = view_path.split('.', 1)

    from modules.plugins.paths import plugin_dir
    from modules.prerender.params import (
        GROUP_PARAM_KEYS, explicit_value, resolve_view_params,
    )
    # 保留参数与 /{plugin}/view/{kind} 走同一份解析（schema 强转、size 校验、fmt 支持）：
    # 全局 query 铺底、routes 内嵌参数覆盖它，优先链与普通视图路由完全一致
    query = {k: v for k, v in request.query_params.items() if k != 'routes'}
    query.update(params)
    resolved = resolve_view_params(plugin, plugin_dir(plugin), size, query)

    # 组开关只看「请求里真的写了的」值（全局 query 或 routes 内嵌），
    # 不拿解析后的默认值判定：插件 DEFAULT_ARGS 里有 cmode 不该让整条请求 400
    if group_id is not None:
        from modules.database.access import check_group_param_access
        for pk in GROUP_PARAM_KEYS:
            if explicit_value(query, pk) is not None \
                    and not check_group_param_access(group_id, pk):
                raise ParamError('api.err_group_param', key=pk)

    # 与普通视图共用成品缓存：解析后的参数一致就命中，旋转/反色/cmode/格式按本次现算
    from modules.prerender import store as prerender_store
    route_path = f'/{plugin}/view/{kind}'
    cached = await prerender_store.try_serve(
        request, plugin, route_path, resolved, 'view', group_id)
    if cached is not None:
        return cached

    user = getattr(request.state, 'user', None) or {}
    from modules.generate_views.render_pipeline import render_view
    img = await render_view(
        request.app, plugin, kind, size, resolved, group_id,
        account_id=user.get('id'),
        log_label='随机图片生成失败', error_key='api.err_random_failed')

    # 编码也是 CPU 密集，下放线程
    return await asyncio.to_thread(
        save_image, img, resolved['fmt'], [plugin, kind, size], group_id=group_id)