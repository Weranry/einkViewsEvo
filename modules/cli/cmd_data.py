"""`db` / `acct` / `code`：库维护与账号、激活码的批量操作。"""
import os
import sqlite3
import time

from modules.cli import context, out


# ---------------------------------------------------------------- 数据库

def cmd_db_info(args):
    context.ensure_db()
    from modules.database import core
    path = context.db_path()
    conn = core._get_conn()
    size = os.path.getsize(path) if os.path.isfile(path) else 0
    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
        "ORDER BY name").fetchall()]
    integrity = conn.execute('PRAGMA integrity_check').fetchone()[0]
    out.kv([('path', path),
            ('size', out.human_size(size)),
            ('tables', len(tables)),
            ('integrity', integrity),
            ('journal', conn.execute('PRAGMA journal_mode').fetchone()[0]),
            ('page_size', conn.execute('PRAGMA page_size').fetchone()[0])])
    print()
    out.rows([[name] for name in tables], indent='  ')
    return 0 if integrity == 'ok' else 1


def cmd_db_backup(args):
    context.ensure_db()
    src_path = context.db_path()
    target = getattr(args, 'out', None) or os.path.join(
        context.root(), 'data', 'backup-%s.db' % time.strftime('%Y%m%d-%H%M%S'))
    target = target if os.path.isabs(target) else os.path.join(context.root(), target)
    if os.path.exists(target):
        out.fail('目标已存在：%s' % target)
        return 1
    os.makedirs(os.path.dirname(target) or '.', exist_ok=True)
    src = sqlite3.connect(src_path)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    out.done('已备份到 %s（%s）' % (target, out.human_size(os.path.getsize(target))))
    return 0


def cmd_db_vacuum(args):
    context.ensure_db()
    from modules.database import core
    before = os.path.getsize(context.db_path())
    core._get_conn().execute('VACUUM')
    after = os.path.getsize(context.db_path())
    out.done('VACUUM 完成：%s → %s（省下 %s）'
             % (out.human_size(before), out.human_size(after),
                out.human_size(max(0, before - after))))
    return 0


# ---------------------------------------------------------------- 账号

def _account(name):
    from modules.database import accounts
    row = accounts.get_account_by_name(name)
    if row is None:
        out.fail('没有这个账号：%s' % name)
    return row


def cmd_acct_list(args):
    context.ensure_db()
    from modules.database import accounts, groups
    rows = accounts.get_all_accounts()
    group_names = {g['id']: g.get('name') or str(g['id']) for g in groups.get_all_groups()}
    items = []
    for row in rows:
        state = '待审核' if row.get('pending_review') else ('启用' if row.get('enabled') else '禁用')
        items.append([row.get('id'), row.get('name') or '',
                      group_names.get(row.get('group_id'), str(row.get('group_id') or '-')),
                      state, row.get('expires_on') or '不过期'])
    out.rows(items, head=['id', 'name', 'group', 'state', 'expires'])
    print()
    out.kv([('total', len(rows))])
    return 0


def _set_account(name, enabled):
    row = _account(name)
    if row is None:
        return 1
    from modules.database import accounts
    accounts.set_accounts_enabled([row['id']], bool(enabled))
    out.done('账号 %s 已%s' % (name, '启用' if enabled else '禁用'))
    return 0


def cmd_acct_enable(args):
    return _set_account(args.name, True)


def cmd_acct_disable(args):
    return _set_account(args.name, False)


def cmd_acct_passwd(args):
    row = _account(args.name)
    if row is None:
        return 1
    if not args.yes:
        out.note('将重置 %s 的登录口令，确认请加 -y' % args.name)
        return 2
    import getpass
    try:
        password = getpass.getpass('新口令: ')
    except (EOFError, KeyboardInterrupt):
        print()
        return 1
    if not password:
        out.fail('口令为空，已取消')
        return 2
    from modules.database import accounts
    accounts.set_account_password(row['id'], password)
    out.done('账号 %s 的口令已重置' % args.name)
    return 0


# ---------------------------------------------------------------- 激活码

def cmd_code_list(args):
    context.ensure_db()
    from modules.database import activations, groups
    group_names = {g['id']: g.get('name') or str(g['id']) for g in groups.get_all_groups()}
    rows = activations.list_codes()
    items = []
    for row in rows:
        status = activations.code_status(row)
        items.append([str(row.get('code'))[:16],
                      group_names.get(row.get('group_id'), str(row.get('group_id') or '-')),
                      '%s / %s' % (row.get('used_count', 0), row.get('max_uses') or '不限'),
                      row.get('expires_on') or '不过期',
                      '启用' if row.get('enabled') else '停用',
                      status if isinstance(status, str) else ''])
    out.rows(items, head=['code', 'group', 'used', 'expires', 'state', 'note'])
    print()
    out.kv([('total', len(rows))])
    return 0


def cmd_code_revoke(args):
    context.ensure_db()
    from modules.database import activations
    row = activations.get_code_by_code(args.code)
    if row is None:
        out.fail('没有这个激活码')
        return 1
    activations.set_code_enabled(row['id'], False)
    out.done('激活码已停用：%s' % str(args.code)[:16])
    return 0