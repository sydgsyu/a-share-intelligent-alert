"""Shared publication-time validation for push-worthy news."""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

DEFAULT_ZONES = {
    "Asia/Shanghai": ZoneInfo("Asia/Shanghai"),
    "Asia/Singapore": ZoneInfo("Asia/Singapore"),
    "America/New_York": ZoneInfo("America/New_York"),
}


def parse_published(value, default_timezone="Asia/Shanghai"):
    """Parse RSS/email dates, ISO timestamps and common Chinese feed timestamps."""
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    normalized = (raw.replace("年", "-").replace("月", "-")
                  .replace("日", " ").replace("/", "-"))
    parsed = None
    try:
        parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
    except ValueError:
        pass
    if parsed is None:
        try:
            parsed = parsedate_to_datetime(raw)
        except (TypeError, ValueError, OverflowError):
            pass
    if parsed is None:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
                    "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%m-%d %H:%M:%S"):
            try:
                candidate = datetime.strptime(normalized, fmt)
                if fmt.startswith("%m-"):
                    candidate = candidate.replace(year=datetime.now().year)
                parsed = candidate
                break
            except ValueError:
                continue
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=DEFAULT_ZONES.get(default_timezone, timezone.utc))
    return parsed


def is_fresh_published(value, now, max_age_hours=96,
                       default_timezone="Asia/Shanghai", future_tolerance_minutes=15):
    published = parse_published(value, default_timezone=default_timezone)
    if published is None:
        return False
    current = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    age = current.astimezone(timezone.utc) - published.astimezone(timezone.utc)
    return timedelta(minutes=-future_tolerance_minutes) <= age <= timedelta(hours=max_age_hours)


def filter_fresh_news(items, timestamp_key, now, max_age_hours=96,
                      default_timezone="Asia/Shanghai"):
    fresh, stale, unknown = [], 0, 0
    for item in items:
        value = item.get(timestamp_key)
        if not value or not str(value).strip() or parse_published(value, default_timezone) is None:
            unknown += 1
        elif is_fresh_published(value, now, max_age_hours, default_timezone):
            fresh.append(item)
        else:
            stale += 1
    return fresh, stale, unknown
