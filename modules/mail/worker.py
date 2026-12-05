"""后台发件线程：每 5 秒领取一批待发邮件并交给 SMTP。

只在本地模式启动（Vercel 无持久库、无后台线程）。多实例下靠 `claim_pending`
的条件更新抢占同一条记录，不需要额外的 leader 选举。
"""
import threading
import time

from modules.mail import sender, store
from modules.mail.settings import get_settings

_INTERVAL_SECONDS = 5
_last_purge = 0.0
_thread = None


def process_once(max_batch=10):
    """处理一批待发邮件，返回成功发送数。SMTP 参数缺失时直接返回。"""
    settings = get_settings()
    if not settings.get('MAIL_ENABLE'):
        return 0
    if not settings.get('MAIL_SMTP_HOST') or not settings.get('MAIL_FROM_ADDRESS'):
        return 0
    try:
        max_attempts = int(settings.get('MAIL_MAX_ATTEMPTS') or 3)
    except (TypeError, ValueError):
        max_attempts = 3
    sent = 0
    for row in store.claim_pending(max_batch):
        ok, error = sender.send_mail(
            settings, row.get('to_email'), row.get('subject'),
            row.get('body_text'), row.get('body_html') or '')
        if ok:
            store.mark_sent(row['id'], row.get('sensitive'))
            sent += 1
            continue
        attempts = int(row.get('attempts') or 0) + 1
        store.mark_failed(row['id'], error, attempts, max_attempts, row.get('sensitive'))
    return sent


def _purge_occasionally(settings):
    global _last_purge
    now = time.time()
    if now - _last_purge < 3600:
        return
    _last_purge = now
    try:
        store.purge_old(int(settings.get('MAIL_OUTBOX_RETENTION_DAYS') or 30))
    except (TypeError, ValueError):
        store.purge_old(30)


def start(app):
    """启动后台线程（重复调用无副作用）。"""
    global _thread
    if _thread is not None and _thread.is_alive():
        return _thread

    def _loop():
        while not getattr(app.state, '_shutdown', False):
            try:
                settings = get_settings()
                process_once()
                _purge_occasionally(settings)
            except Exception:
                try:
                    from modules.utils import plog
                    plog.exception('邮件发送线程异常')
                except Exception:
                    pass
            time.sleep(_INTERVAL_SECONDS)

    _thread = threading.Thread(target=_loop, daemon=True)
    _thread.start()
    app.state._mail_thread = _thread
    return _thread
