"""视图渲染的公共入口：预渲染缓存命中 → 实时渲染 → 编码成图片响应。

普通视图路由（`auto_view_routes`）的历史端点自己保留了带日志包装的一整套；策略聚合路由
等新入口用这里这一份，保证「预渲染缓存键 / 渲染管线 / 图片编码」三处是同一套实现。
"""
import asyncio


async def render_response(app, plugin_name, kind, size, params, img_format, group_id,
                          account_id=None, log_label='图片生成失败'):
    """实时渲染并编码成响应（不查预渲染缓存）"""
    from modules.generate_views.image_output import save_image
    from modules.generate_views.render_pipeline import render_view
    img = await render_view(app, plugin_name, kind, size, params, group_id,
                            account_id=account_id, log_label=log_label)
    # 编码同样是 CPU 密集（1-bit 大图 PNG/JPEG 要几十毫秒），下放线程避免卡事件循环
    return await asyncio.to_thread(
        save_image, img, img_format, [plugin_name, kind, size], group_id=group_id)


async def serve(request, plugin_name, route_path, kind, size, params, img_format, group_id,
                account_id=None, log_label='图片生成失败'):
    """先试预渲染成品缓存，未命中再实时渲染；ParamError / AccessDeniedError 原样上抛"""
    from modules.prerender import store as prerender_store
    cached = await prerender_store.try_serve(
        request, plugin_name, route_path, params, 'view', group_id)
    if cached is not None:
        return cached
    return await render_response(
        request.app, plugin_name, kind, size, params, img_format, group_id,
        account_id=account_id, log_label=log_label)