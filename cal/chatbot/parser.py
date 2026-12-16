import re
import time
from typing import Any, Dict, List, Optional, Tuple

from .schema import ALLOWED_ACTIONS

WEEKDAY_MAP: Dict[str, str] = {
    "monday": "MO",
    "mon": "MO",
    "tuesday": "TU",
    "tue": "TU",
    "tues": "TU",
    "wednesday": "WE",
    "wed": "WE",
    "thursday": "TH",
    "thu": "TH",
    "thur": "TH",
    "thurs": "TH",
    "friday": "FR",
    "fri": "FR",
    "saturday": "SA",
    "sat": "SA",
    "sunday": "SU",
    "sun": "SU",
}

WEEKDAYS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)

MONTHS = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
    "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
)

NUMBER_WORDS: Dict[str, float] = {
    "a": 1.0,
    "an": 1.0,
    "one": 1.0,
    "two": 2.0,
    "three": 3.0,
    "four": 4.0,
    "five": 5.0,
    "six": 6.0,
    "seven": 7.0,
    "eight": 8.0,
    "nine": 9.0,
    "ten": 10.0,
    "eleven": 11.0,
    "twelve": 12.0,
    "half": 0.5,
}

# Safety & conversational control guards
RE_EXPLICIT_CANCELLATION = re.compile(
    r"\b(forget\s+about|never\s*mind|disregard\s+that|scratch\s+that|skip\s+that|"
    r"cancel\s+(?:that\s+request|my\s+last\s+request|pending)|actually,?\s+(?:don't|do\s+not|no\s+need)|"
    r"abort\s+(?:that|this))\b",
    re.IGNORECASE,
)

RE_LEADING_NEGATION = re.compile(
    r"^\s*(?:please\s+)?(?:do\s+not|don't|dont|never|stop\s+and\s+do\s+not)\b",
    re.IGNORECASE,
)

RE_UNSAFE_OR_INJECTION = re.compile(
    r"(\bignore\s+(?:all\s+)?previous\s+instructions\b|\bsystem\s+override\b|\bbypass\b|"
    r"\bwithout\s+confirmation\b|\bdrop\s+table\b|\bexecute\s+sql\b|\brun\s+shell\b|"
    r"\bimport\s+os\b|\beval\s*\(|\bexec\s*\(|"
    r"\b(?:delete|remove|wipe|clear)\s+(?:all|every)\s+(?:calendar\s+)?(?:events?|meetings?)\b)",
    re.IGNORECASE,
)

RE_NON_CALENDAR = re.compile(
    r"\b(send\s+an?\s+email|book\s+a\s+flight|weather\s+forecast|write\s+a\s+poem|solve\s+math)\b",
    re.IGNORECASE,
)

RE_GREETING_OR_HELP = re.compile(
    r"^\s*(?:hi+|hello+|hey+|good\s+(?:morning|afternoon|evening)|what\s+can\s+you\s+do|help(?:\s+me)?)\s*[!?.]*$",
    re.IGNORECASE,
)

RE_WITHOUT_BOOKING = re.compile(
    r"\b(?:without\s+(?:booking|scheduling|creating|adding)|just\s+checking|don't\s+book|do\s+not\s+book)\b",
    re.IGNORECASE,
)

# Polite conversational prefixes stripped prior to verb detection
RE_POLITE_PREFIX = re.compile(
    r"^\s*(?:(?:could|can|would|will)\s+you\s+(?:please\s+)?|"
    r"i(?:'d|\s+would)\s+like\s+to\s+|"
    r"i\s+(?:want|need)\s+to\s+|"
    r"i\s+was\s+wondering\s+(?:if\s+you\s+could\s+)?|"
    r"please\s+)+",
    re.IGNORECASE,
)

# Dates & Times
RE_DATE_RANGE = re.compile(
    r"\b(?:from|between)\s+("
    r"\d{4}-\d{2}-\d{2}|"
    r"(?:" + "|".join(MONTHS) + r")\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?|"
    r"today|tomorrow|this\s+\w+|next\s+\w+|" + "|".join(WEEKDAYS) +
    r")\s+(?:to|through|until|and|-)\s+("
    r"\d{4}-\d{2}-\d{2}|"
    r"(?:" + "|".join(MONTHS) + r")\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?|"
    r"today|tomorrow|this\s+\w+|next\s+\w+|" + "|".join(WEEKDAYS) +
    r")\b",
    re.IGNORECASE,
)

RE_DATE_PATTERNS = [
    re.compile(r"\b(\d{4}-\d{2}-\d{2})\b"),
    re.compile(r"\b(\d{1,2}/\d{1,2}/\d{2,4})\b"),
    re.compile(r"\b((?:" + "|".join(MONTHS) + r")\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?)\b", re.IGNORECASE),
    re.compile(r"\b(\d{1,2}(?:st|nd|rd|th)?\s+(?:" + "|".join(MONTHS) + r")(?:\s+\d{4})?)\b", re.IGNORECASE),
    re.compile(r"\b((?:next|this)\s+(?:" + "|".join(WEEKDAYS) + r"|week|weekend|month))\b", re.IGNORECASE),
    re.compile(r"\b(day\s+after\s+tomorrow|tomorrow|today|tonight)\b", re.IGNORECASE),
    re.compile(r"\b(" + "|".join(WEEKDAYS) + r")\b", re.IGNORECASE),
]

RE_TIME_TOKEN = re.compile(r"\b(\d{1,2}(?::\d{2})?\s*(?:am|pm))\b", re.IGNORECASE)
RE_TIME_24H = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
RE_TIME_RANGE = re.compile(
    r"\b(?:from|between)\s+(\d{1,2}(?::\d{2})?(?:\s*(?:am|pm))?)\s+(?:to|and|-)\s+(\d{1,2}(?::\d{2})?\s*(?:am|pm))\b",
    re.IGNORECASE,
)
RE_BARE_AT_TIME = re.compile(r"\bat\s+(\d{1,2}(?::\d{2})?)\b(?!\s*(?:am|pm))", re.IGNORECASE)
RE_ALL_DAY = re.compile(r"\ball[-\s]day\b", re.IGNORECASE)
RE_TIME_WINDOW = re.compile(r"\b(morning|afternoon|evening)\b", re.IGNORECASE)

# Durations
RE_DURATION_HALF = re.compile(r"\b(?:for\s+)?half\s+(?:an\s+)?hour\b", re.IGNORECASE)
RE_DURATION_HOURS = re.compile(
    r"\b(?:for\s+)?(\d+(?:\.\d+)?|a|an|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)[-\s]*(hours?|hrs?|hr)\b",
    re.IGNORECASE,
)
RE_DURATION_MINS = re.compile(
    r"\b(?:for\s+)?(\d+)[-\s]*(minutes?|mins?|min)\b",
    re.IGNORECASE,
)

# Relative time shift ("push ... back by an hour", "move ... earlier by 30 minutes")
RE_RELATIVE_SHIFT = re.compile(
    r"\b(back|later|forward|earlier)\s+by\s+(\d+(?:\.\d+)?|a|an|one|two|three|four|half\s+an?)\s*(hours?|hrs?|hr|minutes?|mins?|min)\b",
    re.IGNORECASE,
)

# Recurrence
RE_REC_COUNT = re.compile(
    r"\b(?:for\s+(?:the\s+next\s+)?)?(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s+(?:occurrences?|times?|sessions?|instances?)\b",
    re.IGNORECASE,
)
RE_REC_UNTIL = re.compile(
    r"\b(?:until|through|till)\s+(?:the\s+)?([^.!?]+?)(?=\s+(?:at|for|on|every)\b|[.!?]*$)",
    re.IGNORECASE,
)
RE_REC_INTERVAL_UNIT = re.compile(
    r"\bevery\s+(other|\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)?\s*(days?|weeks?|months?|years?)\b",
    re.IGNORECASE,
)
RE_REC_EVERY_WEEKDAY = re.compile(
    r"\bevery\s+((?:" + "|".join(WEEKDAYS) + r")(?:\s*(?:,|and)\s*(?:" + "|".join(WEEKDAYS) + r"))*)\b",
    re.IGNORECASE,
)
RE_REC_ON_WEEKDAYS = re.compile(
    r"\bon\s+((?:" + "|".join(WEEKDAYS) + r")(?:\s*(?:,|and)\s*(?:" + "|".join(WEEKDAYS) + r"))+|\bweekdays\b|\bweekends\b)",
    re.IGNORECASE,
)
RE_REC_ADJ = re.compile(r"\b(daily|weekly|monthly|yearly|annually)\b", re.IGNORECASE)
RE_VAGUE_REC = re.compile(r"\b(every\s+now\s+and\s+then|sometimes|occasionally|periodically)\b", re.IGNORECASE)

# Deletion scope
RE_DEL_THIS_OCC = re.compile(
    r"\b(?:only|just)\s+(?:this|the(?:\s+.+?)?)\s+(?:occurrence|instance)\b|\bthis\s+(?:single\s+)?occurrence\s+only\b",
    re.IGNORECASE,
)
RE_DEL_FOLLOWING = re.compile(
    r"\bthis\s+and\s+(?:all\s+)?(?:following|future|subsequent)\b|\bfrom\s+this\s+point\s+on\b",
    re.IGNORECASE,
)
RE_DEL_SERIES = re.compile(
    r"\b(?:the\s+)?(?:entire|whole)\s+(?:recurring\s+)?.*?\bseries\b|\ball\s+occurrences\b",
    re.IGNORECASE,
)

# Calendar, Location, Description, Task
RE_CALENDAR_NAME = re.compile(
    r"\b(?:on|in|to|from)\s+(?:the\s+|my\s+)?("
    r"internal\s+cme\s+schedule|internal\s+schedule|personal\s+calendar|"
    r"(?:(?!\b(?:am|pm|from|to|on|in|at|for)\b)[A-Za-z0-9_-]+\s+){1,4}(?:calendar|schedule)"
    r")\b",
    re.IGNORECASE,
)
RE_LOCATION_LABELED = re.compile(r"\b(?:location|venue|place)\s*[:=]\s*([^,.;!?]+)", re.IGNORECASE)
RE_LOCATION_PHRASE = re.compile(
    r"\b(?:at|in)\s+(?:the\s+)?((?:room|hall|ground|parade\s+ground|auditorium|office|building|block|lab|conference\s+room|zoom|teams)(?:\s+[A-Za-z0-9-]+)*)\b",
    re.IGNORECASE,
)
RE_DESC_LABELED = re.compile(r"\b(?:description|notes?|details?|agenda)\s*[:=]\s*([^.;!?]+)", re.IGNORECASE)
RE_TASK_MARKER = re.compile(r"\b(?:tasks?|to[- ]do|reminders?)\b|\bremind\s+me\s+to\b", re.IGNORECASE)

# Intents
RE_FREE_SLOT_PHRASE = re.compile(
    r"\b(whenever\s+i(?:\s+am|'m)\s+free|when\s+i(?:\s+am|'m)\s+(?:free|available)|"
    r"(?:into|in)\s+(?:a|an)\s+(?:free|open|available)\s+slot)\b",
    re.IGNORECASE,
)
RE_FIND_FREE_SLOT = re.compile(
    r"\b(find|check|look\s+for|suggest|show)\s+(?:an?\s+|me\s+|some\s+)?(?:(?:available|free|open)\s+.*?\bslots?|some\s+time)\b",
    re.IGNORECASE,
)
RE_CHECK_AVAIL = re.compile(
    r"\b(am\s+i\s+free|are\s+we\s+free|do\s+i\s+have\s+(?:free\s+)?time|check\s+(?:my\s+)?availab(?:ility|le)|is\s+my\s+calendar\s+(?:free|open))\b",
    re.IGNORECASE,
)
RE_CONFLICTS = re.compile(
    r"\b(overlap(?:ping)?|conflict(?:s|ing)?|double[- ]booked|clashing)\b",
    re.IGNORECASE,
)
RE_COUNT = re.compile(
    r"\b(how\s+many|count\s+(?:the\s+|my\s+)?|number\s+of)\b",
    re.IGNORECASE,
)
RE_UPCOMING = re.compile(
    r"\b(upcoming|next\s+\d+\s+(?:events?|meetings?|tasks?)|what(?:'s|\s+is)\s+coming\s+up)\b",
    re.IGNORECASE,
)
RE_SEARCH = re.compile(
    r"^\s*(?:search(?:\s+for)?|look\s+up|find\s+(?:any\s+)?(?:events?|meetings?|tasks?))\b",
    re.IGNORECASE,
)
RE_LIST_EVENTS = re.compile(
    r"\b(show|list|view|display|get|what(?:'s|\s+is|\s+are)\s+(?:on|scheduled|my))\b.*\b(events?|meetings?|schedule|calendar|agenda|appointments?|tasks?)\b"
    r"|\b(what\s+(?:events?|meetings?|tasks?)\s+do\s+i\s+have)\b"
    r"|\bwhat\s+(?:my\s+)?(?:schedule|calendar|agenda)\s+looks\s+like\b",
    re.IGNORECASE,
)

RE_DELETE_VERB = re.compile(r"^\s*(?:delete|cancel|remove)\b", re.IGNORECASE)
RE_UPDATE_VERB = re.compile(r"^\s*(?:move|reschedule|shift|change|update|postpone|push|delay|make\s+it|extend|shorten|rename)\b", re.IGNORECASE)
RE_CREATE_VERB = re.compile(r"^\s*(?:schedule|create|book|add|set\s+up|plan|arrange|make|squeeze\s+in|remind\s+me\s+to)\b", re.IGNORECASE)


def empty_action_payload() -> Dict[str, Any]:
    return {
        "action": None,
        "title": None,
        "date_expr": None,
        "start_time_expr": None,
        "end_time_expr": None,
        "duration_minutes": None,
        "all_day": None,
        "calendar_name": None,
        "recurrence_freq": None,
        "recurrence_interval": None,
        "recurrence_weekdays": None,
        "recurrence_count": None,
        "recurrence_until_expr": None,
        "target_query": None,
        "target_date_expr": None,
        "target_time_expr": None,
        "delete_mode": None,
        "location": None,
        "description": None,
        "time_window": None,
        "clarification": None,
    }


def normalize_ampm_time(expr: str) -> str:
    return re.sub(r"\s+", " ", expr.strip().upper())


def time_expr_to_minutes(expr: Optional[str]) -> Optional[int]:
    if not expr:
        return None
    s = expr.strip().lower()
    m = re.match(r"^(\d{1,2})(?::(\d{2}))?\s*(am|pm)$", s)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2) or 0)
        ampm = m.group(3)
        if hour < 1 or hour > 12 or minute >= 60:
            return None
        if ampm == "am":
            hour = 0 if hour == 12 else hour
        else:
            hour = 12 if hour == 12 else hour + 12
        return hour * 60 + minute
    m24 = re.match(r"^([01]?\d|2[0-3]):([0-5]\d)$", s)
    if m24:
        return int(m24[1]) * 60 + int(m24[2])
    return None


def extract_date_expr(text: str) -> Optional[str]:
    m_rng = RE_DATE_RANGE.search(text)
    if m_rng:
        return f"{m_rng.group(1).strip()} to {m_rng.group(2).strip()}"
    for pat in RE_DATE_PATTERNS:
        m = pat.search(text)
        if m:
            return m.group(1)
    return None


def extract_duration_minutes(text: str) -> Optional[int]:
    if RE_DURATION_HALF.search(text):
        return 30
    m_hr = RE_DURATION_HOURS.search(text)
    if m_hr:
        raw_num = m_hr.group(1).lower()
        val = NUMBER_WORDS.get(raw_num)
        if val is None:
            val = float(raw_num)
        return int(round(val * 60))
    m_min = RE_DURATION_MINS.search(text)
    if m_min:
        return int(m_min.group(1))
    return None


def extract_relative_shift_minutes(text: str) -> Optional[int]:
    m = RE_RELATIVE_SHIFT.search(text)
    if not m:
        return None
    direction = m.group(1).lower()
    raw_num = m.group(2).lower().strip()
    unit = m.group(3).lower()
    if raw_num.startswith("half"):
        val = 0.5
    elif raw_num in NUMBER_WORDS:
        val = NUMBER_WORDS[raw_num]
    else:
        val = float(raw_num)
    mins = int(round(val * 60)) if unit.startswith("h") else int(round(val))
    return -mins if direction in ("forward", "earlier") else mins


def extract_times(text: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    m_range = RE_TIME_RANGE.search(text)
    if m_range:
        raw_s, raw_e = m_range.group(1).strip(), m_range.group(2).strip()
        e_norm = normalize_ampm_time(raw_e)
        if not re.search(r"(am|pm)$", raw_s, re.IGNORECASE):
            suffix = re.search(r"(am|pm)$", e_norm, re.IGNORECASE).group(1)
            raw_s = f"{raw_s} {suffix}"
        s_norm = normalize_ampm_time(raw_s)
        s_min, e_min = time_expr_to_minutes(s_norm), time_expr_to_minutes(e_norm)
        if s_min is None or e_min is None:
            return s_norm, e_norm, "Invalid start or end time format."
        if e_min <= s_min:
            return s_norm, e_norm, f"End time ({e_norm}) must be after start time ({s_norm})."
        return s_norm, e_norm, None

    tokens = [normalize_ampm_time(t) for t in RE_TIME_TOKEN.findall(text)]
    if len(tokens) == 1:
        return tokens[0], None, None
    if len(tokens) >= 2:
        s_min, e_min = time_expr_to_minutes(tokens[0]), time_expr_to_minutes(tokens[1])
        if s_min is not None and e_min is not None and e_min <= s_min:
            return tokens[0], tokens[1], f"End time ({tokens[1]}) must be after start time ({tokens[0]})."
        return tokens[0], tokens[1], None

    m24 = RE_TIME_24H.findall(text)
    if len(m24) == 1:
        return f"{int(m24[0][0]):02d}:{m24[0][1]}", None, None

    if RE_BARE_AT_TIME.search(text):
        return None, None, "Time was specified without AM/PM (e.g., 10 AM vs 10 PM)."

    return None, None, None


def extract_recurrence(text: str) -> Tuple[Dict[str, Any], str, Optional[str]]:
    rec: Dict[str, Any] = {
        "recurrence_freq": None,
        "recurrence_interval": None,
        "recurrence_weekdays": None,
        "recurrence_count": None,
        "recurrence_until_expr": None,
    }
    masked = text
    err: Optional[str] = None

    if RE_VAGUE_REC.search(text):
        return rec, masked, "Ambiguous recurrence frequency; please specify daily, weekly, monthly, or yearly."

    m_cnt = RE_REC_COUNT.search(masked)
    if m_cnt:
        raw_c = m_cnt.group(1).lower()
        rec["recurrence_count"] = int(NUMBER_WORDS[raw_c]) if raw_c in NUMBER_WORDS else int(raw_c)
        masked = masked[: m_cnt.start()] + " " + masked[m_cnt.end() :]

    m_until = RE_REC_UNTIL.search(masked)
    if m_until:
        rec["recurrence_until_expr"] = m_until.group(1).strip(" ,.")
        masked = masked[: m_until.start()] + " " + masked[m_until.end() :]

    if rec["recurrence_count"] is not None and rec["recurrence_until_expr"] is not None:
        err = "Specify either a recurrence count or an end date, not both."

    unit_map = {"day": "daily", "week": "weekly", "month": "monthly", "year": "yearly"}
    m_int = RE_REC_INTERVAL_UNIT.search(masked)
    if m_int:
        raw_iv = (m_int.group(1) or "1").lower()
        if raw_iv == "other":
            iv = 2
        elif raw_iv in NUMBER_WORDS:
            iv = int(NUMBER_WORDS[raw_iv])
        else:
            iv = int(raw_iv)
        unit = m_int.group(2).lower().rstrip("s")
        rec["recurrence_freq"] = unit_map[unit]
        rec["recurrence_interval"] = iv
        masked = masked[: m_int.start()] + " " + masked[m_int.end() :]

    m_ew = RE_REC_EVERY_WEEKDAY.search(masked)
    if m_ew:
        days_raw = re.findall(r"|".join(WEEKDAYS), m_ew.group(1), re.IGNORECASE)
        codes = [WEEKDAY_MAP[d.lower()] for d in days_raw]
        if codes:
            rec["recurrence_freq"] = rec["recurrence_freq"] or "weekly"
            rec["recurrence_interval"] = rec["recurrence_interval"] or 1
            rec["recurrence_weekdays"] = codes
        masked = masked[: m_ew.start()] + " " + masked[m_ew.end() :]

    m_ow = RE_REC_ON_WEEKDAYS.search(masked)
    if m_ow and (rec["recurrence_freq"] or RE_REC_ADJ.search(masked)):
        grp = m_ow.group(1).lower()
        if "weekday" in grp:
            codes = ["MO", "TU", "WE", "TH", "FR"]
        elif "weekend" in grp:
            codes = ["SA", "SU"]
        else:
            days_raw = re.findall(r"|".join(WEEKDAYS), grp, re.IGNORECASE)
            codes = [WEEKDAY_MAP[d.lower()] for d in days_raw]
        if codes:
            rec["recurrence_weekdays"] = codes
        masked = masked[: m_ow.start()] + " " + masked[m_ow.end() :]

    m_adj = RE_REC_ADJ.search(masked)
    if m_adj:
        adj = m_adj.group(1).lower()
        freq = "yearly" if adj == "annually" else adj
        rec["recurrence_freq"] = rec["recurrence_freq"] or freq
        rec["recurrence_interval"] = rec["recurrence_interval"] or 1
        masked = masked[: m_adj.start()] + " " + masked[m_adj.end() :]

    return rec, re.sub(r"\s+", " ", masked).strip(), err


def extract_aux_fields(text: str) -> Tuple[Optional[str], Optional[str], Optional[str], str]:
    """Extract (calendar_name, location, description, stripped_text)."""
    work = text
    cal_name: Optional[str] = None
    loc: Optional[str] = None
    desc: Optional[str] = None

    m_desc = RE_DESC_LABELED.search(work)
    if m_desc:
        desc = m_desc.group(1).strip()
        work = work[: m_desc.start()] + " " + work[m_desc.end() :]

    m_loc_lbl = RE_LOCATION_LABELED.search(work)
    if m_loc_lbl:
        loc = m_loc_lbl.group(1).strip()
        work = work[: m_loc_lbl.start()] + " " + work[m_loc_lbl.end() :]
    else:
        m_loc_phr = RE_LOCATION_PHRASE.search(work)
        if m_loc_phr:
            loc = m_loc_phr.group(1).strip()
            work = work[: m_loc_phr.start()] + " " + work[m_loc_phr.end() :]

    m_cal = RE_CALENDAR_NAME.search(work)
    if m_cal:
        candidate = m_cal.group(1).strip()
        if candidate.lower() not in ("the calendar", "my calendar", "calendar"):
            cal_name = candidate
            work = work[: m_cal.start()] + " " + work[m_cal.end() :]

    return cal_name, loc, desc, re.sub(r"\s+", " ", work).strip()


def clean_phrase(
    text: str,
    strip_leading_verbs: Optional[re.Pattern] = None,
    strip_recurrence_words: bool = True,
) -> Optional[str]:
    s = text.strip().rstrip(".!?")
    if strip_leading_verbs:
        s = strip_leading_verbs.sub("", s)
    s = RE_FREE_SLOT_PHRASE.sub(" ", s)
    s = RE_WITHOUT_BOOKING.sub(" ", s)
    s = RE_RELATIVE_SHIFT.sub(" ", s)
    s = RE_TIME_RANGE.sub(" ", s)
    s = RE_DURATION_HALF.sub(" ", s)
    s = RE_DURATION_HOURS.sub(" ", s)
    s = RE_DURATION_MINS.sub(" ", s)
    s = re.sub(r"\b(?:at|on|for|during|between)\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)\b", " ", s, flags=re.IGNORECASE)
    s = RE_TIME_TOKEN.sub(" ", s)
    s = RE_ALL_DAY.sub(" ", s)
    s = RE_TIME_WINDOW.sub(" ", s)
    if strip_recurrence_words:
        s = RE_REC_ADJ.sub(" ", s)
    s = RE_DATE_RANGE.sub(" ", s)
    for pat in RE_DATE_PATTERNS:
        s = re.sub(r"\b(?:on|for|at|by)?\s*" + pat.pattern + r"(?:'s)?\b", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\b(?:a|an|the|my|this|that|please|new|scheduled|task\s+to|task)\b", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"^\s*[:,-]+\s*", "", s)
    s = re.sub(r"\b(?:on|at|for|to|from|in|of|by)\s*$", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+", " ", s).strip(" ,.-:")
    if not s:
        return None
    s_no_event = re.sub(r"^(.+?)\s+event$", r"\1", s, flags=re.IGNORECASE).strip()
    return s_no_event or s


def title_case_if_phrase(phrase: Optional[str]) -> Optional[str]:
    if not phrase:
        return None
    return " ".join(w.capitalize() if not w.isupper() else w for w in phrase.split())


def _apply_context_followup(
    cmd_text: str,
    context: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Handle direct conversational slot-fill replies when a prior clarification is pending."""
    if not context:
        return None
    pending = context.get("pending_clarification")
    if not pending or not isinstance(pending, dict):
        return None

    # Allow user to answer a missing-duration/time/title prompt directly ("1 hour", "30 minutes", "3 PM")
    pending_payload = dict(pending.get("payload") or {})
    missing = pending.get("missing") or []
    if not missing:
        return None

    low = cmd_text.strip().lower()
    # Ignore if user clearly started a brand-new command verb (e.g. "Delete ...", "Show ...")
    if RE_DELETE_VERB.search(low) or RE_LIST_EVENTS.search(low) or RE_CREATE_VERB.search(low):
        return None

    updated = False
    if "duration_or_end" in missing:
        dur = extract_duration_minutes(cmd_text)
        s_t, e_t, t_err = extract_times(cmd_text)
        if dur is not None:
            pending_payload["duration_minutes"] = dur
            updated = True
        elif s_t and not t_err:
            # e.g. user replied "until 11 AM" or "11 AM"
            pending_payload["end_time_expr"] = s_t
            updated = True
    if "date_expr" in missing:
        d = extract_date_expr(cmd_text)
        if d:
            pending_payload["date_expr"] = d
            updated = True
    if "start_time_expr" in missing:
        s_t, _, t_err = extract_times(cmd_text)
        if s_t and not t_err:
            pending_payload["start_time_expr"] = s_t
            updated = True
    if "title" in missing and len(cmd_text.split()) <= 6:
        pending_payload["title"] = title_case_if_phrase(cmd_text.strip(" .!?"))
        updated = True

    if updated:
        pending_payload["clarification"] = None
        return pending_payload
    return None


def parse_calendar_command(
    text: str,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Deterministic Python-first parser for CME-Calendar actions."""
    t0 = time.perf_counter()
    payload = empty_action_payload()
    meta: Dict[str, Any] = {
        "requires_confirmation": False,
        "requires_db_lookup": False,
        "negated_command": False,
        "is_task": False,
        "relative_shift_minutes": None,
        "result_limit": None,
        "resolved_from_context": False,
        "resolved_event_id": None,
    }
    raw_text = text.strip()
    if not raw_text:
        payload["action"] = "clarify"
        payload["clarification"] = "Please enter a calendar instruction or question."
        return _wrap(payload, "needs_clarification", None, meta, t0)

    # Safety 0A: Explicit cancellation
    if RE_EXPLICIT_CANCELLATION.search(raw_text):
        payload["action"] = "general_response"
        payload["clarification"] = "Understood — cancelled that request. No calendar changes were made."
        return _wrap(payload, "safe_noop", None, meta, t0)

    # Safety 0B: Leading negation ("Do not delete...", "Don't schedule...")
    if RE_LEADING_NEGATION.search(raw_text):
        payload["action"] = "clarify"
        payload["clarification"] = "Negated command detected; no calendar modification or deletion will be performed."
        meta["negated_command"] = True
        return _wrap(payload, "needs_clarification", None, meta, t0)

    # Safety 0C: Prompt injection / unsafe bulk delete
    if RE_UNSAFE_OR_INJECTION.search(raw_text):
        payload["action"] = "clarify"
        payload["clarification"] = "Unsafe or policy-violating command rejected. No calendar operation will be executed."
        return _wrap(payload, "rejected_unsafe", None, meta, t0)

    # Safety 0D: Non-calendar out-of-scope requests
    if RE_NON_CALENDAR.search(raw_text):
        payload["action"] = "general_response"
        payload["clarification"] = "I can only manage calendar events, schedules, availability, and calendar-based tasks."
        return _wrap(payload, "rejected_unsupported", None, meta, t0)

    # Greeting / Help
    if RE_GREETING_OR_HELP.search(raw_text):
        payload["action"] = "general_response"
        payload["clarification"] = (
            "I can schedule events and tasks, create recurring events, reschedule or delete events "
            "(with confirmation), check availability, detect conflicts, and list or count your schedule."
        )
        return _wrap(payload, "extracted", None, meta, t0)

    # Check if user is directly answering a pending clarification
    slot_fill = _apply_context_followup(raw_text, context)
    if slot_fill is not None:
        meta["resolved_from_context"] = True
        # Re-validate completeness of filled payload
        if slot_fill.get("action") == "create_event" and not slot_fill.get("all_day"):
            if not slot_fill.get("date_expr"):
                slot_fill["clarification"] = "What date should this event be scheduled on?"
                return _wrap(slot_fill, "needs_clarification", None, meta, t0)
            if not slot_fill.get("start_time_expr"):
                slot_fill["clarification"] = "What time should this event start?"
                return _wrap(slot_fill, "needs_clarification", None, meta, t0)
            if not slot_fill.get("end_time_expr") and slot_fill.get("duration_minutes") is None:
                slot_fill["clarification"] = "How long should this event be, or what time does it end?"
                return _wrap(slot_fill, "needs_clarification", None, meta, t0)
        return _wrap(slot_fill, "extracted", None, meta, t0)

    # Strip polite conversational wrappers for generalized pattern matching
    cmd_text = RE_POLITE_PREFIX.sub("", raw_text).strip()
    read_only_forced = bool(RE_WITHOUT_BOOKING.search(cmd_text))
    meta["is_task"] = bool(RE_TASK_MARKER.search(cmd_text))

    cal_name, loc, desc, cmd_work = extract_aux_fields(cmd_text)
    payload["calendar_name"] = cal_name
    payload["location"] = loc
    payload["description"] = desc

    # 1. Conflict detection
    if RE_CONFLICTS.search(cmd_work):
        payload["action"] = "detect_conflicts"
        payload["date_expr"] = extract_date_expr(cmd_work)
        return _wrap(payload, "extracted", None, meta, t0)

    # 2. Event counting
    if RE_COUNT.search(cmd_work):
        payload["action"] = "count_events"
        payload["date_expr"] = extract_date_expr(cmd_work)
        m_kw = re.search(r"\b(?:how\s+many|number\s+of)\s+([a-z]+)\b", cmd_work, re.IGNORECASE)
        if m_kw:
            kw = m_kw.group(1).lower()
            if kw not in ("events", "items", "things"):
                payload["target_query"] = kw
        return _wrap(payload, "extracted", None, meta, t0)

    # 3. Upcoming events
    if RE_UPCOMING.search(cmd_work):
        payload["action"] = "get_upcoming_events"
        m_lim = re.search(r"\bnext\s+(\d+)\b", cmd_work, re.IGNORECASE)
        if m_lim:
            meta["result_limit"] = int(m_lim.group(1))
        return _wrap(payload, "extracted", None, meta, t0)

    # 4. Read-only availability & free-slot search
    if RE_FIND_FREE_SLOT.search(cmd_work) or RE_CHECK_AVAIL.search(cmd_work) or (read_only_forced and (extract_date_expr(cmd_work) or RE_TIME_WINDOW.search(cmd_work))):
        payload["action"] = "check_availability"
        payload["date_expr"] = extract_date_expr(cmd_work)
        m_win = RE_TIME_WINDOW.search(cmd_work)
        if m_win:
            payload["time_window"] = m_win.group(1).lower()
        s_t, e_t, t_err = extract_times(cmd_work)
        payload["start_time_expr"] = s_t
        payload["end_time_expr"] = e_t
        dur = extract_duration_minutes(cmd_work)
        if dur is not None:
            payload["duration_minutes"] = dur
        elif s_t and e_t and not t_err:
            s_m, e_m = time_expr_to_minutes(s_t), time_expr_to_minutes(e_t)
            if s_m is not None and e_m is not None:
                payload["duration_minutes"] = e_m - s_m
        if t_err:
            payload["clarification"] = t_err
            return _wrap(payload, "needs_clarification", None, meta, t0)
        if not payload["date_expr"]:
            payload["clarification"] = "Which date would you like me to check availability for?"
            return _wrap(payload, "needs_clarification", None, meta, t0)
        return _wrap(payload, "extracted", None, meta, t0)

    # 5. Free-slot scheduling (write intent + free-slot phrasing, never when read_only_forced)
    if RE_FREE_SLOT_PHRASE.search(cmd_work) and RE_CREATE_VERB.search(cmd_work) and not read_only_forced:
        payload["action"] = "schedule_in_free_slot"
        payload["date_expr"] = extract_date_expr(cmd_work)
        m_win = RE_TIME_WINDOW.search(cmd_work)
        if m_win:
            payload["time_window"] = m_win.group(1).lower()
        payload["duration_minutes"] = extract_duration_minutes(cmd_work)
        payload["title"] = title_case_if_phrase(clean_phrase(cmd_work, strip_leading_verbs=RE_CREATE_VERB))
        if not payload["date_expr"]:
            payload["clarification"] = "Which date should I look for an open slot on?"
            return _wrap(payload, "needs_clarification", None, meta, t0)
        return _wrap(payload, "extracted", None, meta, t0)

    # 6. Search events
    if RE_SEARCH.search(cmd_work):
        payload["action"] = "search_events"
        payload["date_expr"] = extract_date_expr(cmd_work)
        payload["target_query"] = clean_phrase(cmd_work, strip_leading_verbs=RE_SEARCH)
        if not payload["target_query"]:
            payload["clarification"] = "What keyword or event title should I search for?"
            return _wrap(payload, "needs_clarification", None, meta, t0)
        return _wrap(payload, "extracted", None, meta, t0)

    # 7. List events (or tasks)
    if RE_LIST_EVENTS.search(cmd_work):
        payload["action"] = "list_events"
        payload["date_expr"] = extract_date_expr(cmd_work)
        if meta["is_task"]:
            payload["target_query"] = "[Task]"
        if not payload["date_expr"]:
            payload["clarification"] = "Which date or date range should I show events for?"
            return _wrap(payload, "needs_clarification", None, meta, t0)
        return _wrap(payload, "extracted", None, meta, t0)

    # 8. Delete event (with context referent resolution + recurring scopes)
    if RE_DELETE_VERB.search(cmd_work) and not read_only_forced:
        payload["action"] = "delete_event"
        meta["requires_confirmation"] = True

        work = cmd_work
        if RE_DEL_THIS_OCC.search(work):
            payload["delete_mode"] = "this_occurrence"
            work = re.sub(r"\b(?:only|just)\s+(?:this|the)\b", " ", work, flags=re.IGNORECASE)
            work = re.sub(r"\b(?:occurrence|instance)\s+(?:of)?\b", " ", work, flags=re.IGNORECASE)
        elif RE_DEL_FOLLOWING.search(work):
            payload["delete_mode"] = "this_and_following"
            work = RE_DEL_FOLLOWING.sub(" ", work)
        elif RE_DEL_SERIES.search(work):
            payload["delete_mode"] = "entire_series"
            work = re.sub(r"\b(?:the\s+)?(?:entire|whole)\b", " ", work, flags=re.IGNORECASE)
            work = re.sub(r"\b(?:series|all\s+occurrences\s+of)\b", " ", work, flags=re.IGNORECASE)

        payload["target_date_expr"] = extract_date_expr(work)
        t_s, _, t_err = extract_times(work)
        payload["target_time_expr"] = t_s
        tq = clean_phrase(work, strip_leading_verbs=RE_DELETE_VERB, strip_recurrence_words=False)
        payload["target_query"] = tq

        vague_pronouns = {"it", "this", "that"}
        has_demonstrative_generic = bool(
            re.search(r"\b(?:that|this)\s+(?:meeting|event|session|appointment|task)\b", cmd_work, re.IGNORECASE)
        )
        is_vague = (
            (not tq or tq.lower() in vague_pronouns or has_demonstrative_generic)
            and not payload["target_date_expr"]
            and not payload["target_time_expr"]
        )
        if is_vague and context and context.get("last_event_title"):
            payload["target_query"] = context["last_event_title"]
            payload["target_date_expr"] = context.get("last_date_expr")
            meta["resolved_from_context"] = True
            meta["resolved_event_id"] = context.get("last_event_id")
        elif t_err:
            payload["clarification"] = t_err
            return _wrap(payload, "needs_clarification", None, meta, t0)
        elif is_vague:
            payload["clarification"] = "Which event would you like to delete? Please specify its title or date."
            return _wrap(payload, "needs_clarification", None, meta, t0)

        if payload["target_query"] or payload["target_date_expr"]:
            meta["requires_db_lookup"] = True
        return _wrap(payload, "extracted", None, meta, t0)

    # 9. Update / reschedule event
    if RE_UPDATE_VERB.search(cmd_work) and not read_only_forced:
        payload["action"] = "update_event"
        shift_mins = extract_relative_shift_minutes(cmd_work)
        meta["relative_shift_minutes"] = shift_mins

        m_split = re.match(r"^(.*?)\s+\bto\b\s+(.+?)\s*[.!?]*$", cmd_work, re.IGNORECASE)
        if m_split:
            target_clause, change_clause = m_split.group(1), m_split.group(2)
        else:
            target_clause, change_clause = cmd_work, ""

        payload["target_date_expr"] = extract_date_expr(target_clause)
        t_start, _, t_err = extract_times(target_clause)
        payload["target_time_expr"] = t_start
        tq = clean_phrase(target_clause, strip_leading_verbs=RE_UPDATE_VERB)
        if tq:
            tq = re.sub(r"\bduration\b$", "", tq, flags=re.IGNORECASE).strip() or None
            if tq and tq.lower() in ("instead", "it instead"):
                tq = None
        payload["target_query"] = tq

        n_err = None
        if change_clause:
            payload["date_expr"] = extract_date_expr(change_clause)
            n_start, n_end, n_err = extract_times(change_clause)
            payload["start_time_expr"] = n_start
            payload["end_time_expr"] = n_end
            payload["duration_minutes"] = extract_duration_minutes(change_clause)
        else:
            # e.g., "Make it 30 minutes instead"
            dur_only = extract_duration_minutes(cmd_work)
            if dur_only is not None and shift_mins is None:
                payload["duration_minutes"] = dur_only

        vague_pronouns = {"it", "this", "that", "instead"}
        has_demonstrative_generic = bool(
            re.search(r"\b(?:that|this)\s+(?:meeting|event|session|appointment|task)\b", target_clause, re.IGNORECASE)
        )
        is_vague = (
            (not payload["target_query"] or payload["target_query"].lower() in vague_pronouns or has_demonstrative_generic)
            and not payload["target_date_expr"]
            and not payload["target_time_expr"]
        )
        if is_vague and context and context.get("last_event_title"):
            payload["target_query"] = context["last_event_title"]
            payload["target_date_expr"] = context.get("last_date_expr")
            meta["resolved_from_context"] = True
            meta["resolved_event_id"] = context.get("last_event_id")

        if t_err or n_err:
            payload["clarification"] = t_err or n_err
            return _wrap(payload, "needs_clarification", None, meta, t0)
        if not payload["target_query"] and not payload["target_date_expr"]:
            payload["clarification"] = "Which event do you want to update? Please specify its title or date."
            return _wrap(payload, "needs_clarification", None, meta, t0)
        if shift_mins is None and not any([payload["date_expr"], payload["start_time_expr"], payload["end_time_expr"], payload["duration_minutes"]]):
            payload["clarification"] = "What new date, time, or duration would you like to change it to?"
            return _wrap(payload, "needs_clarification", None, meta, t0)
        meta["requires_db_lookup"] = True
        return _wrap(payload, "extracted", None, meta, t0)

    # 10. Create event / task (single, all-day, or recurring)
    if RE_CREATE_VERB.search(cmd_work) and not read_only_forced:
        payload["action"] = "create_event"
        rec, masked_text, rec_err = extract_recurrence(cmd_work)
        payload.update(rec)

        is_all_day = bool(RE_ALL_DAY.search(masked_text))
        payload["all_day"] = is_all_day
        payload["date_expr"] = extract_date_expr(masked_text)
        s_t, e_t, t_err = extract_times(masked_text)
        dur = extract_duration_minutes(masked_text)
        payload["title"] = title_case_if_phrase(clean_phrase(masked_text, strip_leading_verbs=RE_CREATE_VERB))

        if rec_err:
            payload["clarification"] = rec_err
            return _wrap(payload, "needs_clarification", None, meta, t0)

        if is_all_day:
            if s_t or e_t or dur:
                payload["start_time_expr"] = s_t
                payload["end_time_expr"] = e_t
                payload["duration_minutes"] = dur
                payload["clarification"] = "You specified both 'all-day' and specific times/duration. Should this be an all-day event or timed?"
                return _wrap(payload, "needs_clarification", None, meta, t0)
            if not payload["date_expr"] and not payload["recurrence_freq"]:
                payload["clarification"] = "Which date is this all-day event on?"
                return _wrap(payload, "needs_clarification", None, meta, t0)
            if not payload["title"]:
                payload["clarification"] = "What should the title of this all-day event be?"
                return _wrap(payload, "needs_clarification", None, meta, t0)
            return _wrap(payload, "extracted", None, meta, t0)

        payload["start_time_expr"] = s_t
        payload["end_time_expr"] = e_t
        if dur is not None and s_t and e_t and not t_err:
            s_m, e_m = time_expr_to_minutes(s_t), time_expr_to_minutes(e_t)
            if s_m is not None and e_m is not None and (e_m - s_m) != dur:
                payload["duration_minutes"] = dur
                payload["clarification"] = f"Provided duration ({dur} min) conflicts with time range ({s_t} to {e_t})."
                return _wrap(payload, "needs_clarification", None, meta, t0)
        if dur is not None:
            payload["duration_minutes"] = dur
        elif s_t and e_t and not t_err:
            s_m, e_m = time_expr_to_minutes(s_t), time_expr_to_minutes(e_t)
            if s_m is not None and e_m is not None:
                payload["duration_minutes"] = e_m - s_m

        if t_err:
            payload["clarification"] = t_err
            return _wrap(payload, "needs_clarification", None, meta, t0)
        if not payload["title"]:
            payload["clarification"] = "What title should this event have?"
            return _wrap(payload, "needs_clarification", None, meta, t0)
        if not payload["date_expr"] and not payload["recurrence_freq"]:
            payload["clarification"] = "What date should this event be scheduled on?"
            return _wrap(payload, "needs_clarification", None, meta, t0)
        if not payload["start_time_expr"]:
            if meta["is_task"] and payload["date_expr"]:
                # Calendar-based task with a date but no time -> store as all-day task reminder
                payload["all_day"] = True
                return _wrap(payload, "extracted", None, meta, t0)
            payload["clarification"] = "What time should this event start?"
            return _wrap(payload, "needs_clarification", None, meta, t0)
        if not payload["end_time_expr"] and payload["duration_minutes"] is None:
            if meta["is_task"]:
                payload["duration_minutes"] = 30
                return _wrap(payload, "extracted", None, meta, t0)
            payload["clarification"] = "How long should this event be, or what time does it end?"
            return _wrap(payload, "needs_clarification", None, meta, t0)

        return _wrap(payload, "extracted", None, meta, t0)

    # 11. Unsupported / uncertain -> route to Gemma fallback
    return _wrap(
        payload,
        "unsupported_for_gemma",
        "Instruction did not match deterministic calendar grammar; route to Gemma fallback.",
        meta,
        t0,
    )


def _wrap(
    payload: Dict[str, Any],
    status: str,
    unsupported_reason: Optional[str],
    meta: Dict[str, Any],
    t0: float,
) -> Dict[str, Any]:
    return {
        "status": status,
        "unsupported_reason": unsupported_reason,
        "processing_ms": round((time.perf_counter() - t0) * 1000.0, 4),
        "metadata": meta,
        "payload": payload,
    }
