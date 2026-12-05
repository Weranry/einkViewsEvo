"""邮件设置：SMTP 参数与各功能开关。

设置单独存 `mail_settings` 表，不写进全局 `config_overrides`：
配置页的导出会把 `config_overrides` 整份打包，SMTP 密码不该出现在那份文件里。
"""
import os
import time

from modules.database.core import _exec, is_db_available

# 默认值即「功能存在」的唯一声明；前端按类型渲染开关 / 输入框。
DEFAULTS = {
    'MAIL_ENABLE': False,
    'MAIL_SMTP_HOST': '',
    'MAIL_SMTP_PORT': 587,
    'MAIL_SMTP_SECURITY': 'starttls',   # ssl / starttls / none
    'MAIL_SMTP_USERNAME': '',
    'MAIL_SMTP_PASSWORD': '',
    'MAIL_FROM_ADDRESS': '',
    'MAIL_FROM_NAME': 'eInkViews',
    'MAIL_SITE_URL': '',
    'MAIL_FEATURE_RESET_CODE': True,
    'MAIL_FEATURE_ACCOUNT_LIST': True,
    'MAIL_FEATURE_REGISTER_REVIEW': True,
    'MAIL_FEATURE_QUOTA_ALERT': True,
    'MAIL_FEATURE_EXPIRY_ALERT': True,
    'MAIL_QUOTA_THRESHOLDS': '80,100',
    'MAIL_EXPIRY_LEAD_DAYS': '7,3,1',
    'MAIL_ACCOUNT_LIST_MAX': 50,
    'MAIL_RESET_CODE_TTL_MINUTES': 10,
    'MAIL_RESET_CODE_MAX_ATTEMPTS': 5,
    'MAIL_RESET_CODE_COOLDOWN_SECONDS': 60,
    'MAIL_ACCOUNT_LIST_COOLDOWN_SECONDS': 600,
    'MAIL_OUTBOX_RETENTION_DAYS': 30,
    'MAIL_MAX_ATTEMPTS': 3,
}

SECURITY_MODES = ('ssl', 'starttls', 'none')
FEATURE_KEYS = (
    'MAIL_FEATURE_RESET_CODE',
    'MAIL_FEATURE_ACCOUNT_LIST',
    'MAIL_FEATURE_REGISTER_REVIEW',
    'MAIL_FEATURE_QUOTA_ALERT',
    'MAIL_FEATURE_EXPIRY_ALERT',
)
# 面板上可编辑的项（密码单独处理）；其余默认值只作为内部常量
EDITABLE_KEYS = tuple(k for k in DEFAULTS if k not in ('MAIL_SMTP_PASSWORD',))


def _coerce(key, value):
    default = DEFAULTS[key]
    if isinstance(default, bool):
        if isinstance(value, str):
            return value.strip().lower() in ('1', 'true', 'yes', 'on')
        return bool(value)
    if isinstance(default, int):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default
    return '' if value is None else str(value)


def get_settings():
    """读库并合并默认值；库不可用 / 表还没建时只返回默认值。

    这里不经过全局配置的 parse_config_value：SMTP 密码、用户名等字符串必须原样
    读回，否则密码恰好是 "true" / "123" 时会被转成 bool / int 再转回字符串而变样。
    """
    settings = dict(DEFAULTS)
    if not is_db_available():
        return settings
    try:
        rows = _exec('SELECT key, value FROM mail_settings', fetch_all=True)
    except Exception:
        return settings
    for row in rows or []:
        key = row.get('key')
        if key in DEFAULTS:
            settings[key] = _coerce(key, row.get('value'))
    return settings


# 热路径（每次额度消耗）不能每次都读一遍 mail_settings：缓存 60 秒，
# 面板保存时主动失效。发送线程与设置页仍用 get_settings() 取最新值。
_settings_cache = {'ts': 0.0, 'value': None}
_SETTINGS_CACHE_SECONDS = 60


def get_settings_cached():
    now = time.time()
    cached = _settings_cache.get('value')
    if cached is not None and now - _settings_cache.get('ts', 0) < _SETTINGS_CACHE_SECONDS:
        return cached
    settings = get_settings()
    _settings_cache['ts'] = now
    _settings_cache['value'] = settings
    return settings


def invalidate_cache():
    _settings_cache['ts'] = 0
    _settings_cache['value'] = None


def smtp_password(settings=None):
    """密码优先取面板；其次环境变量，方便部署时把密码留在环境里。"""
    settings = settings or get_settings()
    return (settings.get('MAIL_SMTP_PASSWORD') or os.environ.get('MAIL_SMTP_PASSWORD')
            or os.environ.get('SMTP_PASSWORD') or '')


def password_from_env():
    return bool(os.environ.get('MAIL_SMTP_PASSWORD') or os.environ.get('SMTP_PASSWORD'))


def public_settings():
    """接口返回用：抹掉密码明文，只告诉前端「是否已设置」。"""
    settings = get_settings()
    configured = bool(settings.get('MAIL_SMTP_PASSWORD'))
    settings.pop('MAIL_SMTP_PASSWORD', None)
    settings['MAIL_SMTP_PASSWORD_SET'] = configured
    settings['MAIL_SMTP_PASSWORD_ENV'] = password_from_env()
    return settings


def feature_enabled(feature_key):
    """功能是否可用：总开关 + SMTP 基本配置 + 单项开关。"""
    if feature_key not in FEATURE_KEYS:
        return False
    settings = get_settings_cached()
    if not settings.get('MAIL_ENABLE'):
        return False
    if not settings.get('MAIL_SMTP_HOST') or not settings.get('MAIL_FROM_ADDRESS'):
        return False
    return bool(settings.get(feature_key))


def _parse_int_list(text, minimum=1, maximum=100):
    values = []
    for piece in str(text or '').replace('，', ',').split(','):
        piece = piece.strip()
        if not piece:
            continue
        try:
            number = int(piece)
        except ValueError:
            return None
        if number < minimum or number > maximum:
            return None
        if number not in values:
            values.append(number)
    return sorted(values) if values else None


def save_settings(payload):
    """保存设置。返回 (是否成功, 错误键, 保存后的设置)。

    密码留空表示不修改；`clear_password` 为真时显式清空。启用总开关时要求
    主机 / 发件邮箱齐全，避免出现「开了但发不出去」的静默状态。
    """
    current = get_settings()
    updates = {}

    for key in EDITABLE_KEYS:
        if key not in payload:
            continue
        updates[key] = _coerce(key, payload.get(key))

    # 密码：留空不覆盖，显式 clear_password 才清空
    if payload.get('clear_password'):
        updates['MAIL_SMTP_PASSWORD'] = ''
    else:
        raw_password = payload.get('MAIL_SMTP_PASSWORD')
        if isinstance(raw_password, str) and raw_password.strip():
            updates['MAIL_SMTP_PASSWORD'] = raw_password.strip()

    merged = {**current, **updates}
    if merged.get('MAIL_ENABLE'):
        if not str(merged.get('MAIL_SMTP_HOST') or '').strip():
            return False, 'mail.err_host', current
        from_address = str(merged.get('MAIL_FROM_ADDRESS') or '').strip()
        if not from_address or '@' not in from_address:
            return False, 'mail.err_from', current
    try:
        port = int(merged.get('MAIL_SMTP_PORT'))
    except (TypeError, ValueError):
        return False, 'mail.err_port', current
    if port < 1 or port > 65535:
        return False, 'mail.err_port', current
    if merged.get('MAIL_SMTP_SECURITY') not in SECURITY_MODES:
        return False, 'mail.err_security', current
    if _parse_int_list(merged.get('MAIL_QUOTA_THRESHOLDS'), 1, 100) is None:
        return False, 'mail.err_thresholds', current
    if _parse_int_list(merged.get('MAIL_EXPIRY_LEAD_DAYS'), 0, 365) is None:
        return False, 'mail.err_lead', current

    for key, value in updates.items():
        _exec(
            'INSERT OR REPLACE INTO mail_settings (key, value, updated_at)'
            " VALUES (?, ?, datetime('now'))",
            (key, str(value)), commit=True,
        )
    invalidate_cache()
    return True, '', get_settings()


def quota_thresholds(settings=None):
    settings = settings or get_settings_cached()
    values = _parse_int_list(settings.get('MAIL_QUOTA_THRESHOLDS'), 1, 100) or [80, 100]
    return values


def expiry_lead_days(settings=None):
    settings = settings or get_settings_cached()
    values = _parse_int_list(settings.get('MAIL_EXPIRY_LEAD_DAYS'), 0, 365)
    return values if values is not None else [7, 3, 1]
