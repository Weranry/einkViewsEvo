"""邮件的持久化层：发件队列、验证码、账号查询所需的轻量 SQL。

所有写入都经 `modules.database.core._exec`，与项目其它模块共用同一条写连接与
全局写锁；读查询走只读连接池。时间一律按 UTC 字符串存，与 SQLite 的
`datetime('now')` 同一口径。
"""
import datetime
import hashlib
import hmac
import secrets

from modules.database.core import _exec


def utc_now_str():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def expiry_str(minutes):
    """未来 N 分钟的 UTC 时间字符串"""
    deadline = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=minutes)
    return deadline.strftime('%Y-%m-%d %H:%M:%S')


# ---- 验证码 ----

def hash_code(code):
    """6 位数字验证码加随机盐后存哈希；明文只出现在邮件里。"""
    salt = secrets.token_hex(8)
    digest = hashlib.sha256((salt + str(code)).encode('utf-8')).hexdigest()
    return f'{salt}:{digest}'


def verify_code_hash(code, stored):
    try:
        salt, digest = str(stored or '').split(':', 1)
    except ValueError:
        return False
    calc = hashlib.sha256((salt + str(code)).encode('utf-8')).hexdigest()
    return hmac.compare_digest(calc, digest)


def create_code(account_id, email, purpose, code_hash, expires_at, request_ip=''):
    """登记一条验证码；同账号同用途的旧验证码立即作废。"""
    _exec(
        "UPDATE email_verification_codes SET consumed_at = datetime('now')"
        " WHERE account_id = ? AND purpose = ? AND consumed_at = ''",
        (int(account_id), purpose), commit=True,
    )
    return _exec(
        'INSERT INTO email_verification_codes'
        ' (account_id, email, purpose, code_hash, expires_at, request_ip)'
        ' VALUES (?, ?, ?, ?, ?, ?)',
        (int(account_id), email or '', purpose, code_hash, expires_at, request_ip or ''),
        commit=True,
    )


def latest_code(account_id, purpose):
    return _exec(
        'SELECT * FROM email_verification_codes'
        " WHERE account_id = ? AND purpose = ? AND consumed_at = ''"
        ' ORDER BY id DESC LIMIT 1',
        (int(account_id), purpose), fetch_one=True,
    )


def increment_code_attempts(code_id):
    _exec(
        'UPDATE email_verification_codes SET attempts = attempts + 1 WHERE id = ?',
        (int(code_id),), commit=True,
    )


def consume_code(code_id):
    return _exec(
        "UPDATE email_verification_codes SET consumed_at = datetime('now')"
        ' WHERE id = ? AND consumed_at = \'\'',
        (int(code_id),), commit=True, rowcount=True,
    )


def last_code_at(account_id, purpose):
    row = _exec(
        'SELECT created_at FROM email_verification_codes'
        ' WHERE account_id = ? AND purpose = ? ORDER BY id DESC LIMIT 1',
        (int(account_id), purpose), fetch_one=True,
    )
    return row['created_at'] if row else ''


def count_recent_codes(account_id, purpose, hours=24):
    row = _exec(
        'SELECT COUNT(*) AS cnt FROM email_verification_codes'
        " WHERE account_id = ? AND purpose = ? AND created_at >= datetime('now', ?)",
        (int(account_id), purpose, f'-{max(1, int(hours))} hours'), fetch_one=True,
    )
    return int(row['cnt']) if row else 0


# ---- 发件队列 ----

def enqueue(to_email, subject, body_text, body_html='', kind='', account_id=0,
            dedupe_key='', sensitive=0):
    """入队一封邮件；`dedupe_key` 非空时由唯一索引保证只入队一次。"""
    to_email = (to_email or '').strip()
    if not to_email or '@' not in to_email:
        return 0
    # rowcount 区分「真正入队」与「被 dedupe_key 唯一索引忽略」，调用方据此判断是否需要提示
    return _exec(
        'INSERT OR IGNORE INTO mail_outbox'
        ' (to_email, subject, body_text, body_html, kind, account_id, dedupe_key, sensitive)'
        ' VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        (to_email, str(subject or '')[:300], body_text or '', body_html or '',
         kind or '', int(account_id or 0), dedupe_key or '', 1 if sensitive else 0),
        commit=True, rowcount=True,
    )


def claim_pending(limit=10):
    """领取待发邮件：先查再逐条条件更新，多实例下只有一个能拿到同一条。"""
    rows = _exec(
        'SELECT id, to_email, subject, body_text, body_html, kind, account_id,'
        ' sensitive, attempts FROM mail_outbox'
        " WHERE status = 'pending'"
        " AND (next_attempt_at = '' OR next_attempt_at <= datetime('now'))"
        ' ORDER BY id LIMIT ?',
        (max(1, int(limit)),), fetch_all=True,
    )
    claimed = []
    for row in rows or []:
        changed = _exec(
            "UPDATE mail_outbox SET status = 'sending' WHERE id = ? AND status = 'pending'",
            (row['id'],), commit=True, rowcount=True,
        )
        if changed:
            claimed.append(row)
    return claimed


def mark_sent(mail_id, sensitive=0):
    # 验证码 / 账号列表这类敏感正文发送完即清空，避免队列里长期留明文
    if sensitive:
        _exec(
            "UPDATE mail_outbox SET status = 'sent', sent_at = datetime('now'),"
            " body_text = '', body_html = '', last_error = '' WHERE id = ?",
            (int(mail_id),), commit=True,
        )
        return
    _exec(
        "UPDATE mail_outbox SET status = 'sent', sent_at = datetime('now'),"
        " last_error = '' WHERE id = ?",
        (int(mail_id),), commit=True,
    )


def mark_failed(mail_id, error, attempts, max_attempts=3, sensitive=0):
    """记一次失败：未达上限回退 pending 并按次数退避，达到上限置 failed。

    敏感正文（验证码 / 账号列表）在最终失败时也清空，避免永久留在队列里。
    """
    attempts = int(attempts or 0)
    final = attempts >= max(1, int(max_attempts))
    if final:
        if sensitive:
            _exec(
                "UPDATE mail_outbox SET status = 'failed', attempts = ?, last_error = ?,"
                " next_attempt_at = '', body_text = '', body_html = '' WHERE id = ?",
                (attempts, str(error or '')[:500], int(mail_id)), commit=True,
            )
            return
        _exec(
            "UPDATE mail_outbox SET status = 'failed', attempts = ?, last_error = ?,"
            " next_attempt_at = '' WHERE id = ?",
            (attempts, str(error or '')[:500], int(mail_id)), commit=True,
        )
        return
    backoff = min(300, 30 * max(1, attempts))
    _exec(
        "UPDATE mail_outbox SET status = 'pending', attempts = ?, last_error = ?,"
        " next_attempt_at = datetime('now', ?) WHERE id = ?",
        (attempts, str(error or '')[:500], f'+{backoff} seconds', int(mail_id)), commit=True,
    )


def retry(mail_id):
    # 敏感正文在最终失败时会被清空，清空后不允许重试（否则会发出一封空邮件）
    return _exec(
        "UPDATE mail_outbox SET status = 'pending', attempts = 0, last_error = '',"
        " next_attempt_at = '' WHERE id = ? AND status = 'failed'"
        " AND (sensitive = 0 OR body_text <> '' OR body_html <> '')",
        (int(mail_id),), commit=True, rowcount=True,
    )


def list_recent(limit=50, status=''):
    limit = min(max(int(limit or 50), 1), 200)
    if status:
        return _exec(
            'SELECT id, to_email, subject, kind, account_id, status, attempts,'
            ' last_error, sensitive, created_at, sent_at FROM mail_outbox'
            ' WHERE status = ? ORDER BY id DESC LIMIT ?',
            (status, limit), fetch_all=True,
        )
    return _exec(
        'SELECT id, to_email, subject, kind, account_id, status, attempts,'
        ' last_error, sensitive, created_at, sent_at FROM mail_outbox'
        ' ORDER BY id DESC LIMIT ?',
        (limit,), fetch_all=True,
    )


def counts():
    rows = _exec(
        'SELECT status, COUNT(*) AS cnt FROM mail_outbox GROUP BY status',
        fetch_all=True,
    )
    out = {'pending': 0, 'sending': 0, 'sent': 0, 'failed': 0}
    for row in rows or []:
        out[row['status']] = int(row['cnt'])
    return out


def recent_for_email(email, kind, seconds):
    """该邮箱在最近 N 秒内是否已收过同类邮件（用于冷却，避免邮件轰炸）。"""
    row = _exec(
        'SELECT 1 FROM mail_outbox WHERE to_email = ? COLLATE NOCASE AND kind = ?'
        " AND created_at >= datetime('now', ?) LIMIT 1",
        (email or '', kind or '', f'-{max(1, int(seconds))} seconds'), fetch_one=True,
    )
    return row is not None


def purge_old(days=30):
    deleted = _exec(
        "DELETE FROM mail_outbox WHERE status IN ('sent', 'failed')"
        " AND COALESCE(NULLIF(sent_at, ''), created_at) < datetime('now', ?)",
        (f'-{max(1, int(days))} days',), commit=True, rowcount=True,
    )
    # 验证码只保留最近 7 天，已用/过期的没必要长期留在库里
    _exec(
        "DELETE FROM email_verification_codes WHERE created_at < datetime('now', '-7 days')",
        commit=True,
    )
    return deleted
