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


_TZ_ALIASES = {
    "jst": "Asia/Tokyo",
    "tokyo": "Asia/Tokyo",
    "ist": "Asia/Kolkata",
    "chennai": "Asia/Kolkata",
    "bengaluru": "Asia/Kolkata",
    "bangalore": "Asia/Kolkata",
    "mumbai": "Asia/Kolkata",
    "delhi": "Asia/Kolkata",
    "kolkata": "Asia/Kolkata",
    "pst": "America/Los_Angeles",
    "pdt": "America/Los_Angeles",
    "est": "America/New_York",
    "edt": "America/New_York",
    "gmt": "UTC",
    "london": "Europe/London",
    "bst": "Europe/London",
}


def extract_requested_timezones(text: str) -> list[str]:
    """Return ordered unique IANA timezones referenced by IANA path or common city/tz code."""
    found: list[str] = []
    for m in _TZ_RE.finditer(text or ""):
        cand = m.group(0).strip()
        try:
            ZoneInfo(cand)
            if cand not in found:
                found.append(cand)
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
            continue
    if re.search(r"\b(?:time|date|weekday|clock|local\s+time|jst|ist|utc)\b", text or "", re.IGNORECASE):
        for m_al in re.finditer(
            r"\b(" + "|".join(re.escape(k) for k in _TZ_ALIASES) + r")\b",
            text or "",
            re.IGNORECASE,
        ):
            tz = _TZ_ALIASES[m_al.group(1).lower()]
            if tz not in found:
                found.append(tz)
    return found


def extract_requested_timezone(text: str) -> str | None:
    """Return the first validated IANA timezone string mentioned in *text*, or None."""
    zones = extract_requested_timezones(text)
    return zones[0] if zones else None


def format_timezone_clocks(text: str, *, now: datetime | None = None) -> list[str]:
    """Return verified localized date/weekday/time strings for all requested timezones."""
    zones = extract_requested_timezones(text)
    if not zones:
        return []
    base_utc = (now if (now and now.tzinfo is not None) else datetime.now().astimezone()).astimezone(ZoneInfo("UTC"))
    out: list[str] = []
    for tz in zones:
        dt_loc = base_utc.astimezone(ZoneInfo(tz))
        abbr = dt_loc.strftime("%Z") or tz
        out.append(f"{tz} ({abbr}): {dt_loc.strftime('%A, %d %B %Y, %I:%M:%S %p %Z')}")
    return out


def format_timezone_offset_diff(text: str, *, now: datetime | None = None) -> str:
    """Return exact deterministic UTC offset difference between the first two requested timezones."""
    zones = extract_requested_timezones(text)
    if len(zones) >= 3 and "UTC" in zones and re.search(r"\butc\s+offset\b", text or "", re.IGNORECASE):
        non_utc = [z for z in zones if z != "UTC"]
        if len(non_utc) >= 2:
            zones = non_utc
    if len(zones) < 2:
        return ""
    base_utc = (now if (now and now.tzinfo is not None) else datetime.now().astimezone()).astimezone(ZoneInfo("UTC"))
    z1, z2 = zones[0], zones[1]
    off1 = base_utc.astimezone(ZoneInfo(z1)).utcoffset()
    off2 = base_utc.astimezone(ZoneInfo(z2)).utcoffset()
    if off1 is None or off2 is None:
        return ""
    diff_min = int((off1 - off2).total_seconds() // 60)
    abs_min = abs(diff_min)
    hrs, mins = divmod(abs_min, 60)
    span = f"{hrs}h {mins}m" if mins else f"{hrs}h"
    if diff_min == 0:
        return f"Exact Offset: {z1} and {z2} are at the same UTC offset."
    rel = "ahead of" if diff_min > 0 else "behind"
    return f"Exact Offset: {z1} is {span} {rel} {z2}."


def get_time():
    return datetime.now().strftime("%I:%M:%S %p")


def get_date():
    return datetime.now().strftime("%A, %d %B %Y")


def get_datetime():
    return datetime.now().strftime(
        "%A, %d %B %Y, %I:%M:%S %p"
    )


def _parse_anchor_date(text: str) -> date | None:
    clean = re.sub(
        r"\b(?:mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?),?\s+",
        "",
        text or "",
        flags=re.IGNORECASE,
    )
    m = re.search(
        r"(?:\d{1,2}\s+[A-Za-z]{3,9},?\s+\d{4}|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}|\d{4}-\d{2}-\d{2})",
        clean,
    )
    if not m:
        return None
    snippet = m.group(0).strip()
    for fmt in ("%d %B %Y", "%d %b %Y", "%d %B, %Y", "%d %b, %Y", "%B %d, %Y", "%B %d %Y", "%b %d, %Y", "%b %d %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(snippet, fmt).date()
        except ValueError:
            continue
    return None


def compute_date_math(user_input: str, *, now: datetime | None = None) -> str | None:
    """Compute current date/time plus explicit relative day offsets or year-end countdowns."""
    q = (user_input or "").strip()
    if not q:
        return None
    low = q.lower()
    tz_list = extract_requested_timezones(q)
    tz_name = tz_list[0] if tz_list else None
    if now is not None:
        cur = now.astimezone(ZoneInfo(tz_name)) if (tz_name and now.tzinfo is not None) else now
    elif tz_name:
        cur = datetime.now(ZoneInfo(tz_name))
    else:
        cur = datetime.now()
    parts: list[str] = []

    # Explicit time conversion: "if it is 12:12 IST on 2026-12-24, what time is it in UTC and America/New_York?"
    m_conv = re.search(
        r"\b(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(am|pm)?\s*([A-Za-z_]+/[A-Za-z0-9_+-]+|IST|JST|UTC|GMT|EST|EDT|PST|PDT|BST)\b",
        q,
        re.IGNORECASE,
    )
    if m_conv and re.search(r"\b(?:what\s+time\s+is\s+it\s+in|convert|in\s+[A-Za-z_/]+)\b", low):
        hh = int(m_conv.group(1))
        mm = int(m_conv.group(2))
        ss = int(m_conv.group(3) or 0)
        ampm = (m_conv.group(4) or "").lower()
        src_tok = m_conv.group(5)
        if ampm == "pm" and hh < 12:
            hh += 12
        elif ampm == "am" and hh == 12:
            hh = 0
        src_tz_name = _TZ_ALIASES.get(src_tok.lower(), src_tok)
        try:
            src_tz = ZoneInfo(src_tz_name)
            anchor_d = _parse_anchor_date(q) or cur.date()
            src_dt = datetime(anchor_d.year, anchor_d.month, anchor_d.day, hh, mm, ss, tzinfo=src_tz)
            targets = [z for z in tz_list if z != src_tz_name]
            if targets:
                conv_lines = [
                    f"{src_dt.strftime('%Y-%m-%d %H:%M %Z')} ({src_tz_name}) equals:"
                ]
                for tgt in targets:
                    dt_t = src_dt.astimezone(ZoneInfo(tgt))
                    conv_lines.append(f"- {tgt}: {dt_t.strftime('%Y-%m-%d %H:%M %Z')}")
                parts.append("\n".join(conv_lines))
        except (ValueError, KeyError, OSError):
            pass

    # Explicit date difference: "how many days are between 2026-01-01 and 2026-12-24?"
    m_between = re.search(
        r"\bbetween\s+(\d{4}-\d{2}-\d{2})\s+and\s+(\d{4}-\d{2}-\d{2})\b",
        q,
        re.IGNORECASE,
    )
    if m_between:
        try:
            d1 = datetime.strptime(m_between.group(1), "%Y-%m-%d").date()
            d2 = datetime.strptime(m_between.group(2), "%Y-%m-%d").date()
            diff_days = abs((d2 - d1).days)
            parts.append(f"Days between {d1.isoformat()} and {d2.isoformat()}: {diff_days} days")
        except ValueError:
            pass

    if re.search(
        r"\b(?:current|today'?s)\s+(?:date(?:\s+and\s+time)?|time)\b|\btoday\b|\b(?:date|time|weekday)\s+(?:and\s+(?:weekday|time)\s+)?in\s+",
        low,
    ):
        clocks = format_timezone_clocks(q, now=now)
        if len(clocks) > 1:
            parts.extend(f"Current date and time in {c}" for c in clocks)
        else:
            tz_label = f" in {tz_name}" if tz_name else ""
            tz_abbr = f" {cur.strftime('%Z')}".rstrip() if cur.tzinfo is not None else ""
            stamp = f"{cur.strftime('%A, %d %B %Y, %I:%M:%S %p')}{(' ' + tz_abbr.strip()) if tz_abbr.strip() else ''}"
            parts.append(f"Current date and time{tz_label}: {stamp}")

    _date_chunk = (
        r"(?:today|now|"
        r"(?:(?:mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?),?\s+)?"
        r"(?:\d{1,2}\s+[A-Za-z]{3,9},?\s+\d{4}|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}|\d{4}-\d{2}-\d{2}))"
    )
    for m_off in re.finditer(
        rf"(\d+)\s+(days?|weeks?)\s+((?:from|after|before)\s+{_date_chunk}|ago)\b",
        q,
        re.IGNORECASE,
    ):
        n_units = int(m_off.group(1))
        unit = m_off.group(2).lower()
        n_days = n_units * 7 if unit.startswith("week") else n_units
        tail = m_off.group(3)
        tail_low = tail.lower()
        anchor = _parse_anchor_date(tail) or cur.date()
        unit_label = f"{n_units} {unit}"
        if tail_low.startswith(("before", "ago")):
            target = anchor - timedelta(days=n_days)
            label = f"{unit_label} before {anchor.strftime('%A, %d %B %Y')}"
        else:
            target = anchor + timedelta(days=n_days)
            label = (
                f"{unit_label} from "
                + ("today" if ("today" in tail_low or "now" in tail_low) else anchor.strftime("%A, %d %B %Y"))
            )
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
