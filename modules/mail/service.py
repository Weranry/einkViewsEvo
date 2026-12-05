"""业务侧通知入口：业务代码只调用这里，不直接拼 SQL / 连 SMTP。

每个入口都吞掉自身异常：邮件是旁路能力，不能因为它让注册、改密、额度判定
这些主流程失败。真正发送由 worker 线程完成。
"""
from modules.mail import sender, store, templates
from modules.mail.settings import feature_enabled, get_settings


def _guard(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception:
        try:
            from modules.utils import plog
            plog.exception('邮件通知入队失败')
        except Exception:
            pass
        return False


def _account_contact(account_id):
    from modules.database.accounts import get_account_contact
    return get_account_contact(account_id)


def notify_reset_code(account, code, ttl_minutes):
    """找回密码验证码；account 至少含 id / name / email。"""
    if not feature_enabled('MAIL_FEATURE_RESET_CODE'):
        return False
    if not account or not account.get('email'):
        return False
    settings = get_settings()
    subject, text, body_html = templates.reset_code(
        settings, account.get('name', ''), code, ttl_minutes)

    def _do():
        return store.enqueue(
            account.get('email'), subject, text, body_html,
            kind='reset_code', account_id=account.get('id'), sensitive=1)
    return bool(_guard(_do))


def notify_account_list(email, accounts):
    """忘记账号：把该邮箱下的账号列表发到该邮箱（不含验证码）。"""
    if not feature_enabled('MAIL_FEATURE_ACCOUNT_LIST'):
        return False
    if not accounts:
        return False
    settings = get_settings()
    subject, text, body_html = templates.account_list(settings, accounts)

    def _do():
        return store.enqueue(email, subject, text, body_html,
                             kind='account_list', sensitive=1)
    return bool(_guard(_do))


def notify_registration_pending(account):
    if not feature_enabled('MAIL_FEATURE_REGISTER_REVIEW'):
        return False
    if not account or not account.get('email'):
        return False
    settings = get_settings()
    subject, text, body_html = templates.register_pending(settings, account.get('name', ''))

    def _do():
        return store.enqueue(account.get('email'), subject, text, body_html,
                             kind='register_pending', account_id=account.get('id'))
    return bool(_guard(_do))


def notify_registration_approved(account):
    """账号审核通过（启用）时通知；去重键保证同一账号只发一次。"""
    if not feature_enabled('MAIL_FEATURE_REGISTER_REVIEW'):
        return False
    if account and not account.get('email') and account.get('id'):
        # 批量启用的行自带 email；这里兜住只传了 id / name 的调用方
        contact = _account_contact(account.get('id'))
        if contact:
            merged = dict(contact)
            for key, value in account.items():
                if key == 'email' and not value:
                    continue
                merged[key] = value
            account = merged
    if not account or not account.get('email'):
        return False
    settings = get_settings()
    subject, text, body_html = templates.register_approved(settings, account.get('name', ''))
    account_id = account.get('id')

    def _do():
        return store.enqueue(
            account.get('email'), subject, text, body_html,
            kind='register_approved', account_id=account_id,
            dedupe_key=f'register_approved:{account_id}')
    return bool(_guard(_do))


def notify_quota_alert(account_id, used, limit, period, threshold, period_start):
    """额度跨过阈值时通知账号邮箱；同一周期同一阈值只发一次。"""
    if not feature_enabled('MAIL_FEATURE_QUOTA_ALERT'):
        return False
    account = _account_contact(account_id)
    if not account or not account.get('email'):
        return False
    settings = get_settings()
    subject, text, body_html = templates.quota_alert(
        settings, account.get('name', ''), used, limit, period, threshold)

    def _do():
        return store.enqueue(
            account.get('email'), subject, text, body_html,
            kind='quota_alert', account_id=account_id,
            dedupe_key=f'quota:{account_id}:{period_start}:{threshold}')
    return bool(_guard(_do))


def notify_expiry_warning(account, days_left):
    """权限到期前提醒；同一账号同一到期日同一提前天数只发一次。"""
    if not feature_enabled('MAIL_FEATURE_EXPIRY_ALERT'):
        return False
    if not account or not account.get('email') or not account.get('expires_on'):
        return False
    settings = get_settings()
    subject, text, body_html = templates.expiry_warning(
        settings, account.get('name', ''), account.get('expires_on'), days_left)

    def _do():
        return store.enqueue(
            account.get('email'), subject, text, body_html,
            kind='expiry_warning', account_id=account.get('id'),
            dedupe_key=f"expiry_warning:{account.get('id')}:{account.get('expires_on')}:{days_left}")
    return bool(_guard(_do))


def notify_expiry_done(account_id, group_name='', expires_on=''):
    """权限已到期（含转入回落组）；同一到期日只发一次。"""
    if not feature_enabled('MAIL_FEATURE_EXPIRY_ALERT'):
        return False
    account = _account_contact(account_id)
    if not account or not account.get('email'):
        return False
    settings = get_settings()
    subject, text, body_html = templates.expiry_done(
        settings, account.get('name', ''), group_name)

    def _do():
        key = f'expiry_done:{account_id}:{expires_on or account.get("expires_on") or ""}'
        return store.enqueue(
            account.get('email'), subject, text, body_html,
            kind='expiry_done', account_id=account_id, dedupe_key=key)
    return bool(_guard(_do))


def send_test(to_email, admin_name=''):
    """测试发信：同步执行并返回真实 SMTP 结果（面板按钮需要即时反馈）。"""
    settings = get_settings()
    if not settings.get('MAIL_ENABLE'):
        return False, 'mail.err_disabled'
    subject, text, body_html = templates.test_mail(settings, admin_name)
    return sender.send_mail(settings, to_email, subject, text, body_html)
