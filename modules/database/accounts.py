import datetime
import re
import secrets

from modules.database.core import _exec, _hash_password, _verify_password

# ---- Account CRUD ----

_ACCOUNT_FIELDS = (
    'a.id, a.uid, a.name, a.group_id, a.description, a.enabled, a.pending_review, '
    'a.created_at, a.must_change_password, a.expires_on, a.fallback_group_id, a.email, '
    'a.login_by_name, a.login_by_uid, a.login_by_email, '
    'a.session_epoch, '
    'g.name as group_name, g.max_evkeys, g.category as group_category, '
    'g.builtin as group_builtin'
)
_ACCOUNT_FROM = 'FROM accounts a JOIN user_groups g ON a.group_id = g.id'

# 分配 uid 的唯一实现：单条语句内取「现有最大 uid + 1」，起点 10000。
# 放在 INSERT 里而不是先 SELECT 再写，是为了让并发建号也只可能撞到 idx_accounts_uid 唯一索引，
# 不会出现两个账号拿到同一个号。
_NEXT_UID_SQL = '(SELECT COALESCE(MAX(uid), 9999) + 1 FROM accounts)'


def is_numeric_identifier(value):
    """纯数字串（仅 ASCII 数字）= 保留给 uid 登录。

    账号名不允许是纯数字，否则「10000」既可能是名字也可能是编号，登录入口无法消歧。
    """
    return bool(value) and value.isascii() and value.isdigit()


# 账号名字符集：英文字母开头，之后只能跟英文字母或数字。
# 这样既排除了纯数字（UID 专属）与含 @（邮箱通道专属），也让登录入口按形态分派没有歧义。
_ACCOUNT_NAME_RE = re.compile(r'^[A-Za-z][A-Za-z0-9]*$')


def is_valid_account_name(value):
    """账号名合法形态：^[A-Za-z][A-Za-z0-9]*$。注册、管理员建号、管理员改名三处共用。"""
    return bool(value) and _ACCOUNT_NAME_RE.fullmatch(value) is not None


def _select_account(where, params):
    return _exec(f'SELECT {_ACCOUNT_FIELDS} {_ACCOUNT_FROM} WHERE {where}', params, fetch_one=True)


def get_account_by_id(account_id):
    return _select_account('a.id = ? AND a.enabled = 1', (account_id,))


def get_account_row(account_id):
    """含禁用账号的行 + 所属组的配额设定与类别（额度调整 / 会员调整等管理操作要用）。

    get_account_by_id 会过滤 enabled=1，被禁用的账号改额度时会查不到；
    这里一并带出 quota_limit / quota_period，省掉再一次查组。
    """
    return _exec(
        'SELECT a.id, a.uid, a.name, a.email, a.group_id, a.enabled, a.pending_review, '
        'a.expires_on, a.fallback_group_id, '
        'g.name AS group_name, g.quota_limit, g.quota_period, g.category AS group_category, '
        'g.builtin AS group_builtin FROM accounts a '
        'JOIN user_groups g ON a.group_id = g.id WHERE a.id = ?',
        (account_id,), fetch_one=True,
    )


def get_account_by_name(name):
    """按账号名查（不区分大小写）。`Admin` 与 `admin` 视为同一个名字。

    库里另有 lower(name) 的唯一索引兜底，这里的 NOCASE 是为了让查重与登录
    在应用层就走同一条口径（唯一索引只防新增，查不到时仍要能按任意大小写命中）。
    """
    return _select_account('a.name = ? COLLATE NOCASE AND a.enabled = 1', ((name or '').strip(),))


def account_name_exists(name):
    """注册查重：包含禁用与待审核账号。

    get_account_by_name 会过滤 enabled=1，待审核账号查不到；用户换个大小写重试时
    会直接撞 UNIQUE 约束、把数据库原始报错抛给前端，所以查重要走这一条。
    """
    return _exec('SELECT 1 FROM accounts WHERE name = ? COLLATE NOCASE',
                 ((name or '').strip(),), fetch_one=True) is not None


def get_account_by_email(email):
    """按绑定邮箱找可用账号（不区分大小写）。邮箱全局唯一，只可能命中一条。

    找回密码、邮箱登录共用这一条查询；只认 enabled=1。
    """
    email = (email or '').strip()
    if not email:
        return None
    return _select_account(
        "a.email <> '' AND a.email = ? COLLATE NOCASE AND a.enabled = 1",
        (email,),
    )


def account_email_exists(email, exclude_id=0):
    """邮箱查重（不区分大小写，空邮箱不算占用）；exclude_id 用于改邮箱时放过自己。

    包含禁用/待审核账号：库上另有部分唯一索引兜底，应用层先查一遍是为了给出可读报错。
    """
    email = (email or '').strip()
    if not email:
        return False
    return _exec(
        "SELECT 1 FROM accounts WHERE email <> '' AND email = ? COLLATE NOCASE AND id <> ?",
        (email, int(exclude_id or 0)), fetch_one=True,
    ) is not None


def get_account_contact(account_id):
    """邮件通知需要的联系方式（账号名 / 邮箱 / 当前组名）。"""
    return _exec(
        'SELECT a.id, a.uid, a.name, a.email, a.enabled, a.pending_review, a.expires_on, '
        'a.group_id, g.name AS group_name FROM accounts a '
        'JOIN user_groups g ON a.group_id = g.id WHERE a.id = ?',
        (account_id,), fetch_one=True,
    )


def list_expiring_accounts(start_on, end_on):
    """到期日在 [start_on, end_on] 内、且填了邮箱的正常账号（到期提醒用）。"""
    return _exec(
        'SELECT a.id, a.uid, a.name, a.email, a.expires_on, a.group_id, '
        'g.name AS group_name FROM accounts a '
        'JOIN user_groups g ON a.group_id = g.id '
        "WHERE a.enabled = 1 AND a.email <> '' AND a.expires_on <> '' "
        'AND a.expires_on >= ? AND a.expires_on <= ? ORDER BY a.expires_on, a.id',
        (start_on or '', end_on or ''), fetch_all=True,
    )


def get_all_accounts():
    return _exec(
        f'SELECT {_ACCOUNT_FIELDS}, '
        '(SELECT COUNT(*) FROM evkeys e WHERE e.account_id = a.id AND e.locked = 0) as evkey_count '
        f'{_ACCOUNT_FROM} ORDER BY a.id',
        fetch_all=True,
    )


def get_pending_registrations(limit=20, offset=0):
    """账号注册待审核列表。

    「允许自助注册」关掉后新注册的账号 pending_review=1、enabled=0；开关再打开时
    这些行也不清理——申请列表入口只是隐藏，历史待审核账号仍要能被管理员处理。
    """
    return _exec(
        'SELECT a.id, a.uid, a.name, a.email, a.created_at, a.group_id, '
        'g.name AS group_name FROM accounts a JOIN user_groups g ON a.group_id = g.id '
        'WHERE a.pending_review = 1 ORDER BY a.created_at DESC, a.id DESC LIMIT ? OFFSET ?',
        (max(1, min(int(limit or 20), 200)), max(0, int(offset or 0))),
        fetch_all=True,
    )


def count_pending_registrations():
    row = _exec('SELECT COUNT(*) AS n FROM accounts WHERE pending_review = 1', fetch_one=True)
    return int((row or {}).get('n') or 0)


def clear_pending_registration(account_id):
    """拒绝账号注册申请：只清待审核标记，账号本身保留为禁用状态，不删行。"""
    _exec('UPDATE accounts SET pending_review = 0 WHERE id = ? AND pending_review = 1',
          (account_id,), commit=True)


def create_account(name, password, group_id=1, description='', expires_on='',
                   fallback_group_id=0, email='', pending_review=0):
    """建账号。expires_on / fallback_group_id 只有激活码开通用得上（'' / 0 = 永久、不回落）。

    email 是「忘记密码」的唯一凭据（注册时必填，校验在路由层）。
    uid 由库自己按注册顺序发放（见 _NEXT_UID_SQL），调用方不传也不用管。
    pending_review=1 表示自助注册后等待管理员审核：账号同时必须 enabled=0（路由层负责），
    管理员启用时会把该标记清零。
    """
    pw_hash = _hash_password(password) if password else ''
    return _exec(
        'INSERT INTO accounts (name, password, email, group_id, description, expires_on,'
        f' fallback_group_id, enabled, pending_review, uid)'
        f' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, {_NEXT_UID_SQL})',
        (name, pw_hash, (email or '').strip(), group_id, description,
         expires_on or '', int(fallback_group_id or 0),
         0 if pending_review else 1, 1 if pending_review else 0),
        commit=True,
    )


def update_account(account_id, **kwargs):
    # expires_on / fallback_group_id 也在白名单里：面板的「权限记录」弹窗
    # 就是通过这个接口改组、改到期日、改回落组的（校验与记录在路由层）
    allowed = {'name', 'group_id', 'description', 'enabled',
               'expires_on', 'fallback_group_id', 'email'}
    # 启用即视为审核通过：不清掉标记，待审核账号会一直顶着「待审核」红点
    if kwargs.get('enabled'):
        kwargs['pending_review'] = 0
        allowed.add('pending_review')
    sets = {k: v for k, v in kwargs.items() if k in allowed}
    if not sets:
        return
    clauses = ', '.join(f'{k} = ?' for k in sets)
    values = list(sets.values()) + [account_id]
    _exec(f'UPDATE accounts SET {clauses} WHERE id = ?', values, commit=True)
    if 'group_id' in sets:
        # 换组可能降级：立即按新组限额锁定超额设备 / evkey，打回超额待审申请
        from modules.database.entitlements import reconcile_account_locks
        reconcile_account_locks(account_id)


def set_account_login_methods(account_id, methods):
    """更新账号自己的登录凭据开关（只允许 name / uid / email 三列）。"""
    sets = []
    values = []
    for key, enabled in (methods or {}).items():
        col = LOGIN_METHOD_COLUMNS.get(key)
        if not col:
            continue
        sets.append(f'{col} = ?')
        values.append(1 if enabled else 0)
    if not sets:
        return
    values.append(int(account_id))
    _exec(f'UPDATE accounts SET {", ".join(sets)} WHERE id = ?', values, commit=True)


def set_account_membership(account_id, group_id, expires_on='', fallback_group_id=0):
    """改账号的会员属性：落组 + 到期日 + 到期回落组（注册后自助激活用）。

    expires_on = '' 表示永久有效，fallback_group_id = 0 表示到期不转移。
    """
    _exec(
        'UPDATE accounts SET group_id = ?, expires_on = ?, fallback_group_id = ? WHERE id = ?',
        (int(group_id), expires_on or '', int(fallback_group_id or 0), account_id),
        commit=True,
    )
    from modules.database.entitlements import reconcile_account_locks
    reconcile_account_locks(account_id)


def set_account_password(account_id, password):
    """设置正式口令：同时清掉临时密码的到期标记（改密后旧临时口令立即失去资格）。

    session_epoch 自增：此前签发的所有会话 Cookie 立即作废（含「保持登录」的长效令牌）。
    返回新代次，调用方据此给自己重新签发一张有效 Cookie。
    """
    pw_hash = _hash_password(password)
    _exec(
        'UPDATE accounts SET password = ?, must_change_password = 0, temp_password_expires = \'\', '
        'session_epoch = COALESCE(session_epoch, 0) + 1 WHERE id = ?',
        (pw_hash, account_id), commit=True)
    return _current_session_epoch(account_id)


def set_account_temp_password(account_id, password, expires_at):
    """写入一次性临时密码（管理员批准找回申请时用）。

    must_change_password=1 让登录后只能进改密页；expires_at（UTC 字符串）到期后
    这个临时口令立刻失效，用户必须重新申请。正式改密会同时清掉这个标记。
    session_epoch 同样自增：重置密码必须把原主人的既有会话一并踢下线。
    """
    pw_hash = _hash_password(password)
    _exec(
        'UPDATE accounts SET password = ?, must_change_password = 1, temp_password_expires = ?, '
        'session_epoch = COALESCE(session_epoch, 0) + 1 WHERE id = ?',
        (pw_hash, expires_at, account_id), commit=True)
    return _current_session_epoch(account_id)


def _current_session_epoch(account_id):
    row = _exec('SELECT session_epoch FROM accounts WHERE id = ?', (account_id,), fetch_one=True)
    return int((row or {}).get('session_epoch') or 0)


def _utc_now_str():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


LOGIN_METHOD_COLUMNS = {
    'name': 'login_by_name',
    'uid': 'login_by_uid',
    'email': 'login_by_email',
}


def verify_account_login(identifier, password, channel=None):
    """identifier 按登录通道解释：'name' 账号名 / 'uid' 编号 / 'email' 绑定邮箱。

    通道由路由层按输入形态决定（纯数字→uid，含 @ →email，其余→name），全局开关也在
    路由层判；账号自己的对应开关在这一步过滤。这里只做对应列的查询。账号名新规则已排除
    纯数字与 @，三条通道互不重叠。
    临时密码过了有效期直接按「密码错误」处理：字符串是 UTC 的 'YYYY-MM-DD HH:MM:SS'，
    与写入时同一种格式，直接字典序比较即可。
    """
    ident = (identifier or '').strip()
    if channel is None:
        channel = 'uid' if is_numeric_identifier(ident) else ('email' if '@' in ident else 'name')
    user_col = LOGIN_METHOD_COLUMNS[channel]
    if channel == 'uid':
        where, params = f'a.uid = ? AND a.enabled = 1 AND a.{user_col} = 1', (int(ident),)
    elif channel == 'email':
        where, params = (
            f"a.email <> '' AND a.email = ? COLLATE NOCASE AND a.enabled = 1 AND a.{user_col} = 1",
            (ident,),
        )
    else:
        # 账号名不区分大小写：登录入口与 get_account_by_name 走同一口径
        where, params = (
            f'a.name = ? COLLATE NOCASE AND a.enabled = 1 AND a.{user_col} = 1',
            (ident,),
        )
    acct = _exec(
        f'SELECT {_ACCOUNT_FIELDS}, a.password, a.temp_password_expires '
        f'{_ACCOUNT_FROM} WHERE {where}',
        params, fetch_one=True,
    )
    if not acct:
        return None
    # 先判过期再算 pbkdf2：过期口令连校验都不必做
    if acct['temp_password_expires'] and acct['temp_password_expires'] <= _utc_now_str():
        return None
    if not _verify_password(password, acct['password']):
        return None
    del acct['password']
    del acct['temp_password_expires']
    return acct


def verify_account_password(account_id, password):
    """校验某账号的当前口令（改密前要求先验证旧密码）。

    只认 enabled = 1 的账号：已禁用账号即便会话还没过期，也不该能继续改密。
    """
    row = _exec('SELECT password FROM accounts WHERE id = ? AND enabled = 1',
                (account_id,), fetch_one=True)
    if not row or not _verify_password(password or '', row['password']):
        return False
    return True


def delete_account(account_id):
    _exec('DELETE FROM accounts WHERE id = ?', (account_id,), commit=True)


def default_admin_account_id():
    """建库时自动生成的那个管理账号（内置管理组里最早创建的一个）。

    账号名可以随便改，所以不能按名字认；id 自增不复用，取内置管理组的最小 id
    就是它。删掉它等于把后台的兜底入口一并删掉，删除接口据此拦截。
    """
    row = _exec(
        'SELECT MIN(a.id) AS id FROM accounts a JOIN user_groups g ON a.group_id = g.id '
        "WHERE g.builtin = 1 AND g.category = 'admin'",
        fetch_one=True,
    )
    return row['id'] if row and row['id'] is not None else None


def default_admin_needs_password_change():
    """内置管理账号是否还在用建库时的初始口令（must_change_password=1）。

    只给启动摘要用：这条口令是公开写在代码里的，机器部署完一直没人登录面板改，它就一直有效。
    账号名可改，所以仍按 id 认（见 default_admin_account_id）；查不到账号返回 False。
    """
    account_id = default_admin_account_id()
    if account_id is None:
        return False
    row = _exec('SELECT must_change_password FROM accounts WHERE id = ?',
                (account_id,), fetch_one=True)
    return bool(row and row['must_change_password'])


def is_setup_required():
    """系统是否尚未完成初始化 = 内置管理账号还在用建库时的公开初始口令。

    只有本地模式（dev/prod）用得上：Vercel 侧数据库被停用，这里直接返回 False，
    不与 app.py 的精简链路发生关系。库还没建好/被占用时按「已初始化」放行——
    门禁是为了提示，不该因为一次读库异常把整个站挡在门外。
    """
    from modules.database.core import is_db_available
    if not is_db_available():
        return False
    try:
        return default_admin_needs_password_change()
    except Exception:
        return False


def get_account_count():
    row = _exec('SELECT COUNT(*) as cnt FROM accounts WHERE enabled = 1', fetch_one=True)
    return row['cnt'] if row else 0


def count_accounts_in_group(group_id):
    row = _exec('SELECT COUNT(*) as cnt FROM accounts WHERE group_id = ?', (group_id,), fetch_one=True)
    return row['cnt'] if row else 0


def get_evkey_count():
    row = _exec('SELECT COUNT(*) as cnt FROM evkeys WHERE locked = 0', fetch_one=True)
    return row['cnt'] if row else 0


# ---- 批量操作（面板多选后一次提交，避免逐条发请求） ----

def _id_placeholders(ids):
    return ','.join('?' for _ in ids)


def update_accounts_group(account_ids, group_id):
    if not account_ids:
        return
    _exec(
        f'UPDATE accounts SET group_id = ? WHERE id IN ({_id_placeholders(account_ids)})',
        [group_id] + list(account_ids), commit=True,
    )
    from modules.database.entitlements import reconcile_account_locks
    for account_id in account_ids:
        reconcile_account_locks(account_id)


def set_accounts_enabled(account_ids, enabled):
    if not account_ids:
        return
    if enabled:
        # 启用即视为审核通过：待审核标记一并清掉（批量启用就是审批入口）
        _exec(
            f'UPDATE accounts SET enabled = 1, pending_review = 0 '
            f'WHERE id IN ({_id_placeholders(account_ids)})',
            list(account_ids), commit=True,
        )
        return
    _exec(
        f'UPDATE accounts SET enabled = 0 WHERE id IN ({_id_placeholders(account_ids)})',
        list(account_ids), commit=True,
    )


def delete_accounts(account_ids):
    if not account_ids:
        return
    _exec(
        f'DELETE FROM accounts WHERE id IN ({_id_placeholders(account_ids)})',
        list(account_ids), commit=True,
    )


def has_accounts():
    row = _exec('SELECT COUNT(*) as cnt FROM accounts', fetch_one=True)
    return (row['cnt'] if row else 0) > 0


# ---- Evkey CRUD ----

def get_account_by_evkey(evkey):
    return _exec(
        "SELECT a.id, a.name, a.group_id, a.description, a.enabled, a.created_at, "
        "g.name as group_name, g.max_evkeys, g.category as group_category, "
        "g.builtin as group_builtin, e.id as evkey_id "
        "FROM evkeys e JOIN accounts a ON e.account_id = a.id "
        "JOIN user_groups g ON a.group_id = g.id "
        "WHERE e.evkey = ? AND a.enabled = 1 AND e.enabled = 1 AND e.locked = 0",
        (evkey,), fetch_one=True,
    )


def is_evkey_locked(evkey):
    """该 evkey 是否存在且处于超额锁定状态（用于鉴权时区分「锁定」与「无效」）。"""
    row = _exec('SELECT locked FROM evkeys WHERE evkey = ?', (evkey,), fetch_one=True)
    return bool(row and int(row.get('locked') or 0))


def get_evkeys_for_account(account_id):
    """账号可见的 evkey 列表：超额锁定并隐藏的 evkey 不在列表中返回。"""
    return _exec(
        'SELECT * FROM evkeys WHERE account_id = ? AND locked = 0 ORDER BY id',
        (account_id,), fetch_all=True,
    )


def count_evkeys_for_account(account_id):
    """账号当前可用（未锁定）的 evkey 数（含被禁用的）。

    持有上限看的是"占用名额"，禁用只是停用、名额仍占着——否则禁用一下就能
    再申请一个，上限形同虚设。只有删除才释放名额；降级后超出上限的 evkey
    会被锁定隐藏，不再计入可用数量（它们也不允许再创建新的）。
    """
    row = _exec('SELECT COUNT(*) as cnt FROM evkeys WHERE account_id = ? AND locked = 0',
                (account_id,), fetch_one=True)
    return row['cnt'] if row else 0


def new_evkey():
    """生成一个 evkey（32 位十六进制），全局唯一生成方式集中在这里"""
    return secrets.token_hex(16)


def create_evkey(account_id, evkey, description=''):
    return _exec(
        'INSERT INTO evkeys (account_id, evkey, description) VALUES (?, ?, ?)',
        (account_id, evkey, description), commit=True,
    )


def delete_evkey(evkey_id):
    """删除 evkey；删的是未锁定的 key 时，按添加时间解锁一个被锁定的 key。

    删锁定的 key 不释放可用名额，因此不触发解锁。
    """
    row = _exec('SELECT id, account_id, locked FROM evkeys WHERE id = ?',
                (evkey_id,), fetch_one=True) or {}
    _exec('DELETE FROM evkeys WHERE id = ?', (evkey_id,), commit=True)
    if row and row.get('account_id') and not int(row.get('locked') or 0):
        from modules.database.entitlements import reconcile_account_evkeys
        reconcile_account_evkeys(int(row['account_id']))


def toggle_evkey(evkey_id, enabled):
    _exec('UPDATE evkeys SET enabled = ? WHERE id = ?', (int(enabled), evkey_id), commit=True)