"""周期性邮件提醒：权限到期预警与到期通知。

由 lifecycle 的刷盘线程（leader 分支）按周期调用；额度告警是消耗时的跨阈值
判断，不走这里。所有发送都经过 `service`，重复提醒由 `mail_outbox.dedupe_key`
兜底。
"""
import datetime
import time

from modules.mail.service import notify_expiry_done, notify_expiry_warning
from modules.mail.settings import expiry_lead_days, feature_enabled, get_settings
from modules.utils.timezone import now_in_timezone

_last_scan = 0.0
_SCAN_INTERVAL_SECONDS = 3600


def scan_expiry_alerts(force=False):
    """扫描即将到期 / 已到期但仍在原组的账号。

    刷盘线程每轮都会调到这里，但真正查库限流到每小时一次；去重键再保证同一
    到期日不会重复发信。进程重启后会立即补扫一次。
    """
    if not feature_enabled('MAIL_FEATURE_EXPIRY_ALERT'):
        return 0
    global _last_scan
    now = time.time()
    if not force and now - _last_scan < _SCAN_INTERVAL_SECONDS:
        return 0
    settings = get_settings()
    leads = expiry_lead_days(settings)
    today = now_in_timezone().date()
    horizon = today + datetime.timedelta(days=max(leads) if leads else 0)
    from modules.database.accounts import list_expiring_accounts
    # 下界回看一年：过期但仍在原组的账号（没有回落组）也要补一封「已到期」，
    # 去重键按到期日生成，不会重复发；再久远的到期记录没必要每轮扫。
    lookback = today - datetime.timedelta(days=365)
    rows = list_expiring_accounts(lookback.isoformat(), horizon.isoformat())
    _last_scan = now
    sent = 0
    for account in rows or []:
        raw = str(account.get('expires_on') or '')
        try:
            expires = datetime.date.fromisoformat(raw)
        except ValueError:
            continue
        days_left = (expires - today).days
        if days_left <= 0:
            # 有回落组的账号已由 sweep_expirations 处理并清空到期日；
            # 这里兜的是没有回落组、到期后仍留在原组的账号。
            if notify_expiry_done(account.get('id'), account.get('group_name', ''), raw):
                sent += 1
        elif days_left in leads:
            if notify_expiry_warning(account, days_left):
                sent += 1
    return sent
