"""视图渲染的公共流水线：取插件模块 → 并发信号量 → generate_image。

普通视图路由、设备取图、随机视图三处的入口差异（HTTP query / 渲染项 / 随机选择）
保留在各自路由里，但「怎么调插件、怎么限流、怎么统计、失败怎么归类」只此一份。
否则三处会各自演化出不同口径，同一个插件在不同端点上表现不一致。
"""
import asyncio
import importlib
import inspect
import time

from modules.errors.errors import AccessDeniedError, ParamError, RenderError
from modules.utils import plog


async def render_view(app, plugin_name, kind, size, params, group_id, account_id=None,
                      log_label='图片生成失败', error_key='api.err_render_failed'):
    """渲染并返回 PIL 图像。

    `params` 应为 `resolve_view_params` 的结果（含 size/rotate/invert/cmode/fmt）。
    本函数内部拷贝后剔除保留项，不修改调用方的字典。
    """
    call_params = dict(params)
    mod_path = f'plugins.{plugin_name}.view.{kind}.{size}'
    try:
        mod = importlib.import_module(mod_path)
    except ModuleNotFoundError as exc:
        plog.exception(f'视图 {mod_path} 不存在')
        raise ParamError('api.err_view_missing', view=mod_path, msg=exc)
    if not hasattr(mod, 'generate_image'):
        raise ParamError('api.err_view_no_gen', view=mod_path)

    rotate = call_params.pop('rotate', 0)
    invert = call_params.pop('invert', False)
    cmode = call_params.pop('cmode', None)
    call_params.pop('size', None)
    call_params.pop('fmt', None)

    # 延迟导入避免 app_core ↔ register 的循环依赖
    from modules.app_core import get_render_semaphore
    from modules.generate_views import render_metrics
    sem = await get_render_semaphore(app, group_id, account_id)
    try:
        async with sem:
            render_metrics.mark_start()
            started = time.perf_counter()
            try:
                if inspect.iscoroutinefunction(mod.generate_image):
                    return await mod.generate_image(
                        rotate=rotate, invert=invert, cmode=cmode, **call_params)
                # 同步 generate_image 是纯 CPU 的 Pillow 绘制，直接调用会独占事件循环，
                # 把该请求期间的所有其它请求一起卡住
                return await asyncio.to_thread(
                    mod.generate_image, rotate=rotate, invert=invert, cmode=cmode, **call_params)
            finally:
                # 失败也必须收尾，否则 active 只增不减，健康检查会一直显示"渲染进行中"
                render_metrics.mark_end((time.perf_counter() - started) * 1000)
    except (ParamError, AccessDeniedError):
        # 框架自己的参数/权限错误必须原样上抛：AccessDeniedError 的本意是 403，
        # 被兜底包成 ParamError 会变成 400，调用方拿不到"权限不足"的语义
        raise
    except Exception as exc:
        # 渲染失败是服务端问题：包成 ParamError 会变成 400，调用方会以为参数写错了，
        # 日志统计里也会把它当成「正常流量」漏掉
        plog.exception(f'{log_label}: {exc}')
        raise RenderError(error_key, msg=exc)
