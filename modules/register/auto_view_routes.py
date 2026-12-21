import asyncio
import importlib
import os
from fastapi import Request
from modules.errors.errors import AccessDeniedError, ParamError, RenderError
from modules.generate_views.image_output import save_image
from modules.utils import plog


def _declared_size(mod):
    """视图模块声明的画布尺寸 `(宽, 高)`；没声明（标准尺寸）返回 None。

    标准尺寸由框架 `canvas_factory.SIZES` 决定，视图不必重复写；非标准尺寸在视图
    模块里写 `WIDTH` / `HEIGHT`（或 `SIZE = (宽, 高)`），框架据此把设备上报宽高
    反查成尺寸键，面板与访客页也据此标出像素尺寸。
    """
    size = getattr(mod, 'SIZE', None)
    if isinstance(size, (tuple, list)) and len(size) == 2:
        try:
            return int(size[0]), int(size[1])
        except (TypeError, ValueError):
            return None
    try:
        width = int(getattr(mod, 'WIDTH', None))
        height = int(getattr(mod, 'HEIGHT', None))
    except (TypeError, ValueError):
        return None
    return (width, height) if width > 0 and height > 0 else None


def available_view_size_dims(plugin_name, view_dir, kind):
    """`view/<kind>/` 下**真正可用**的尺寸 → 模块声明的画布尺寸（未声明为 None）。

    目录里除了 hxl / h2xl，还住着 utils.py、drawer.py 这类被视图 import 的辅助模块，
    它们不是尺寸——请求 `/插件/view/<种类>?size=utils` 必然 400。这里只收「能导入且
    实现了 `generate_image`」的模块，并带回每个尺寸的像素宽高：尺寸键本身看不出屏幕
    多大，自定义尺寸尤其需要（如 `v5xl` 是 272×792）。
    """
    kind_path = os.path.join(view_dir, kind)
    if not os.path.isdir(kind_path):
        return {}
    sizes = {}
    for entry in sorted(os.listdir(kind_path)):
        if entry.startswith('_') or entry.startswith('.') or not entry.endswith('.py'):
            continue
        size = entry[:-3]
        try:
            mod = importlib.import_module(f'plugins.{plugin_name}.view.{kind}.{size}')
        except Exception:
            # 导入就失败的模块本就不可能出图（缺依赖 / 语法错），不列为可选尺寸
            continue
        if hasattr(mod, 'generate_image'):
            sizes[size] = _declared_size(mod)
    return sizes


def register_view_routes(router, plugin_name, view_dir):
    # 只有视图目录时才注册：插件可以只提供 json_module/ 而不写任何视图，
    # 缺了这个判断 os.listdir 会抛 FileNotFoundError，把整个插件的注册流程带崩。
    if not os.path.exists(view_dir):
        return
    plugin_dir = os.path.dirname(view_dir)

    for kind in sorted(os.listdir(view_dir)):
        # 跳过 __pycache__ 这类下划线开头的目录，否则会被当成视图种类注册出
        # /插件/view/__pycache__ 这种幽灵路由（调用时必然 400）
        if kind.startswith('_') or kind.startswith('.'):
            continue
        kind_path = os.path.join(view_dir, kind)
        if not os.path.isdir(kind_path):
            continue

        async def make_view_endpoint(request: Request, _kind=kind):
            from modules.prerender.params import resolve_view_params
            # 参数解析与预渲染任务创建共用一份实现，否则缓存键与运行时参数会悄悄对不上
            params = resolve_view_params(
                plugin_name, plugin_dir, request.query_params.get('size'), request.query_params)
            size = params['size']
            img_format = params['fmt']
            route_path = f'/{plugin_name}/view/{_kind}'

            try:
                group_id = getattr(request.state, 'user_group_id', None)
                if group_id is not None:
                    from modules.database.access import check_group_param_access
                    from modules.prerender.params import GROUP_PARAM_KEYS, explicit_value
                    for pk in GROUP_PARAM_KEYS:
                        # 与 /random/views 同口径：只校验请求里真正写了值的参数，
                        # 空串视同没写（插件默认值不该让整条请求 400）
                        if explicit_value(request.query_params, pk) is not None \
                                and not check_group_param_access(group_id, pk):
                            raise ParamError('api.err_group_param', key=pk)

                # 定时预渲染命中：业务参数一致即命中，旋转/反色/cmode/格式按本次请求现算
                from modules.prerender import store as prerender_store
                cached = await prerender_store.try_serve(
                    request, plugin_name, route_path, params, 'view', group_id)
                if cached is not None:
                    return cached

                user = getattr(request.state, 'user', None) or {}
                from modules.generate_views.render_pipeline import render_view
                img = await render_view(
                    request.app, plugin_name, _kind, size, params, group_id,
                    account_id=user.get('id'))
            except (ParamError, AccessDeniedError, RenderError):
                # 框架自己的参数/权限/渲染错误必须原样上抛：AccessDeniedError 的本意是 403，
                # 被下面的兜底包成 ParamError 会变成 400，调用方拿不到"权限不足"的语义，
                # 个人控制台也无法据此提示该找管理员开通。
                raise
            except Exception as e:
                plog.exception(f'图片生成失败: {e}')
                # 渲染失败是服务端的问题：包成 ParamError 会变成 400，调用方会以为
                # 是自己参数写错了，日志统计里也会把它当成「正常流量」漏掉
                raise RenderError('api.err_render_failed', msg=e)

            # 编码同样是 CPU 密集（1-bit 大图 PNG/JPEG 要几十毫秒），下放线程避免卡事件循环
            return await asyncio.to_thread(
                save_image, img, img_format, [plugin_name, _kind, size], group_id=group_id)

        endpoint_name = f'view_{plugin_name}_{kind}'
        make_view_endpoint.__name__ = endpoint_name

        router.add_api_route(
            f'/{plugin_name}/view/{kind}',
            endpoint=make_view_endpoint,
            methods=['GET'],
            name=endpoint_name,
        )