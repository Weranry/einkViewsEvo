"""内容策略的库表读写（policies 表）。

所有策略 SQL 只写在这一处：策略路由、个人中心接口、设备取图都从这里取数。
JSON 列在出入库时互转（defaults/rules/fallback），脏数据按空值处理而不抛错——
一条损坏的策略行不该把整个账号的策略列表或某台设备的刷新打成 500。
"""
import json
import re

from modules.database.core import _exec
from modules.utils.timezone import utc_now_iso

# 策略编号（URL 第二段）：只允许字母数字下划线连字符，最长 32。
SLUG_RE = re.compile(r'^[A-Za-z0-9_-]{1,32}$')
# 每个账号的策略数量上限：策略只是规则 JSON，防的是脚本灌库而不是容量
MAX_POLICIES_PER_ACCOUNT = 50

_POLICY_UPDATABLE = {
    'slug', 'name', 'width', 'height', 'timezone',
    'defaults_json', 'rules_json', 'fallback_json', 'enabled',
}


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _load_json(text, expected_type, default):
    if isinstance(text, expected_type):
        return text
    if not text:
        return default
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return default
    return value if isinstance(value, expected_type) else default


def _row_to_policy(row):
    """库行 → 策略 dict：JSON 列解析成对象，`enabled` 转 bool，数值列转 int"""
    if not row:
        return None
    out = dict(row)
    out['defaults'] = _load_json(out.pop('defaults_json', '{}'), dict, {})
    rules = _load_json(out.pop('rules_json', '[]'), list, [])
    out['rules'] = [r for r in rules if isinstance(r, dict)]
    fallback = _load_json(out.pop('fallback_json', ''), dict, None)
    out['fallback'] = fallback if fallback and fallback.get('plugin_name') else None
    out['enabled'] = bool(out.get('enabled'))
    out['width'] = int(out.get('width') or 0)
    out['height'] = int(out.get('height') or 0)
    out['account_id'] = int(out.get('account_id') or 0)
    out['timezone'] = str(out.get('timezone') or '')
    out['slug'] = str(out.get('slug') or '')
    out['name'] = str(out.get('name') or '')
    return out


def list_policies(account_id):
    rows = _exec(
        'SELECT * FROM policies WHERE account_id = ? ORDER BY id', (account_id,), fetch_all=True)
    return [_row_to_policy(r) for r in (rows or [])]


def count_policies(account_id):
    row = _exec(
        'SELECT COUNT(*) AS n FROM policies WHERE account_id = ?', (account_id,), fetch_one=True)
    return int(row['n'] or 0) if row else 0


def get_policy(policy_id):
    try:
        policy_id = int(policy_id)
    except (TypeError, ValueError):
        return None
    if policy_id <= 0:
        return None
    row = _exec('SELECT * FROM policies WHERE id = ?', (policy_id,), fetch_one=True)
    return _row_to_policy(row)


def get_policy_by_slug(account_id, slug):
    """账号内按 slug 查（不区分大小写，与路由 /strategy/<用户名>/<策略编号> 的解析口径一致）"""
    slug = str(slug or '').strip()
    if not slug:
        return None
    row = _exec(
        'SELECT * FROM policies WHERE account_id = ? AND slug = ? COLLATE NOCASE',
        (account_id, slug), fetch_one=True)
    return _row_to_policy(row)


def slug_taken(account_id, slug, exclude_id=0):
    row = _exec(
        'SELECT id FROM policies WHERE account_id = ? AND slug = ? COLLATE NOCASE AND id != ?',
        (account_id, str(slug or '').strip(), int(exclude_id or 0)), fetch_one=True)
    return row is not None


def get_policy_by_owner_slug(owner_name, slug):
    """策略路由用：用户名（不区分大小写，且只认启用账号）+ slug → 策略行（含 owner_name）"""
    owner_name = str(owner_name or '').strip()
    slug = str(slug or '').strip()
    if not owner_name or not slug:
        return None
    row = _exec(
        'SELECT p.*, a.name AS owner_name FROM policies p '
        'JOIN accounts a ON a.id = p.account_id '
        'WHERE a.name = ? COLLATE NOCASE AND a.enabled = 1 AND p.slug = ? COLLATE NOCASE',
        (owner_name, slug), fetch_one=True)
    return _row_to_policy(row)


def create_policy(account_id, slug, name='', width=0, height=0, timezone='',
                  defaults=None, rules=None, fallback=None, enabled=1):
    return _exec(
        'INSERT INTO policies (account_id, slug, name, width, height, timezone,'
        ' defaults_json, rules_json, fallback_json, enabled)'
        ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (
            int(account_id), str(slug).strip(), str(name or '').strip(),
            int(width or 0), int(height or 0), str(timezone or '').strip(),
            _dumps(defaults or {}), _dumps(rules or []),
            _dumps(fallback) if fallback else '',
            1 if enabled else 0,
        ),
        commit=True,
    )


def update_policy(policy_id, **fields):
    """按白名单更新策略；未知键静默丢弃（与设备 store 同一口径）。

    传入的 `defaults` / `rules` / `fallback` 会先转成对应的 `*_json` 列；
    `fallback=None` 表示清空兜底。返回是否真的写了行。
    """
    sets = {}
    for key, value in fields.items():
        if key in ('defaults', 'rules', 'fallback'):
            col = f'{key}_json'
            if key == 'fallback':
                sets[col] = _dumps(value) if value else ''
            else:
                sets[col] = _dumps(value if value is not None else ({} if key == 'defaults' else []))
            continue
        if key not in _POLICY_UPDATABLE:
            continue
        sets[key] = (1 if value else 0) if key == 'enabled' else value
    if not sets:
        return False
    sets['updated_at'] = utc_now_iso()
    clauses = ', '.join(f'{k} = ?' for k in sets)
    rows = _exec(
        f'UPDATE policies SET {clauses} WHERE id = ?',
        tuple(sets.values()) + (int(policy_id),), commit=True, rowcount=True)
    return bool(rows)


def delete_policy(policy_id):
    rows = _exec(
        'DELETE FROM policies WHERE id = ?', (int(policy_id),), commit=True, rowcount=True)
    return int(rows or 0)


def count_policy_references(policy_id):
    """被多少个设备渲染项引用（删策略前检查：仍被引用则拒绝删除）"""
    row = _exec(
        "SELECT COUNT(*) AS n FROM device_tasks WHERE route_kind = 'policy' AND policy_id = ?",
        (int(policy_id),), fetch_one=True)
    return int(row['n'] or 0) if row else 0