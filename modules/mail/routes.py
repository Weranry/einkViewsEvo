"""后台邮件设置与发件记录接口（挂在 /admin 前缀下）。"""
import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from modules.admin.common import _body
from modules.errors.errors import error_response
from modules.i18n.registry import t_req
from modules.mail import service, store
from modules.mail.settings import public_settings, save_settings

router = APIRouter(tags=['mail'])

_STATUSES = ('pending', 'sending', 'sent', 'failed')


def _safe_counts():
    try:
        return store.counts()
    except Exception:
        return {'pending': 0, 'sending': 0, 'sent': 0, 'failed': 0}


@router.get('/api/mail/settings')
async def mail_get_settings():
    counts = await asyncio.to_thread(_safe_counts)
    return JSONResponse({'success': True, 'settings': public_settings(), 'queue': counts})


@router.post('/api/mail/settings')
async def mail_save_settings(request: Request):
    body = await _body(request)
    if not isinstance(body, dict):
        return error_response(t_req(request, 'msg.bad_json'), 400)
    try:
        ok, error_key, _settings = await asyncio.to_thread(save_settings, body)
    except Exception:
        return error_response(t_req(request, 'mail.save_failed'), 500)
    if not ok:
        return error_response(t_req(request, error_key), 400)
    return JSONResponse({'success': True, 'settings': public_settings(),
                         'message': t_req(request, 'mail.save_ok')})


@router.post('/api/mail/test')
async def mail_test(request: Request):
    body = await _body(request) or {}
    if not isinstance(body, dict):
        body = {}
    user = getattr(request.state, 'user', None) or {}
    to_email = (body.get('to') or user.get('email') or '').strip()
    if not to_email or '@' not in to_email:
        return error_response(t_req(request, 'mail.test_need_to'), 400)
    try:
        ok, error = await asyncio.to_thread(
            service.send_test, to_email, user.get('name', ''))
    except Exception as exc:
        ok, error = False, str(exc)
    if not ok:
        message = t_req(request, error) if str(error).startswith('mail.') \
            else t_req(request, 'mail.test_failed', error=error)
        return error_response(message, 400)
    return JSONResponse({'success': True, 'message': t_req(request, 'mail.test_ok')})


@router.get('/api/mail/outbox')
async def mail_outbox(request: Request):
    status = (request.query_params.get('status') or '').strip()
    if status not in _STATUSES:
        status = ''
    try:
        limit = int(request.query_params.get('limit', 50))
    except (TypeError, ValueError):
        limit = 50
    try:
        items = await asyncio.to_thread(store.list_recent, limit, status)
    except Exception:
        items = []
    counts = await asyncio.to_thread(_safe_counts)
    return JSONResponse({'success': True, 'items': items or [], 'counts': counts})


@router.post('/api/mail/outbox/{mail_id}/retry')
async def mail_retry(mail_id: int, request: Request):
    changed = await asyncio.to_thread(store.retry, mail_id)
    if not changed:
        return error_response(t_req(request, 'mail.retry_not_found'), 404)
    return JSONResponse({'success': True, 'message': t_req(request, 'mail.retried')})
