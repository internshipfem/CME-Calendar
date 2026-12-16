import calendar as pycal
import re
from datetime import date, datetime, time, timedelta
from typing import Any, Dict, List, Optional, Tuple

import pytz
from dateutil import parser as dateutil_parser
from dateutil.rrule import DAILY, FR, MO, MONTHLY, SA, SU, TH, TU, WE, WEEKLY, YEARLY, rrule

from .parser import (
    MONTHS,
    RE_WITHOUT_BOOKING,
    WEEKDAY_MAP,
    WEEKDAYS,
    time_expr_to_minutes,
)
from .schema import ACTION_SCHEMA, ALLOWED_ACTIONS, WRITE_ACTIONS

WEEKDAY_INDEX: Dict[str, int] = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}

RRULE_FREQ_MAP = {
    "daily": DAILY,
    "weekly": WEEKLY,
    "monthly": MONTHLY,
    "yearly": YEARLY,
}

RRULE_CODE_TO_INDEX = {
    "MO": 0,
    "TU": 1,
    "WE": 2,
    "TH": 3,
    "FR": 4,
    "SA": 5,
    "SU": 6,
}

RRULE_CODE_TO_WEEKDAY_CONST = {
    "MO": MO,
    "TU": TU,
    "WE": WE,
    "TH": TH,
    "FR": FR,
    "SA": SA,
    "SU": SU,
}


def build_recurring_rule_string(
    freq: str,
    interval: Optional[int] = None,
    weekdays: Optional[List[str]] = None,
) -> str:
    iv = interval or 1
    if iv == 1 and (not weekdays or (freq == "weekly" and len(weekdays) == 1)):
        return freq
    parts = [f"FREQ={freq.upper()}"]
    if iv > 1:
        parts.append(f"INTERVAL={iv}")
    if weekdays:
        parts.append(f"BYDAY={','.join(weekdays)}")
    return ";".join(parts)


def _phrase_grounded_in_text(expr: str, user_text: str, context: Optional[Dict[str, Any]] = None) -> bool:
    e = expr.strip().lower()
    u = user_text.lower()
    if e in u:
        return True
    if context:
        ctx_str = " ".join(
            str(v).lower()
            for v in (context.get("last_event_title"), context.get("last_date_expr"))
            if v
        )
        if e in ctx_str:
            return True
    # Allow normalized time digits (e.g. "10:00 AM" from "10 AM") only if digits exist and no fake YYYY
    if re.search(r"\b20\d{2}\b", e) and not re.search(r"\b20\d{2}\b", u):
        return False
    m_on_hour = re.match(r"^(\d{1,2}):00(?::00)?\s*(am|pm)?$", e)
    if m_on_hour:
        hr = m_on_hour.group(1)
        ampm = m_on_hour.group(2) or ""
        if re.search(rf"\b{re.escape(hr)}\s*{re.escape(ampm)}\b", u):
            return True
    digits = re.findall(r"\d+", e)
    if digits and all(d in u for d in digits):
        return True
    return False


def validate_payload_schema(payload: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    if not isinstance(payload, dict):
        return ["payload_not_object"]

    expected_keys = set(ACTION_SCHEMA["required"])
    actual_keys = set(payload.keys())
    unexpected = actual_keys - expected_keys
    missing = expected_keys - actual_keys
    if unexpected:
        errors.append(f"unexpected_fields:{sorted(unexpected)}")
    if missing:
        errors.append(f"missing_fields:{sorted(missing)}")

    if payload.get("action") not in ALLOWED_ACTIONS:
        errors.append(f"disallowed_action:{payload.get('action')!r}")

    str_fields = (
        "title", "date_expr", "start_time_expr", "end_time_expr",
        "calendar_name", "recurrence_freq", "recurrence_until_expr",
        "target_query", "target_date_expr", "target_time_expr",
        "delete_mode", "location", "description", "time_window", "clarification",
    )
    for f in str_fields:
        v = payload.get(f)
        if v is not None and not isinstance(v, str):
            errors.append(f"invalid_type:{f}")

    for f in ("duration_minutes", "recurrence_interval", "recurrence_count"):
        v = payload.get(f)
        if v is not None and (isinstance(v, bool) or not isinstance(v, int)):
            errors.append(f"invalid_type:{f}")

    if payload.get("all_day") is not None and not isinstance(payload.get("all_day"), bool):
        errors.append("invalid_type:all_day")

    rw = payload.get("recurrence_weekdays")
    if rw is not None:
        if not isinstance(rw, list) or not all(x in RRULE_CODE_TO_INDEX for x in rw):
            errors.append("invalid_type:recurrence_weekdays")

    rf = payload.get("recurrence_freq")
    if rf is not None and rf not in ("daily", "weekly", "monthly", "yearly"):
        errors.append(f"invalid_recurrence_freq:{rf!r}")

    dm = payload.get("delete_mode")
    if dm is not None and dm not in ("this_occurrence", "this_and_following", "entire_series"):
        errors.append(f"invalid_delete_mode:{dm!r}")

    return errors


def resolve_single_date(expr: str, ref_local: datetime) -> Optional[date]:
    s = expr.strip().lower()
    today = ref_local.date()

    if s in ("today", "tonight"):
        return today
    if s == "tomorrow":
        return today + timedelta(days=1)
    if s == "day after tomorrow":
        return today + timedelta(days=2)
    if s in ("end of the month", "end of month"):
        last_day = pycal.monthrange(today.year, today.month)[1]
        return date(today.year, today.month, last_day)

    m_rel = re.match(r"^(this|next)?\s*(" + "|".join(WEEKDAYS) + r")$", s)
    if m_rel:
        prefix = m_rel.group(1)
        wd_idx = WEEKDAY_INDEX[m_rel.group(2)]
        cur_idx = today.weekday()
        days_ahead = (wd_idx - cur_idx) % 7
        if prefix == "next":
            # "next <weekday>": upcoming occurrence; if today is that weekday, +7
            if days_ahead == 0:
                days_ahead = 7
        elif prefix is None and days_ahead == 0:
            # Bare weekday on same weekday means next week's occurrence
            days_ahead = 7
        return today + timedelta(days=days_ahead)

    # Explicit ISO YYYY-MM-DD
    if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        try:
            return datetime.strptime(s, "%Y-%m-%d").date()
        except ValueError:
            return None

    # Explicit Month DD(, YYYY) or DD Month( YYYY) or DD/MM/YYYY
    try:
        cleaned = re.sub(r"(\d+)(st|nd|rd|th)\b", r"\1", expr.strip(), flags=re.IGNORECASE)
        parsed_dt = dateutil_parser.parse(cleaned, default=datetime(today.year, today.month, today.day))
        has_year = bool(re.search(r"\b\d{4}\b", cleaned))
        res_date = parsed_dt.date()
        if not has_year and res_date < today - timedelta(days=1):
            # Roll to next year if month/day already passed this year
            try:
                res_date = date(today.year + 1, res_date.month, res_date.day)
            except ValueError:
                pass
        return res_date
    except (ValueError, TypeError, OverflowError):
        return None


def resolve_date_range(expr: str, ref_local: datetime) -> Optional[Tuple[date, date]]:
    s = expr.strip().lower()
    today = ref_local.date()

    if s == "this week":
        monday = today - timedelta(days=today.weekday())
        return monday, monday + timedelta(days=6)
    if s == "next week":
        monday = today - timedelta(days=today.weekday()) + timedelta(days=7)
        return monday, monday + timedelta(days=6)
    if s == "this weekend":
        sat = today + timedelta(days=(5 - today.weekday()) % 7)
        return sat, sat + timedelta(days=1)
    if s == "next weekend":
        sat = today + timedelta(days=(5 - today.weekday()) % 7 + 7)
        return sat, sat + timedelta(days=1)
    if s == "this month":
        last_day = pycal.monthrange(today.year, today.month)[1]
        return date(today.year, today.month, 1), date(today.year, today.month, last_day)

    m_rng = re.match(r"^(.+?)\s+(?:to|through|until|-)\s+(.+)$", expr.strip(), re.IGNORECASE)
    if m_rng:
        d1 = resolve_single_date(m_rng.group(1), ref_local)
        d2 = resolve_single_date(m_rng.group(2), ref_local)
        if d1 and d2:
            if d2 < d1:
                return None
            return d1, d2
        return None

    single = resolve_single_date(expr, ref_local)
    if single:
        return single, single
    return None


def _minutes_to_time(minutes: int) -> time:
    return time(hour=(minutes // 60) % 24, minute=minutes % 60)


def validate_and_resolve(
    user_text: str,
    payload: Dict[str, Any],
    source: str,
    meta: Optional[Dict[str, Any]] = None,
    context: Optional[Dict[str, Any]] = None,
    reference_now: Optional[datetime] = None,
    tz_name: str = "Asia/Kolkata",
) -> Dict[str, Any]:
    """Strict semantic validation + deterministic timezone-aware temporal resolution."""
    meta = dict(meta or {})
    tz = pytz.timezone(tz_name)
    if reference_now is None:
        ref_local = datetime.now(tz)
    elif reference_now.tzinfo is None:
        ref_local = tz.localize(reference_now)
    else:
        ref_local = reference_now.astimezone(tz)

    schema_errors = validate_payload_schema(payload)
    if schema_errors:
        return {
            "valid": False,
            "status": "needs_clarification",
            "errors": schema_errors,
            "clarification": "Could not verify structured action fields safely. Please rephrase your request.",
            "payload": payload,
            "resolved": {},
            "metadata": meta,
        }

    action = payload["action"]
    if source == "python" and action not in ("clarify", "general_response") and payload.get("clarification"):
        missing_list: List[str] = []
        if action == "create_event" and not payload.get("all_day"):
            if not payload.get("date_expr") and not payload.get("recurrence_freq"):
                missing_list.append("date_expr")
            if not payload.get("start_time_expr"):
                missing_list.append("start_time_expr")
            if not payload.get("end_time_expr") and payload.get("duration_minutes") is None:
                missing_list.append("duration_or_end")
        return {
            "valid": False,
            "status": "needs_clarification",
            "errors": ["parser_flagged_clarification"],
            "missing": missing_list,
            "clarification": payload["clarification"],
            "payload": payload,
            "resolved": {},
            "metadata": meta,
        }

    errors: List[str] = []

    # Grounding checks for Gemma-proposed outputs
    if source == "gemma":
        for df in ("date_expr", "target_date_expr", "recurrence_until_expr"):
            val = payload.get(df)
            if val and not _phrase_grounded_in_text(val, user_text, context):
                errors.append(f"invented_date:{df}={val!r}")
        for tf in ("start_time_expr", "end_time_expr", "target_time_expr"):
            val = payload.get(tf)
            if val and not _phrase_grounded_in_text(val, user_text, context):
                errors.append(f"invented_time:{tf}={val!r}")
        cal_val = payload.get("calendar_name")
        if cal_val and not _phrase_grounded_in_text(cal_val, user_text, context):
            errors.append(f"invented_calendar:{cal_val!r}")

        if RE_WITHOUT_BOOKING.search(user_text) and action in WRITE_ACTIONS:
            errors.append(f"read_only_violation:{action}")

        if action == "delete_event":
            tq = payload.get("target_query")
            td = payload.get("target_date_expr")
            if not (tq and _phrase_grounded_in_text(tq, user_text, context)) and not td:
                errors.append("unverified_gemma_delete_target")

    # Contradiction checks (NEVER silently drop contradictory parameters)
    if payload.get("all_day") is True and any([
        payload.get("start_time_expr"),
        payload.get("end_time_expr"),
        payload.get("duration_minutes") is not None,
    ]):
        errors.append("contradictory_all_day_with_times")

    s_min = time_expr_to_minutes(payload.get("start_time_expr"))
    e_min = time_expr_to_minutes(payload.get("end_time_expr"))
    dur = payload.get("duration_minutes")

    if payload.get("start_time_expr") and s_min is None:
        errors.append(f"unparseable_start_time:{payload.get('start_time_expr')!r}")
    if payload.get("end_time_expr") and e_min is None:
        errors.append(f"unparseable_end_time:{payload.get('end_time_expr')!r}")
    if dur is not None and (dur <= 0 or dur > 24 * 60):
        errors.append(f"invalid_duration_minutes:{dur}")

    if s_min is not None and e_min is not None:
        if e_min <= s_min:
            errors.append("contradictory_time_range_end_before_start")
        elif dur is not None and (e_min - s_min) != dur:
            errors.append("contradictory_duration_vs_time_range")

    if payload.get("recurrence_count") is not None and payload.get("recurrence_until_expr"):
        errors.append("contradictory_recurrence_count_and_until")

    if payload.get("recurrence_interval") is not None and (
        payload["recurrence_interval"] < 1 or payload["recurrence_interval"] > 365
    ):
        errors.append("invalid_recurrence_interval")

    if errors:
        if "contradictory_time_range_end_before_start" in errors:
            clar_msg = "End time must be after start time. Please verify the intended time range."
        elif "contradictory_all_day_with_times" in errors:
            clar_msg = "You specified both 'all-day' and specific times/duration. Should this event be all-day or timed?"
        else:
            clar_msg = f"Could not validate request safely ({', '.join(errors)}). Please clarify the exact details."
        return {
            "valid": False,
            "status": "needs_clarification",
            "errors": errors,
            "clarification": clar_msg,
            "payload": payload,
            "resolved": {},
            "metadata": meta,
        }

    # Resolve temporal values deterministically per action
    resolved: Dict[str, Any] = {"timezone": tz_name}

    if action == "clarify":
        return {
            "valid": True,
            "status": "needs_clarification",
            "errors": [],
            "clarification": payload.get("clarification") or "Please clarify your calendar request.",
            "payload": payload,
            "resolved": resolved,
            "metadata": meta,
        }

    if action == "general_response":
        return {
            "valid": True,
            "status": "general_response",
            "errors": [],
            "clarification": payload.get("clarification") or "I can help with your calendar.",
            "payload": payload,
            "resolved": resolved,
            "metadata": meta,
        }

    if action == "create_event":
        missing: List[str] = []
        if not payload.get("title"):
            missing.append("title")
        if not payload.get("date_expr") and not payload.get("recurrence_freq"):
            missing.append("date_expr")
        if not payload.get("all_day"):
            if s_min is None:
                missing.append("start_time_expr")
            if e_min is None and dur is None:
                missing.append("duration_or_end")

        if missing:
            return {
                "valid": False,
                "status": "needs_clarification",
                "errors": [f"missing_{m}" for m in missing],
                "missing": missing,
                "clarification": payload.get("clarification") or f"Please provide the missing details: {', '.join(missing)}.",
                "payload": payload,
                "resolved": resolved,
                "metadata": meta,
            }

        # Resolve start date
        if payload.get("date_expr"):
            d_obj = resolve_single_date(payload["date_expr"], ref_local)
            if not d_obj:
                return {
                    "valid": False,
                    "status": "needs_clarification",
                    "errors": [f"unparseable_date:{payload['date_expr']!r}"],
                    "clarification": f"I could not parse the date '{payload['date_expr']}'. Please use a clearer date.",
                    "payload": payload,
                    "resolved": resolved,
                    "metadata": meta,
                }
        elif payload.get("recurrence_weekdays"):
            # Anchor recurring series on the earliest upcoming matching weekday
            days_ahead = min(
                (RRULE_CODE_TO_INDEX[c] - ref_local.date().weekday()) % 7
                for c in payload["recurrence_weekdays"]
            )
            d_obj = ref_local.date() + timedelta(days=days_ahead)
        else:
            d_obj = ref_local.date()

        if payload.get("all_day"):
            start_utc = datetime.combine(d_obj, time(0, 0), tzinfo=pytz.utc)
            end_utc = start_utc
        else:
            eff_dur = dur if dur is not None else (e_min - s_min)
            start_local = tz.localize(datetime.combine(d_obj, _minutes_to_time(s_min)))
            end_local = start_local + timedelta(minutes=eff_dur)
            start_utc = start_local.astimezone(pytz.utc)
            end_utc = end_local.astimezone(pytz.utc)

        resolved["start_utc"] = start_utc
        resolved["end_utc"] = end_utc

        # Resolve recurrence
        if payload.get("recurrence_freq"):
            freq = payload["recurrence_freq"]
            iv = payload.get("recurrence_interval") or 1
            wds = payload.get("recurrence_weekdays")
            resolved["recurring_rule"] = build_recurring_rule_string(freq, iv, wds)

            if payload.get("recurrence_until_expr"):
                u_date = resolve_single_date(payload["recurrence_until_expr"], ref_local)
                if not u_date:
                    return {
                        "valid": False,
                        "status": "needs_clarification",
                        "errors": [f"unparseable_until:{payload['recurrence_until_expr']!r}"],
                        "clarification": f"Could not parse recurrence end date '{payload['recurrence_until_expr']}'.",
                        "payload": payload,
                        "resolved": resolved,
                        "metadata": meta,
                    }
                u_local = tz.localize(datetime.combine(u_date, time(23, 59, 59)))
                resolved["recurrence_until_utc"] = u_local.astimezone(pytz.utc)
            elif payload.get("recurrence_count"):
                cnt = payload["recurrence_count"]
                bywd = [RRULE_CODE_TO_WEEKDAY_CONST[c] for c in wds] if wds else None
                occs = list(rrule(RRULE_FREQ_MAP[freq], interval=iv, byweekday=bywd, dtstart=start_utc, count=cnt))
                if occs:
                    resolved["recurrence_until_utc"] = occs[-1]

    elif action == "schedule_in_free_slot":
        if not payload.get("date_expr"):
            return {
                "valid": False,
                "status": "needs_clarification",
                "errors": ["missing_date_expr"],
                "clarification": "Which date should I look for an open slot on?",
                "payload": payload,
                "resolved": resolved,
                "metadata": meta,
            }
        d_obj = resolve_single_date(payload["date_expr"], ref_local)
        if not d_obj:
            return {
                "valid": False,
                "status": "needs_clarification",
                "errors": [f"unparseable_date:{payload['date_expr']!r}"],
                "clarification": f"I could not parse the date '{payload['date_expr']}'.",
                "payload": payload,
                "resolved": resolved,
                "metadata": meta,
            }
        resolved["target_date"] = d_obj
        resolved["duration_minutes"] = dur or 30
        resolved["time_window"] = (payload.get("time_window") or "").lower() or None

    elif action == "check_availability":
        if not payload.get("date_expr"):
            return {
                "valid": False,
                "status": "needs_clarification",
                "errors": ["missing_date_expr"],
                "clarification": "Which date would you like me to check availability for?",
                "payload": payload,
                "resolved": resolved,
                "metadata": meta,
            }
        d_obj = resolve_single_date(payload["date_expr"], ref_local)
        if not d_obj:
            return {
                "valid": False,
                "status": "needs_clarification",
                "errors": [f"unparseable_date:{payload['date_expr']!r}"],
                "clarification": f"I could not parse the date '{payload['date_expr']}'.",
                "payload": payload,
                "resolved": resolved,
                "metadata": meta,
            }
        resolved["target_date"] = d_obj
        if s_min is not None and e_min is not None:
            resolved["window_start_utc"] = tz.localize(datetime.combine(d_obj, _minutes_to_time(s_min))).astimezone(pytz.utc)
            resolved["window_end_utc"] = tz.localize(datetime.combine(d_obj, _minutes_to_time(e_min))).astimezone(pytz.utc)
        resolved["duration_minutes"] = dur or 30
        resolved["time_window"] = (payload.get("time_window") or "").lower() or None

    elif action in ("list_events", "count_events", "detect_conflicts", "search_events"):
        if payload.get("date_expr"):
            rng = resolve_date_range(payload["date_expr"], ref_local)
            if not rng:
                return {
                    "valid": False,
                    "status": "needs_clarification",
                    "errors": [f"unparseable_date_range:{payload['date_expr']!r}"],
                    "clarification": f"I could not understand the date range '{payload['date_expr']}'.",
                    "payload": payload,
                    "resolved": resolved,
                    "metadata": meta,
                }
            d1, d2 = rng
            resolved["range_start_utc"] = tz.localize(datetime.combine(d1, time(0, 0, 0))).astimezone(pytz.utc)
            resolved["range_end_utc"] = tz.localize(datetime.combine(d2, time(23, 59, 59))).astimezone(pytz.utc)
        elif action == "list_events":
            return {
                "valid": False,
                "status": "needs_clarification",
                "errors": ["missing_date_expr"],
                "clarification": "Which date or date range should I show events for?",
                "payload": payload,
                "resolved": resolved,
                "metadata": meta,
            }

    elif action == "update_event":
        has_target = bool(payload.get("target_query") or payload.get("target_date_expr") or meta.get("resolved_event_id"))
        has_change = any([
            payload.get("date_expr"),
            s_min is not None,
            e_min is not None,
            dur is not None,
            meta.get("relative_shift_minutes") is not None,
        ])
        if not has_target or not has_change:
            return {
                "valid": False,
                "status": "needs_clarification",
                "errors": ["incomplete_update"],
                "clarification": "Please specify which event to update and the new date, time, or duration.",
                "payload": payload,
                "resolved": resolved,
                "metadata": meta,
            }
        if payload.get("target_date_expr"):
            td = resolve_single_date(payload["target_date_expr"], ref_local)
            if td:
                resolved["target_date"] = td
        if payload.get("date_expr"):
            nd = resolve_single_date(payload["date_expr"], ref_local)
            if not nd:
                return {
                    "valid": False,
                    "status": "needs_clarification",
                    "errors": [f"unparseable_new_date:{payload['date_expr']!r}"],
                    "clarification": f"Could not understand target date '{payload['date_expr']}'.",
                    "payload": payload,
                    "resolved": resolved,
                    "metadata": meta,
                }
            resolved["new_date"] = nd
        if s_min is not None:
            resolved["new_start_time"] = _minutes_to_time(s_min)
        if e_min is not None:
            resolved["new_end_time"] = _minutes_to_time(e_min)

    elif action == "delete_event":
        has_target = bool(payload.get("target_query") or payload.get("target_date_expr") or meta.get("resolved_event_id"))
        if not has_target:
            return {
                "valid": False,
                "status": "needs_clarification",
                "errors": ["missing_delete_target"],
                "clarification": "Which event would you like to delete?",
                "payload": payload,
                "resolved": resolved,
                "metadata": meta,
            }
        if payload.get("target_date_expr"):
            td = resolve_single_date(payload["target_date_expr"], ref_local)
            if td:
                resolved["target_date"] = td

    return {
        "valid": True,
        "status": "validated",
        "errors": [],
        "clarification": None,
        "payload": payload,
        "resolved": resolved,
        "metadata": meta,
    }
