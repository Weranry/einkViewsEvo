"""固件刷写页与固件仓库代理接口（只在本地 dev / prod 模式挂载）。"""
import os

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

from modules.admin_ui.panel_render import panel_html, req_lang
from modules.admin_ui.templates import FLASH_HTML
from modules.errors.errors import error_response
from modules.i18n.registry import t_req

router = APIRouter(tags=['firmware'])

# 浏览器端烧录库 esptool-js：它是刷写页的依赖，跟着功能一起放在 modules 下，
# 不进 public/ —— Vercel 侧 public/ 是静态直出目录，不该带只在本机用得上的设备侧资源。
# 只有 bundle.js 一个入口文件对外，按固定路径供出，不做目录映射（也就不存在路径穿越）。
_ESPTOOL_BUNDLE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               'vendor', 'esptool-js', 'bundle.js')


def _flash_enabled():
    import config
    return bool(getattr(config, 'FIRMWARE_FLASH_ENABLED', True))


def _fail(request, exc):
    from modules.firmware.source import FirmwareError
    if isinstance(exc, FirmwareError):
        return error_response(t_req(request, exc.key, **exc.fmt), exc.status)
    return error_response(t_req(request, 'flash.load_failed'), 500)


@router.get('/flash/esptool.js', include_in_schema=False)
async def flash_esptool():
    """刷写页的 ES module 依赖（`import … from '/flash/esptool.js'`）。

    与 /flash 同一个开关：功能关闭时它也不该继续可下载。文件名带内容哈希不划算
    （整个仓库只有这一份），用 no-cache 让浏览器每次回源校验即可。
    """
    from modules.errors.errors import NotFoundError
    if not _flash_enabled():
        raise NotFoundError('flash.err_disabled')
    return FileResponse(_ESPTOOL_BUNDLE, media_type='text/javascript',
                        headers={'Cache-Control': 'no-cache'})


@router.get('/flash', response_class=HTMLResponse)
async def flash_page(request: Request):
    from modules.errors.errors import NotFoundError
    if not _flash_enabled():
        raise NotFoundError('flash.err_disabled')
    return panel_html(FLASH_HTML, req_lang(request))


@router.get('/api/firmware/index')
async def firmware_index(request: Request, refresh: int = 0):
    from modules.firmware import source
    if not _flash_enabled():
        return error_response(t_req(request, 'flash.err_disabled'), 404)
    try:
        manifest, info = await source.load_manifest_with_info(force=bool(refresh))
    except source.FirmwareError as exc:
        return _fail(request, exc)
    return JSONResponse({
        'success': True,
        'manifest': manifest,
        'source': info['source'],
        'kind': info['kind'],
        'manifest_url': info['manifest_url'],
        'fetched_at': info['fetched_at'],
    })


@router.get('/api/firmware/file/{rel:path}')
async def firmware_file(rel: str, request: Request):
    from modules.firmware import source
    if not _flash_enabled():
        return error_response(t_req(request, 'flash.err_disabled'), 404)
    try:
        data, media_type = await source.load_file(rel)
    except source.FirmwareError as exc:
        return _fail(request, exc)
    return Response(content=data, media_type=media_type, headers={
        'Cache-Control': 'no-store',
        'X-Content-Type-Options': 'nosniff',
    })