"""SMTP 发送：标准库 smtplib + email，不引入第三方依赖。

只由后台 worker 调用（测试发信除外），调用方负责把阻塞 IO 放到 worker 线程，
不要在事件循环里直接调用。
"""
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr

from modules.mail.settings import smtp_password


def _clean_header(value):
    return str(value or '').replace('\r', ' ').replace('\n', ' ').strip()


def send_mail(settings, to_email, subject, body_text, body_html=''):
    """真实发送一封邮件，返回 (是否成功, 错误信息)。"""
    host = str(settings.get('MAIL_SMTP_HOST') or '').strip()
    from_address = _clean_header(settings.get('MAIL_FROM_ADDRESS'))
    if not host:
        return False, 'SMTP host is empty'
    if not from_address or '@' not in from_address:
        return False, 'From address is empty or invalid'
    to_email = _clean_header(to_email)
    if not to_email or '@' not in to_email:
        return False, 'Recipient address is invalid'

    try:
        port = int(settings.get('MAIL_SMTP_PORT') or 587)
    except (TypeError, ValueError):
        port = 587
    security = str(settings.get('MAIL_SMTP_SECURITY') or 'starttls').lower()
    username = str(settings.get('MAIL_SMTP_USERNAME') or '')
    password = smtp_password(settings)
    from_name = _clean_header(settings.get('MAIL_FROM_NAME') or 'eInkViews')

    msg = EmailMessage()
    msg['Subject'] = _clean_header(subject)
    msg['From'] = formataddr((from_name, from_address))
    msg['To'] = to_email
    msg.set_content(body_text or '')
    if body_html:
        msg.add_alternative(body_html, subtype='html')

    client = None
    try:
        timeout = 15
        if security == 'ssl':
            client = smtplib.SMTP_SSL(host, port, timeout=timeout,
                                      context=ssl.create_default_context())
        else:
            client = smtplib.SMTP(host, port, timeout=timeout)
            client.ehlo()
            if security == 'starttls':
                client.starttls(context=ssl.create_default_context())
                client.ehlo()
        if username:
            client.login(username, password)
        client.send_message(msg)
        try:
            client.quit()
        except Exception:
            pass
        return True, ''
    except Exception as exc:
        return False, str(exc)
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
