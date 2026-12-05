"""邮件模板：中英文由 i18n 注册表提供，这里只负责拼装。

邮件没有请求上下文，语言取面板配置的 `LANG`（auto 时回落中文）。
所有变量都经过 HTML 转义；纯文本版本保留换行，便于不支持 HTML 的客户端阅读。
"""
import html

from modules.i18n.registry import current_lang, t


def _lang():
    try:
        return current_lang()
    except Exception:
        return 'zh-CN'


def _site_url(settings):
    return str(settings.get('MAIL_SITE_URL') or '').strip().rstrip('/')


def _login_url(settings):
    base = _site_url(settings)
    return f'{base}/login' if base else ''


def _footer(lang):
    return t('mail.tpl.footer', lang)


def _html_body(text):
    escaped = html.escape(str(text or '')).replace('\n', '<br>')
    return ('<div style="font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\','
            'Roboto,Helvetica,Arial,sans-serif;font-size:14px;line-height:1.75;'
            'color:#222;background:#fff;padding:4px 0">' + escaped + '</div>')


def reset_code(settings, account_name, code, ttl_minutes):
    lang = _lang()
    subject = t('mail.tpl.reset_subject', lang, site='eInkViews')
    body = t('mail.tpl.reset_body', lang, account=account_name, code=code,
             minutes=ttl_minutes)
    return subject, body, _html_body(f'{body}\n\n{_footer(lang)}')


def account_list(settings, accounts):
    lang = _lang()
    subject = t('mail.tpl.account_list_subject', lang, site='eInkViews')
    items = []
    for acct in accounts:
        if acct.get('pending_review'):
            status = t('mail.account_status_pending', lang)
        elif acct.get('enabled'):
            status = t('mail.account_status_enabled', lang)
        else:
            status = t('mail.account_status_disabled', lang)
        items.append(t('mail.tpl.account_list_item', lang,
                       name=acct.get('name', ''), uid=acct.get('uid') or '-',
                       status=status))
    body = t('mail.tpl.account_list_body', lang,
             items='\n'.join(items) or t('mail.tpl.account_list_empty', lang))
    text = f'{body}\n\n{_footer(lang)}'
    return subject, text, _html_body(text)


def _url_line(settings, lang):
    url = _login_url(settings)
    return t('mail.tpl.site_line', lang, url=url) if url else ''


def register_pending(settings, account_name):
    lang = _lang()
    subject = t('mail.tpl.register_pending_subject', lang)
    body = t('mail.tpl.register_pending_body', lang, account=account_name,
             url_line=_url_line(settings, lang))
    text = f'{body}\n\n{_footer(lang)}'
    return subject, text, _html_body(text)


def register_approved(settings, account_name):
    lang = _lang()
    subject = t('mail.tpl.register_approved_subject', lang)
    body = t('mail.tpl.register_approved_body', lang, account=account_name,
             url_line=_url_line(settings, lang))
    text = f'{body}\n\n{_footer(lang)}'
    return subject, text, _html_body(text)


def quota_alert(settings, account_name, used, limit, period, threshold):
    lang = _lang()
    period_label = t(f'user.period_{period}', lang)
    subject = t('mail.tpl.quota_subject', lang, site='eInkViews')
    body = t('mail.tpl.quota_body', lang, account=account_name, used=used,
             limit=limit, period=period_label, threshold=threshold)
    text = f'{body}\n\n{_footer(lang)}'
    return subject, text, _html_body(text)


def expiry_warning(settings, account_name, expires_on, days_left):
    lang = _lang()
    subject = t('mail.tpl.expiry_warning_subject', lang, site='eInkViews')
    body = t('mail.tpl.expiry_warning_body', lang, account=account_name,
             expires_on=expires_on, days=days_left)
    text = f'{body}\n\n{_footer(lang)}'
    return subject, text, _html_body(text)


def expiry_done(settings, account_name, group_name=''):
    lang = _lang()
    subject = t('mail.tpl.expiry_done_subject', lang, site='eInkViews')
    body = t('mail.tpl.expiry_done_body', lang, account=account_name,
             group=group_name or t('mail.tpl.expiry_done_nogroup', lang))
    text = f'{body}\n\n{_footer(lang)}'
    return subject, text, _html_body(text)


def test_mail(settings, admin_name):
    lang = _lang()
    subject = t('mail.tpl.test_subject', lang)
    body = t('mail.tpl.test_body', lang, admin=admin_name or '-')
    text = f'{body}\n\n{_footer(lang)}'
    return subject, text, _html_body(text)
