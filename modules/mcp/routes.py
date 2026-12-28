"""MCP 端点：`POST /mcp`（Streamable HTTP，JSON-RPC 2.0 最小子集）。

为什么手写而不是引官方 SDK：
- 只用到 `initialize` / `notifications/*` / `ping` / `tools/list` / `tools/call` 五个方法，
  协议外壳不足两百行；官方 SDK 会带进 starlette 会话管理与流式响应栈，还要在
  `create_app` 的生命周期里额外挂载，和现有全异步 + 最小依赖的约束不划算。
- 无状态：不签发 Mcp-Session-Id，不提供 SSE 流（`GET /mcp` 回 405，协议允许）。
- 鉴权：`Authorization: Bearer <evkey>`（`auth.resolve_mcp_identity`），按账号用户组权限执行；
  每次 `tools/call` 写审计日志（方法记 `MCP`，路径记 `tool:<name>`），并按账号做频次限流。
"""
import asyncio
import json
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

import config
from modules.errors.errors import ApiError
from modules.i18n.registry import t
from modules.mcp.auth import resolve_mcp_identity
from modules.mcp.tools import TOOLS, tool_catalog
from modules.utils import plog

router = APIRouter()

SUPPORTED_PROTOCOL_VERSIONS = ('2025-06-18', '2025-03-26', '2024-11-05')
LATEST_PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[0]
SERVER_INSTRUCTIONS = (
    'eInkViews MCP 服务：可以查插件与可选尺寸、渲染预览、给墨水屏设备设置显示内容；'
    '也可做日常管理：内容策略 CRUD/时刻预览、预渲染任务管理、插件启停重载/配置/路由测试、'
    '公告与设备签入审批、状态/统计/日志读取、配置导出与导入预演。'
    '所有工具都按 Bearer evkey 所属账号的权限执行，后台管理工具还会校验管理组与分页权限；'
    '删除、清空、正式导入等操作需要显式传 confirm=true。'
)


def _result(mid, result):
    return {'jsonrpc': '2.0', 'id': mid, 'result': result}


def _error(mid, code, message, data=None):
    err = {'code': code, 'message': message}
    if data is not None:
        err['data'] = data
    return {'jsonrpc': '2.0', 'id': mid, 'error': err}


def _audit(request, ctx, tool_name, arguments, ok):
    """每次工具调用记一条审计；入库失败不影响本次响应（与 log_audit 的约定一致）"""
    try:
        from modules.database.core import is_db_available
        if not is_db_available():
            return
        from modules.database.audit import log_audit
        from modules.utils.client_ip import client_ip
        summary = json.dumps(arguments, ensure_ascii=False, default=str)[:200]
        log_audit(ctx['account_id'], ctx['account_name'] or ctx['source'], client_ip(request),
                  'MCP', f'tool:{tool_name}', 200 if ok else 400, summary)
    except Exception as exc:
        plog.exception(f'MCP 审计日志写入失败: {exc}')


@router.get('/mcp')
async def mcp_get():
    """协议允许服务端不提供 SSE 流：明确回 405 并告知只支持 POST"""
    return JSONResponse(
        {'error': 'MCP 端点仅支持 POST（Streamable HTTP，不提供 SSE 流）'},
        status_code=405, headers={'Allow': 'POST'})


@router.post('/mcp')
async def mcp_post(request: Request):
    if not bool(getattr(config, 'MCP_ENABLE', True)):
        return JSONResponse({'error': 'MCP 已关闭（MCP_ENABLE=False）'}, status_code=404)

    try:
        identity = await resolve_mcp_identity(request)
    except ApiError as exc:
        return JSONResponse(
            {'error': 'unauthorized', 'message': str(exc.key)},
            status_code=401,
            headers={'WWW-Authenticate': 'Bearer realm="einkviews-mcp"'})

    # 频率限制：按账号/环境密钥计数；0 = 不限（与全站限流同一开关语义）
    limit = int(getattr(config, 'MCP_RATE_PER_MINUTE', 0) or 0)
    if limit > 0:
        from modules.utils.rate_limiter import check_scoped
        scope = identity['account_id'] if identity['account_id'] is not None else 'env'
        allowed, _ = await check_scoped(f'mcp:{scope}', limit, 60)
        if not allowed:
            return JSONResponse(
                _error(None, -32000, f'调用过于频繁，每分钟最多 {limit} 次'),
                status_code=429)

    try:
        body = await request.json()
    except Exception:
        return JSONResponse(_error(None, -32700, 'Parse error：请求体不是合法 JSON'), status_code=400)
    if isinstance(body, list):
        return JSONResponse(_error(None, -32600, '不支持 JSON-RPC 批量请求'), status_code=400)
    if not isinstance(body, dict) or body.get('jsonrpc') != '2.0' \
            or not isinstance(body.get('method'), str):
        mid = body.get('id') if isinstance(body, dict) else None
        return JSONResponse(_error(mid, -32600, 'Invalid Request'), status_code=400)

    mid = body.get('id')
    method = body['method']
    params = body.get('params') if isinstance(body.get('params'), dict) else {}
    is_notification = ('id' not in body) or mid is None

    # 通知类消息（无 id）不需要响应体：按 Streamable HTTP 规范回 202
    if method.startswith('notifications/'):
        return Response(status_code=202)
    if method == 'ping':
        return JSONResponse(_result(mid, {}))
    if method == 'initialize':
        requested = params.get('protocolVersion')
        version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS \
            else LATEST_PROTOCOL_VERSION
        return JSONResponse(_result(mid, {
            'protocolVersion': version,
            'capabilities': {'tools': {'listChanged': False}},
            'serverInfo': {
                'name': 'einkviews',
                'version': str(getattr(request.app, 'version', '') or ''),
            },
            'instructions': SERVER_INSTRUCTIONS,
        }))
    if method == 'tools/list':
        return JSONResponse(_result(mid, {'tools': tool_catalog()}))
    if method == 'tools/call':
        name = params.get('name')
        arguments = params.get('arguments')
        if arguments is None:
            arguments = {}
        if not isinstance(name, str) or name not in TOOLS:
            return JSONResponse(_error(mid, -32602, f'Unknown tool: {name}'))
        if not isinstance(arguments, dict):
            return JSONResponse(_error(mid, -32602, 'arguments 必须是 JSON 对象'))

        ctx = {
            'app': request.app,
            'account_id': identity['account_id'],
            'group_id': identity['group_id'],
            'account_name': identity['name'],
            'source': identity['source'],
            'user': identity.get('user'),
            'token': identity.get('token') or '',
            'base_url': str(request.base_url),
        }
        started = time.perf_counter()
        is_error = False
        try:
            content = await TOOLS[name]['handler'](ctx, arguments)
        except ApiError as exc:
            is_error = True
            content = [{'type': 'text', 'text': t(exc.key, 'zh-CN', **exc.fmt)}]
        except Exception as exc:
            is_error = True
            plog.exception(f'MCP 工具 {name} 执行失败')
            content = [{'type': 'text', 'text': f'服务端错误: {exc}'}]
        await asyncio.to_thread(_audit, request, ctx, name, arguments, not is_error)
        from modules.utils import metrics as _metrics
        _metrics.incr('mcp_tool_calls')
        if is_error:
            _metrics.incr('mcp_tool_errors')
        plog.info(f'MCP tool={name} ok={not is_error} '
                  f'elapsed_ms={round((time.perf_counter() - started) * 1000, 1)}')
        if is_notification:
            return Response(status_code=202)
        return JSONResponse(_result(mid, {'content': content, 'isError': is_error}))

    return JSONResponse(_error(mid, -32601, f'Method not found: {method}'))