"""用户组降级后的超额资产锁定同步。

降级（到期归位、管理员改组、批量转移、组限额调小）后，已有资产不删除：
按添加时间从早到晚保留上限内的资产，多出来的设备 / evkey 置 `locked=1`，
列表查询会过滤掉锁定的行，设备请求返回「已锁定」，evkey 鉴权返回已锁定。

- 删除一个**未锁定**的资产释放名额后，按添加时间解锁最早被锁定的一个；
- 重新升组 / 把上限调大时按同一顺序恢复（解锁定）；
- 锁定的设备 / evkey 不占用可用名额，避免超限状态下继续新增；
- 待审的设备签入与 evkey 申请如果超出剩余名额，自动打回（保留最早提交的，
  按创建时间顺序），批准时也会按账号当前用户组复核并在超限时自动打回。

所有写操作集中在 `entitlements` 里；业务层只调用 reconcile_* 入口。
"""
import threading

from modules.database.core import _exec, _exec_many

_SYNC_LOCK = threading.RLock()
AUTO_REJECT_REASON = '超出当前用户组配额，系统自动打回'
_AUTO_REJECT_ACTOR = '系统'


def _placeholders(count):
    return ','.join('?' for _ in range(count))


def _bulk_set_locked(table, ids, locked):
    """把一批 id 的 locked 置为指定值（分块避免 SQLite 参数上限）。"""
    ids = [int(i) for i in ids or []]
    if not ids:
        return
    statements = []
    for start in range(0, len(ids), 400):
        chunk = ids[start:start + 400]
        statements.append((
            f'UPDATE {table} SET locked = ? WHERE id IN ({_placeholders(len(chunk))})',
            [int(locked)] + chunk,
        ))
    _exec_many(statements)


def _sync_table_limits(table, account_id, limit):
    """按当前用户组上限同步一张资产表的 locked 状态。

    排序口径：`created_at ASC, id ASC`（添加时间从早到晚，同秒用自增 id 兜底）。
    上限 -1 = 不限（全部解锁）；0 = 全部锁定；N = 只保留最早 N 个未锁定。
    返回本表当前可用数量与剩余名额（slots=None 表示不限）。
    """
    rows = _exec(
        f'SELECT id, locked FROM {table} WHERE account_id = ?'
        ' ORDER BY created_at ASC, id ASC',
        (account_id,), fetch_all=True,
    ) or []
    limit = int(limit)
    if limit < 0:
        keep = len(rows)
    else:
        keep = max(0, min(limit, len(rows)))
    keep_ids = {int(r['id']) for r in rows[:keep]}
    to_unlock = []
    to_lock = []
    for row in rows:
        rid = int(row['id'])
        is_locked = bool(int(row.get('locked') or 0))
        if rid in keep_ids and is_locked:
            to_unlock.append(rid)
        elif rid not in keep_ids and not is_locked:
            to_lock.append(rid)
    _bulk_set_locked(table, to_unlock, 0)
    _bulk_set_locked(table, to_lock, 1)
    slots = None if limit < 0 else max(0, limit - keep)
    return {
        'active': keep,
        'locked': len(rows) - keep,
        'unlocked': len(to_unlock),
        'locked_now': len(to_lock),
        'slots': slots,
    }


def _reject_excess_signins(account_id, slots):
    """待审设备签入超出剩余名额的部分自动打回（保留最早提交的）。"""
    if slots is None:
        return 0
    rows = _exec(
        'SELECT id FROM device_signins WHERE account_id = ? AND status = ?'
        ' ORDER BY created_at ASC, id ASC',
        (account_id, 'pending'), fetch_all=True,
    ) or []
    excess = rows[slots:] if len(rows) > slots else []
    if not excess:
        return 0
    statements = [
        (
            "UPDATE device_signins SET status = 'rejected', note = ?, admin_name = ?"
            " WHERE id = ? AND status = 'pending'",
            (AUTO_REJECT_REASON, _AUTO_REJECT_ACTOR, int(r['id'])),
        )
        for r in excess
    ]
    _exec_many(statements)
    return len(excess)


def _reject_excess_evkey_applications(account_id, slots):
    """待审 evkey 申请超出剩余名额的部分自动打回（保留最早提交的）。"""
    if slots is None:
        return 0
    rows = _exec(
        'SELECT id FROM evkey_applications WHERE account_id = ? AND status = ?'
        ' ORDER BY created_at ASC, id ASC',
        (account_id, 'pending'), fetch_all=True,
    ) or []
    excess = rows[slots:] if len(rows) > slots else []
    if not excess:
        return 0
    statements = [
        (
            "UPDATE evkey_applications SET status = 'rejected', admin_note = ?,"
            " updated_at = datetime('now') WHERE id = ? AND status = 'pending'",
            (AUTO_REJECT_REASON, int(r['id'])),
        )
        for r in excess
    ]
    _exec_many(statements)
    return len(excess)


def _invalidate_auth_cache():
    try:
        from modules.auth.auth import invalidate_auth_cache
        invalidate_auth_cache()
    except Exception:
        pass


def reconcile_account_devices(account_id):
    """同步某账号的设备锁定状态，并打回超额的待审签入。"""
    if not account_id:
        return {}
    with _SYNC_LOCK:
        acct = _exec('SELECT group_id FROM accounts WHERE id = ?', (account_id,), fetch_one=True)
        if not acct:
            return {}
        from modules.device.store import group_max_devices
        limit = group_max_devices(acct.get('group_id'))
        result = _sync_table_limits('devices', account_id, limit)
        result['signins_rejected'] = _reject_excess_signins(account_id, result.get('slots'))
        return result


def reconcile_account_evkeys(account_id):
    """同步某账号的 evkey 锁定状态，并打回超额的待审申请。"""
    if not account_id:
        return {}
    with _SYNC_LOCK:
        acct = _exec('SELECT group_id FROM accounts WHERE id = ?', (account_id,), fetch_one=True)
        if not acct:
            return {}
        from modules.database.applications import group_max_evkeys
        limit = group_max_evkeys(acct.get('group_id'))
        result = _sync_table_limits('evkeys', account_id, limit)
        result['applications_rejected'] = _reject_excess_evkey_applications(
            account_id, result.get('slots'))
        # 鉴权缓存里可能存有锁定前的 evkey 账号行，锁定/解锁后立即作废
        _invalidate_auth_cache()
        return result


def reconcile_account_locks(account_id):
    """账号换组 / 限额变化后，一次性同步设备与 evkey 的锁定状态。"""
    return {
        'devices': reconcile_account_devices(account_id),
        'evkeys': reconcile_account_evkeys(account_id),
    }


def reconcile_group_accounts(group_id):
    """用户组限额变化后，同步该组下所有账号。"""
    rows = _exec('SELECT id FROM accounts WHERE group_id = ?', (group_id,), fetch_all=True) or []
    return [reconcile_account_locks(int(r['id'])) for r in rows]


def reconcile_all_account_locks():
    """启动 / 恢复备份时兜底：把历史数据库中已经超额的资产补锁并打回超额申请。"""
    rows = _exec('SELECT id FROM accounts', fetch_all=True) or []
    return [reconcile_account_locks(int(r['id'])) for r in rows]
