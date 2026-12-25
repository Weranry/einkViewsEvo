"""内容策略聚合路由：`GET /<用户名>/<策略编号>`（evkey 鉴权）。

薄转发：按策略当前时段选出一个目标视图，参数以策略里保存的为准（URL 只能覆写
rotate / invert / cmode / format / fmt 这些保留参数），渲染与缓存复用视图路由同一套管线。
已配对设备不走这里——设备取图在 `/device/image` 里按渲染项引用策略，靠设备令牌免 key。

路由挂在所有插件与内置路由之后（见 `app_core.create_app` 末尾），因此
`/<插件>/view/<种类>` 这类既有路径永远不会被这里抢走；只有两段式且前面都没命中的
路径才会落到这里，再按「账号名 + slug」精确查表，查不到就是 404。
"""
import asyncio

from fastapi import APIRouter, Request

from modules.errors.errors import AccessDeniedError, NotFoundError, ParamError, RenderError
from modules.policy import service as policy_service
from modules.policy import store as policy_store
from modules.utils import plog

router = APIRouter()


async def _resolve_user(request):
    """取本次请求的账号身份；拿不到返回 None。

    常规内容面的 evkey 已由鉴权中间件写好 `request.state.user`。但策略路径是两段式
    `/<用户名>/<策略编号>`，用户名若恰好与鉴权白名单前缀同名（如内置 `admin` 账号），
    鉴权中间件会按 `/admin/**` 直接放行、不设身份——这里按同一口径补做一次 evkey
    校验，否则「admin 自己的策略地址」在开启鉴权的部署上永远打不开。
    """
    user = getattr(request.state, 'user', None)
    if isinstance(user, dict) and user.get('id'):
        return user
    evkey = request.headers.get('evkey') or request.query_params.get('evkey')
    if not evkey:
        return None
    try:
        from modules.database.accounts import get_account_by_evkey
        account = await asyncio.to_thread(get_account_by_evkey, evkey)
    except Exception:
        account = None
    if not account or not account.get('id'):
        return None
    request.state.user = account
    request.state.user_group_id = account.get('group_id')
    request.state.user_group_name = account.get('group_name')
    request.state.auth_source = 'evkey'
    return account


@router.get('/{owner}/{slug}')
async def policy_view(owner: str, slug: str, request: Request):
    user = await _resolve_user(request) or {}
    user_id = user.get('id')
    group_id = user.get('group_id')
    if not user_id:
        # 没有账号身份（未带 evkey，或只有环境变量 EVKEY）：策略属于账号，无法确定归属
        raise AccessDeniedError('policy.err_login_required')

    policy = await asyncio.to_thread(policy_store.get_policy_by_owner_slug, owner, slug)
    if policy is None or int(policy.get('account_id') or 0) != int(user_id):
        # 别人的策略与不存在的策略同一个回包：不泄露「这个用户名下有这个编号」
        raise NotFoundError('policy.err_not_found')
    if not policy.get('enabled'):
        raise AccessDeniedError('policy.err_disabled')

    target = policy_service.resolve_target(policy, overrides=request.query_params)
    if target is None:
        raise ParamError('policy.err_unavailable')

    plugin_name = target['plugin_name']
    route_path = target['route_path']
    size = target['size']
    # 视图种类就是路由路径最后一段：/插件/view/<种类>
    kind = route_path.rstrip('/').split('/')[-1]
    # 请求日志里记成「policy」插件 + 目标视图路由，方便在日志页看出这张图由哪条策略转发而来
    request.state.log_route = route_path
    request.state.log_plugin = 'policy'

    try:
        policy_service.ensure_render_access(
            request.app.state, group_id, plugin_name, route_path, target['explicit'])
        params = await asyncio.to_thread(
            policy_service.resolve_view_params_for_target, target)
        img_format = params['fmt']
        from modules.generate_views.image_output import check_format_allowed
        check_format_allowed(img_format, group_id)

        from modules.generate_views import view_runner
        return await view_runner.serve(
            request, plugin_name, route_path, kind, size, params, img_format,
            group_id, account_id=user_id, log_label='策略路由渲染失败')
    except (ParamError, AccessDeniedError, RenderError):
        # 参数 / 权限 / 渲染错误保持原语义上抛，不在这里吞掉
        raise
    except Exception as e:
        plog.exception(f'策略路由图片生成失败: {e}')
        raise RenderError('api.err_render_failed', msg=e)