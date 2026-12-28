"""内容策略的纯函数解析层：规则命中、视图选择、下一次切换时间。

数据结构（与库表 policies 一一对应，store 层负责 JSON 互转）：

    policy = {
        'timezone': '' | 'Asia/Shanghai' | '8',        # 空 = 跟随设备/站点默认时区
        'defaults': {'rotate': '', 'invert': '', 'cmode': '', 'format': ''},
        'rules': [rule, ...],
        'fallback': {'plugin_name', 'route_path', 'size', 'params'} | None,
    }
    rule = {
        'id': 'r_ab12',
        'day_type': 'all' | 'weekday' | 'weekend' | 'dates',
        'dates': ['2026-12-25', ...],   # 仅 day_type == 'dates' 使用
        'start': '08:00',               # 含，HH:MM
        'end': '12:00',                 # 不含；end < start 表示跨夜（如 22:00 → 06:00）
        'view': {'plugin_name', 'route_path', 'size', 'params'},
    }

命中优先级：指定日期(2) > 工作日/休息日(1) > 每天(0)；同优先级按列表先后。
时间段按本地时间判断（时区由调用方决定：URL 请求取策略时区，设备请求优先取设备时区，
都为空时跟随站点默认时区，与设备排期同一口径）。
"""
import datetime
import re

DAY_TYPE_ALL = 'all'
DAY_TYPE_WEEKDAY = 'weekday'
DAY_TYPE_WEEKEND = 'weekend'
DAY_TYPE_DATES = 'dates'
DAY_TYPES = (DAY_TYPE_ALL, DAY_TYPE_WEEKDAY, DAY_TYPE_WEEKEND, DAY_TYPE_DATES)

_DAY_PRIORITY = {
    DAY_TYPE_ALL: 0,
    DAY_TYPE_WEEKDAY: 1,
    DAY_TYPE_WEEKEND: 1,
    DAY_TYPE_DATES: 2,
}

_HHMM_RE = re.compile(r'^(\d{1,2}):(\d{2})$')
_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def parse_hhmm(text):
    """'HH:MM' → 当天分钟数（0..1439）；非法返回 None"""
    if not isinstance(text, str):
        return None
    m = _HHMM_RE.match(text.strip())
    if not m:
        return None
    hour, minute = int(m.group(1)), int(m.group(2))
    if hour > 23 or minute > 59:
        return None
    return hour * 60 + minute


def parse_date(text):
    """'YYYY-MM-DD' → date；非法返回 None"""
    if not isinstance(text, str):
        return None
    text = text.strip()
    if not _DATE_RE.match(text):
        return None
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        return None


def _rule_day_matches(rule, day):
    day_type = rule.get('day_type') or DAY_TYPE_ALL
    if day_type == DAY_TYPE_ALL:
        return True
    if day_type == DAY_TYPE_WEEKDAY:
        return day.weekday() < 5
    if day_type == DAY_TYPE_WEEKEND:
        return day.weekday() >= 5
    if day_type == DAY_TYPE_DATES:
        dates = rule.get('dates')
        if not isinstance(dates, (list, tuple)):
            return False
        return day.isoformat() in {str(d).strip() for d in dates}
    # 未知类型不命中（校验层会挡掉，这里对脏数据 fail-closed）
    return False


def _rule_time_matches(rule, minutes):
    start = parse_hhmm(rule.get('start'))
    end = parse_hhmm(rule.get('end'))
    if start is None or end is None:
        return False
    if start == end:
        # 起止相同按「全天」处理：校验层会拒绝保存这种规则，这里只是脏数据兜底
        return True
    if start < end:
        return start <= minutes < end
    # 跨夜：22:00 → 06:00 表示 [22:00, 24:00) ∪ [00:00, 06:00)
    return minutes >= start or minutes < end


def rule_matches(rule, local_dt):
    if not isinstance(rule, dict):
        return False
    if not _rule_day_matches(rule, local_dt.date()):
        return False
    return _rule_time_matches(rule, local_dt.hour * 60 + local_dt.minute)


def _priority(rule):
    return _DAY_PRIORITY.get(rule.get('day_type') or DAY_TYPE_ALL, -1)


def _ordered_rules(rules):
    """按「优先级降序、同优先级保持列表顺序」给出 `[(原下标, rule), ...]`"""
    indexed = list(enumerate(rules or []))
    indexed.sort(key=lambda pair: (-_priority(pair[1]) if isinstance(pair[1], dict) else 1,
                                    pair[0]))
    return indexed


def active_rule(policy, local_dt):
    """返回 `(rule, 原下标)`；都不命中返回 `(None, -1)`"""
    for index, rule in _ordered_rules(policy.get('rules')):
        if rule_matches(rule, local_dt):
            return rule, index
    return None, -1


def _active_signature(policy, local_dt):
    """当前生效目标的指纹：下标即可 —— 同一规则的不同时间点视图不变"""
    _, index = active_rule(policy, local_dt)
    return index


def select_view(policy, local_dt):
    """选出此刻生效的视图 dict；规则未命中时回落 fallback，两者都无则 None"""
    rule, _ = active_rule(policy, local_dt)
    if rule is not None:
        view = rule.get('view')
        return view if isinstance(view, dict) and view.get('plugin_name') else None
    fallback = policy.get('fallback')
    if isinstance(fallback, dict) and fallback.get('plugin_name'):
        return fallback
    return None


def next_switch_at(policy, local_dt, horizon_days=8):
    """从 `local_dt` 往后找「生效规则发生变化」的最近时刻（naive 本地时间）。

    规则只会在两类时刻切换：每天 00:00（按日期/星期匹配变化）与各规则起止时间点。
    把这些时刻列出来升序扫一遍，第一个「生效指纹与当前不同」的就是答案。
    未来 `horizon_days` 天内都不会变化（例如单条全天规则）时返回 None。
    """
    rules = [r for r in (policy.get('rules') or []) if isinstance(r, dict)]
    if not rules:
        return None  # 没有规则就永远走 fallback，不存在切换
    current = _active_signature(policy, local_dt)
    candidates = set()
    base_day = local_dt.date()
    for offset in range(0, horizon_days + 1):
        day = base_day + datetime.timedelta(days=offset)
        candidates.add(datetime.datetime.combine(day, datetime.time(0, 0)))
        for rule in rules:
            for key in ('start', 'end'):
                minutes = parse_hhmm(rule.get(key))
                if minutes is None:
                    continue
                candidates.add(datetime.datetime.combine(
                    day, datetime.time(minutes // 60, minutes % 60)))
    for cand in sorted(candidates):
        if cand <= local_dt:
            continue
        if _active_signature(policy, cand) != current:
            return cand
    return None


def tzinfo_of(value):
    """时区值 → tzinfo；支持小时偏移（'8'、'5.5'）与 IANA 名（'Asia/Shanghai'），非法返回 None"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        offset = float(text)
        return datetime.timezone(datetime.timedelta(hours=offset))
    except ValueError:
        pass
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(text)
    except Exception:
        return None


def _local_now(policy, now, tz):
    """把 `now` 落到策略的本地 naive 时间。

    - now 为 None：按 `tz`（设备时区）→ `policy.timezone` → 站点默认时区现取；
    - now 带 tzinfo：换算到上述时区（都没有时用站点默认偏移，再没有按 UTC）；
    - now 是 naive：视为已经是本地时间（单测与 `/resolve?at=` 预览用）。
    """
    if now is None:
        from modules.utils.timezone import now_in_timezone
        effective = tz if tz not in (None, '') else (policy.get('timezone') or None)
        return now_in_timezone(effective).replace(tzinfo=None)
    if now.tzinfo is None:
        return now
    tzinfo = tzinfo_of(tz if tz not in (None, '') else policy.get('timezone'))
    if tzinfo is None:
        from modules.utils.timezone import get_timezone_offset
        offset = get_timezone_offset(None)
        tzinfo = (datetime.timezone(datetime.timedelta(hours=offset))
                  if offset is not None else datetime.timezone.utc)
    return now.astimezone(tzinfo).replace(tzinfo=None)


def resolve(policy, now=None, tz=None):
    """解析策略在 `now` 时刻的目标。

    返回 `None` 表示此刻没有任何可用视图（无命中规则且无 fallback）；
    否则返回：
        rule              命中的规则 dict（走 fallback 时为 None）
        rule_id           规则 id（走 fallback 时为空串）
        from_fallback     是否走兜底
        view              目标视图 {'plugin_name','route_path','size','params'}
        now_local         解析用的本地 naive 时间
        next_switch_at    下一个切换点的本地 naive 时间，或 None（近期不变）
    """
    local = _local_now(policy, now, tz)
    rule, _ = active_rule(policy, local)
    view = select_view(policy, local)
    if view is None:
        return None
    return {
        'rule': rule,
        'rule_id': str(rule.get('id') or '') if rule is not None else '',
        'from_fallback': rule is None,
        'view': view,
        'now_local': local,
        'next_switch_at': next_switch_at(policy, local),
    }


def seconds_until(target, now_local):
    """两个 naive 本地时间之差（秒，向上取整，至少 1）；target 为 None 时返回 None"""
    if target is None:
        return None
    delta = (target - now_local).total_seconds()
    return max(1, int(delta + 0.999))