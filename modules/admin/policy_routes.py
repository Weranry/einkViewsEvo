"""账号面「内容策略」接口：CRUD / 按尺寸筛选项 / 时刻预览。

与设备接口同一口径：走登录态（`request.state.user`），只能看到与修改自己账号下的策略；
策略路由 `/strategy/<用户名>/<策略编号>` 只认策略属主本人，这里不做任何跨账号的开关。
"""
import asyncio
import datetime
import json

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from modules.admin.common import _body, _int_field, _parse_id
from modules.errors.errors import ParamError
from modules.errors.errors import error_response
from modules.i18n.registry import t_req
from modules.policy import resolver, service, store

router = APIRouter()


async def _ctx(request):
    user = getattr(request.state, 'user', None)
    if not user:
        return None, error_response(t_req(request, 'msg.need_login'), 401)
    return user, None


def _not_found(request):
    return error_response(t_req(request, 'policy.err_not_found'), 404)


async def _owner_name(user):
    """策略 URL 用的用户名：取账号表里的 name（dev 模式注入的 user.name 是 'dev'，
    与账号表里真实名字可能不同，而路由 /strategy/<用户名>/<策略编号> 是按账号表 name 匹配的）"""
    from modules.database.accounts import get_account_by_id
    try:
        account = await asyncio.to_thread(get_account_by_id, user.get('id'))
    except Exception:
        account = None
    return str((account or {}).get('name') or user.get('name') or '')


def _limits():
    from modules.generate_views.canvas_factory import sizes_payload
    from modules.generate_views.image_output import supported_formats
    from modules.generate_views.palette_mapper import CMODE_ARG_VALUES
    return {
        'max_policies': store.MAX_POLICIES_PER_ACCOUNT,
        'max_rules': service.MAX_RULES,
        'max_dates': service.MAX_DATES_PER_RULE,
        'max_dimension': service.MAX_DIMENSION,
        'day_types': list(resolver.DAY_TYPES),
        'formats': supported_formats(),
        'cmode_values': list(CMODE_ARG_VALUES),
        # 标准屏幕尺寸（策略编辑器里做预设下拉，宽高始终可手填）
        'sizes': sizes_payload(),
    }


async def _owned_policy(request, policy_id):
    """取当前账号**自有**的策略；不存在或不属于本人一律 404（不泄露存在性）"""
    user, err = await _ctx(request)
    if err:
        return None, None, err
    pid = _parse_id(policy_id)
    policy = await asyncio.to_thread(store.get_policy, pid) if pid else None
    if not policy or int(policy.get('account_id') or 0) != int(user.get('id') or 0):
        return None, None, _not_found(request)
    return user, policy, None


def _parse_at(raw):
    """预览时刻：ISO 时间（`2026-12-22T08:00`，可带时区）；空 = 现在"""
    text = str(raw or '').strip()
    if not text:
        return None
    normalized = text.replace(' ', 'T')
    if normalized.endswith(('Z', 'z')):
        normalized = normalized[:-1] + '+00:00'
    try:
        return datetime.datetime.fromisoformat(normalized)
    except ValueError:
        raise ParamError('policy.err_at')


# ======================== 端点 ========================

@router.get('/api/my/policies')
async def my_policies(request: Request):
    """我的策略列表；带 `width` + `height` 时只返回尺寸完全一致的策略（设备弹窗按屏幕尺寸筛选）"""
    user, err = await _ctx(request)
    if err:
        return err
    width = min(max(_int_field(request.query_params, 'width', 0), 0), service.MAX_DIMENSION)
    height = min(max(_int_field(request.query_params, 'height', 0), 0), service.MAX_DIMENSION)
    owner = await _owner_name(user)
    policies = await asyncio.to_thread(store.list_policies, user['id'])
    if width > 0 and height > 0:
        policies = [p for p in policies if p['width'] == width and p['height'] == height]
    return JSONResponse({
        'success': True,
        'policies': [service.policy_summary(p, owner) for p in policies],
        'limits': _limits(),
    })


@router.post('/api/my/policies')
async def create_my_policy(request: Request):
    """新建策略：校验归一化 → slug 查重 → 数量上限 → 落库"""
    user, err = await _ctx(request)
    if err:
        return err
    body = await _body(request)
    if not isinstance(body, dict):
        return error_response(t_req(request, 'msg.bad_json'), 400)
    try:
        fields = await asyncio.to_thread(service.normalize_policy_payload, body, None)
    except ParamError as exc:
        return error_response(t_req(request, exc.key, **exc.fmt), 400)
    account_id = user['id']
    if await asyncio.to_thread(store.slug_taken, account_id, fields['slug'], 0):
        return error_response(t_req(request, 'policy.err_slug_taken'), 400)
    if await asyncio.to_thread(store.count_policies, account_id) >= store.MAX_POLICIES_PER_ACCOUNT:
        return error_response(t_req(
            request, 'policy.err_limit', max=store.MAX_POLICIES_PER_ACCOUNT), 400)
    policy_id = await asyncio.to_thread(
        store.create_policy, account_id, fields['slug'], fields['name'],
        fields['width'], fields['height'], fields['timezone'], fields['defaults'],
        fields['rules'], fields['fallback'], 1 if fields['enabled'] else 0)
    policy = await asyncio.to_thread(store.get_policy, policy_id)
    return JSONResponse({
        'success': True,
        'policy': service.policy_summary(policy, await _owner_name(user)),
    })


@router.get('/api/my/policies/{policy_id}')
async def get_my_policy(policy_id: str, request: Request):
    user, policy, err = await _owned_policy(request, policy_id)
    if err:
        return err
    return JSONResponse({
        'success': True,
        'policy': service.policy_summary(policy, await _owner_name(user)),
    })


@router.put('/api/my/policies/{policy_id}')
async def update_my_policy(policy_id: str, request: Request):
    """更新策略：未传的键沿用原值；宽高改动会拿新尺寸重新校验已有规则与兜底视图"""
    user, policy, err = await _owned_policy(request, policy_id)
    if err:
        return err
    body = await _body(request)
    if not isinstance(body, dict):
        return error_response(t_req(request, 'msg.bad_json'), 400)
    try:
        fields = await asyncio.to_thread(service.normalize_policy_payload, body, policy)
    except ParamError as exc:
        return error_response(t_req(request, exc.key, **exc.fmt), 400)
    if await asyncio.to_thread(store.slug_taken, user['id'], fields['slug'], policy['id']):
        return error_response(t_req(request, 'policy.err_slug_taken'), 400)
    await asyncio.to_thread(
        store.update_policy, policy['id'],
        slug=fields['slug'], name=fields['name'], width=fields['width'],
        height=fields['height'], timezone=fields['timezone'], defaults=fields['defaults'],
        rules=fields['rules'], fallback=fields['fallback'],
        enabled=1 if fields['enabled'] else 0)
    fresh = await asyncio.to_thread(store.get_policy, policy['id'])
    return JSONResponse({
        'success': True,
        'policy': service.policy_summary(fresh, await _owner_name(user)),
    })


@router.delete('/api/my/policies/{policy_id}')
async def delete_my_policy(policy_id: str, request: Request):
    """删除策略；仍被设备渲染项引用时拒绝，避免设备端出现「渲染项指向不存在的策略」"""
    user, policy, err = await _owned_policy(request, policy_id)
    if err:
        return err
    refs = await asyncio.to_thread(store.count_policy_references, policy['id'])
    if refs > 0:
        return error_response(t_req(request, 'policy.err_in_use', n=refs), 400)
    await asyncio.to_thread(store.delete_policy, policy['id'])
    return JSONResponse({'success': True})


def _export_item(policy):
    """策略行 → 可携带的导出条目：只保留可迁移字段，不带内部 ID / 账号 / URL。"""
    return {
        'slug': policy.get('slug') or '',
        'name': policy.get('name') or '',
        'width': int(policy.get('width') or 0),
        'height': int(policy.get('height') or 0),
        'timezone': policy.get('timezone') or '',
        'defaults': policy.get('defaults') if isinstance(policy.get('defaults'), dict) else {},
        'rules': policy.get('rules') if isinstance(policy.get('rules'), list) else [],
        'fallback': policy.get('fallback') if isinstance(policy.get('fallback'), dict) else None,
        'enabled': bool(policy.get('enabled')),
    }


def _parse_export_ids(raw):
    """导出 ID 列表归一化：空表示全部；每项必须是正整数，重复项按首次出现去重。"""
    if raw is None or raw == []:
        return []
    if not isinstance(raw, list):
        raise ValueError('ids')
    out, seen = [], set()
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, (int, str)):
            raise ValueError('ids')
        try:
            pid = int(item)
        except (TypeError, ValueError):
            raise ValueError('ids')
        if pid <= 0:
            raise ValueError('ids')
        if pid not in seen:
            seen.add(pid)
            out.append(pid)
    return out


@router.post('/api/my/policies/export')
async def export_my_policies(request: Request):
    """批量导出当前账号自己的策略：不传 ids 或传空列表导出全部。

    只走登录账号归属；请求里混入他人策略 ID 时整包 404，不泄露该策略是否存在。
    导出内容是纯 JSON 附件，不含账号、内部 ID、URL 或 evkey 等字段。
    """
    user, err = await _ctx(request)
    if err:
        return err
    body = await _body(request)
    if not isinstance(body, dict):
        return error_response(t_req(request, 'msg.bad_json'), 400)
    try:
        ids = _parse_export_ids(body.get('ids'))
    except ValueError:
        return error_response(t_req(request, 'msg.bad_json'), 400)

    policies = await asyncio.to_thread(store.list_policies, user['id'])
    if ids:
        by_id = {int(p.get('id')): p for p in policies}
        if any(pid not in by_id for pid in ids):
            return _not_found(request)
        selected = [by_id[pid] for pid in ids]
    else:
        selected = policies

    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S')
    payload = {
        'format': 'einkviews.policies',
        'version': 1,
        'exported_at': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'items': [_export_item(p) for p in selected],
    }
    content = json.dumps(payload, ensure_ascii=False, indent=2)
    filename = f'einkviews-policies-{stamp}.json'
    return Response(
        content=content,
        media_type='application/json; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )


@router.get('/api/my/policy-options')
async def my_policy_options(request: Request):
    """策略编辑器的视图选项：按 `width` / `height` 过滤（规则与兜底都从这里选视图）"""
    user, err = await _ctx(request)
    if err:
        return err
    width = min(max(_int_field(request.query_params, 'width', 0), 0), service.MAX_DIMENSION)
    height = min(max(_int_field(request.query_params, 'height', 0), 0), service.MAX_DIMENSION)
    options = await service.build_view_options(request.app, user.get('group_id'), width, height)
    return JSONResponse({
        'success': True,
        'plugins': options['plugins'],
        'device_size': options['matched_size'],
        'device_width': width,
        'device_height': height,
        'size_unsupported': options['size_unsupported'],
        'limits': _limits(),
    })


@router.get('/api/my/policies/{policy_id}/resolve')
async def resolve_my_policy(policy_id: str, request: Request):
    """时刻预览：`?at=` 不传 = 现在；只解析不渲染、不扣额度。

    返回此刻命中的规则 / 目标视图 / 合成后的查询参数 / 下一个切换点，供个人中心
    与设备弹窗展示「现在会出哪张图、几点切」。
    """
    user, policy, err = await _owned_policy(request, policy_id)
    if err:
        return err
    try:
        at = _parse_at(request.query_params.get('at'))
    except ParamError as exc:
        return error_response(t_req(request, exc.key, **exc.fmt), 400)
    target = await asyncio.to_thread(service.resolve_target, policy, at, None)
    if target is None:
        return JSONResponse({
            'success': True, 'unavailable': True,
            'at': (at.isoformat(timespec='seconds') if at else ''),
            'rule_id': '', 'from_fallback': False, 'next_switch_at': '',
        })
    next_at = target['next_switch_at']
    return JSONResponse({
        'success': True,
        'unavailable': False,
        'at': target['now_local'].isoformat(timespec='seconds'),
        'rule_id': target['rule_id'],
        'from_fallback': target['from_fallback'],
        'plugin_name': target['plugin_name'],
        'route_path': target['route_path'],
        'size': target['size'],
        'query': target['query'],
        'explicit': target['explicit'],
        'view': target['view'],
        'next_switch_at': next_at.isoformat(timespec='seconds') if next_at else '',
        'enabled': bool(policy.get('enabled')),
    })