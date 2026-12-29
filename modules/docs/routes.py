"""文档站 `/docs` 的本地路由：文件由 `modules.docs.builder` 生成到 `data/docs`，这里只做
按需增量刷新与直出（不走模板渲染，也没有任何前端接口）。`/explore` 已取消，301 到 `/docs`。
"""
import os
import re

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse

from modules.docs import builder
from modules.docs import state as docs_state

router = APIRouter(tags=['docs'])

_PLUGIN_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]*$')
_CHAPTER_RE = re.compile(r'^[a-z0-9][a-z0-9-]*$')


def ensure_for_app(app, force=False):
    """刷新文档站（增量）：权限/用户组事件打过脏标记或 `force=True` 时做完整核对。"""
    dirty = docs_state.take_dirty()
    return builder.ensure(
        app.state,
        out_dir=builder.LOCAL_OUT_DIR,
        include_plugins=True,
        include_groups=True,
        force=force or dirty,
    )


def _file_response(path):
    return FileResponse(path, media_type='text/html; charset=utf-8',
                        headers={'Cache-Control': 'no-cache'})


@router.get('/docs')
async def docs_index(request: Request):
    ensure_for_app(request.app)
    return _file_response(os.path.join(builder.LOCAL_OUT_DIR, 'index.html'))


@router.get('/docs/framework')
async def docs_framework_legacy():
    return RedirectResponse('/docs', status_code=301)


@router.get('/docs/framework/{slug}')
async def docs_framework_chapter(slug: str, request: Request):
    if not _CHAPTER_RE.match(slug):
        return PlainTextResponse('Not Found', status_code=404)
    ensure_for_app(request.app)
    path = os.path.join(builder.LOCAL_OUT_DIR, 'framework', slug + '.html')
    if not os.path.isfile(path):
        return PlainTextResponse('Not Found', status_code=404)
    return _file_response(path)


@router.get('/docs/cli')
async def docs_cli_legacy():
    return RedirectResponse('/docs/framework/cli', status_code=301)


@router.get('/docs/plugins/{name}')
async def docs_plugin(name: str, request: Request):
    if not _PLUGIN_RE.match(name):
        return PlainTextResponse('Not Found', status_code=404)
    ensure_for_app(request.app)
    path = os.path.join(builder.LOCAL_OUT_DIR, 'plugins', name + '.html')
    if not os.path.isfile(path):
        return PlainTextResponse('Not Found', status_code=404)
    return _file_response(path)


@router.get('/explore')
async def explore_legacy_redirect():
    return RedirectResponse('/docs', status_code=301)