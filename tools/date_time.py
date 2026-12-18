from datetime import date, datetime, timedelta
import re
from zoneinfo import ZoneInfo


_TZ_PREFIXES = (
    "Africa", "America", "Antarctica", "Arctic", "Asia",
    "Atlantic", "Australia", "Europe", "Indian", "Pacific", "Etc",
)
_TZ_RE = re.compile(
    r"\b("
    + "|".join(_TZ_PREFIXES)
    + r")/[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)?\b|\bUTC\b",
)


def extract_requested_timezone(text: str) -> str | None:
    """Return a validated IANA timezone string mentioned in *text*, or None."""
    for m in _TZ_RE.finditer(text or ""):
        cand = m.group(0).strip()
        try:
            ZoneInfo(cand)
            return cand
        except Exception:
            continue
    return None


def get_time():
    return datetime.now().strftime("%I:%M:%S %p")


def get_date():
    return datetime.now().strftime("%A, %d %B %Y")


def get_datetime():
    return datetime.now().strftime(
        "%A, %d %B %Y, %I:%M:%S %p"
    )


def _parse_anchor_date(text: str) -> date | None:
    for fmt in ("%B %d, %Y", "%B %d %Y", "%b %d, %Y", "%b %d %Y", "%Y-%m-%d"):
        m = re.search(
            r"(?:[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}|\d{4}-\d{2}-\d{2})",
            text,
        )
        if not m:
            return None
        try:
            return datetime.strptime(m.group(0).strip(), fmt).date()
        except ValueError:
            continue
    return None


def compute_date_math(user_input: str, *, now: datetime | None = None) -> str | None:
    """Compute current date/time plus explicit relative day offsets or year-end countdowns."""
    q = (user_input or "").strip()
    if not q:
        return None
    low = q.lower()
    tz_name = extract_requested_timezone(q)
    if now is not None:
        cur = now.astimezone(ZoneInfo(tz_name)) if (tz_name and now.tzinfo is not None) else now
    elif tz_name:
        cur = datetime.now(ZoneInfo(tz_name))
    else:
        cur = datetime.now()
    parts: list[str] = []

    if re.search(
        r"\b(?:current|today'?s)\s+(?:date(?:\s+and\s+time)?|time)\b|\btoday\b|\bdate\s+in\s+",
        low,
    ):
        tz_label = f" in {tz_name}" if tz_name else ""
        tz_abbr = f" {cur.strftime('%Z')}".rstrip() if cur.tzinfo is not None else ""
        stamp = f"{cur.strftime('%A, %d %B %Y, %I:%M:%S %p')}{(' ' + tz_abbr.strip()) if tz_abbr.strip() else ''}"
        parts.append(f"Current date and time{tz_label}: {stamp}")

    for m_off in re.finditer(
        r"(\d+)\s+days?\s+(from\s+(?:today|now)|after\s+[A-Za-z]+\s+\d{1,2},?\s+\d{4}|before\s+[A-Za-z]+\s+\d{1,2},?\s+\d{4}|ago)",
        q,
        re.IGNORECASE,
    ):
        n_days = int(m_off.group(1))
        tail = m_off.group(2)
        tail_low = tail.lower()
        anchor = _parse_anchor_date(tail) or cur.date()
        if tail_low.startswith(("before", "ago")):
            target = anchor - timedelta(days=n_days)
            label = f"{n_days} days before {anchor.strftime('%B %d, %Y')}"
        else:
            target = anchor + timedelta(days=n_days)
            label = f"{n_days} days from {'today' if 'today' in tail_low or 'now' in tail_low else anchor.strftime('%B %d, %Y')}"
        parts.append(f"{label}: {target.strftime('%A, %d %B %Y')}")

    if re.search(r"\bdays?\s+(?:are\s+)?left\s+(?:until|till|to|in)\s+(?:the\s+)?(?:end\s+of\s+(?:the\s+|this\s+)?year|20\d\d)\b", low):
        year_end = date(cur.year, 12, 31)
        left = (year_end - cur.date()).days
        parts.append(f"Days left until end of {cur.year}: {left} days")

    if not parts:
        return None
    return "\n".join(parts)


def test_date_time():

    print("===== DATE/TIME TEST =====")
    print("Time     :", get_time())
    print("Date     :", get_date())
    print("DateTime :", get_datetime())


if __name__ == "__main__":
    test_date_time()
