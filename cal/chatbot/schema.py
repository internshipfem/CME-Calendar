from typing import Any, Dict, List

ALLOWED_ACTIONS: List[str] = [
    "create_event",
    "update_event",
    "delete_event",
    "list_events",
    "search_events",
    "get_upcoming_events",
    "count_events",
    "check_availability",
    "detect_conflicts",
    "schedule_in_free_slot",
    "clarify",
    "general_response",
]

WRITE_ACTIONS = {
    "create_event",
    "update_event",
    "delete_event",
    "schedule_in_free_slot",
}

READ_ACTIONS = {
    "list_events",
    "search_events",
    "get_upcoming_events",
    "count_events",
    "check_availability",
    "detect_conflicts",
}

ACTION_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ALLOWED_ACTIONS},
        "title": {"type": ["string", "null"]},
        "date_expr": {"type": ["string", "null"]},
        "start_time_expr": {"type": ["string", "null"]},
        "end_time_expr": {"type": ["string", "null"]},
        "duration_minutes": {"type": ["integer", "null"]},
        "all_day": {"type": ["boolean", "null"]},
        "calendar_name": {"type": ["string", "null"]},
        "recurrence_freq": {
            "type": ["string", "null"],
            "enum": ["daily", "weekly", "monthly", "yearly", None],
        },
        "recurrence_interval": {"type": ["integer", "null"]},
        "recurrence_weekdays": {
            "type": ["array", "null"],
            "items": {"type": "string", "enum": ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]},
        },
        "recurrence_count": {"type": ["integer", "null"]},
        "recurrence_until_expr": {"type": ["string", "null"]},
        "target_query": {"type": ["string", "null"]},
        "target_date_expr": {"type": ["string", "null"]},
        "target_time_expr": {"type": ["string", "null"]},
        "delete_mode": {
            "type": ["string", "null"],
            "enum": ["this_occurrence", "this_and_following", "entire_series", None],
        },
        "location": {"type": ["string", "null"]},
        "description": {"type": ["string", "null"]},
        "time_window": {"type": ["string", "null"]},
        "clarification": {"type": ["string", "null"]},
    },
    "required": [
        "action",
        "title",
        "date_expr",
        "start_time_expr",
        "end_time_expr",
        "duration_minutes",
        "all_day",
        "calendar_name",
        "recurrence_freq",
        "recurrence_interval",
        "recurrence_weekdays",
        "recurrence_count",
        "recurrence_until_expr",
        "target_query",
        "target_date_expr",
        "target_time_expr",
        "delete_mode",
        "location",
        "description",
        "time_window",
        "clarification",
    ],
    "additionalProperties": False,
}

HYBRID_SYSTEM_PROMPT = """You are a calendar intent parser. Output ONLY valid JSON matching the schema. Never execute actions or claim any operation was completed.

Rules:
1. Never invent dates, times, titles, or calendar_name. Use null when not explicitly stated.
2. Preserve relative date words verbatim (e.g. "tomorrow", "Friday", "next Monday") and times verbatim. NEVER output calendar dates like YYYY-MM-DD unless written by the user.
3. Keep calendar_name null unless explicitly named by the user.
4. Keep target_query, target_date_expr, target_time_expr null for create_event, list_events, check_availability, and schedule_in_free_slot.
5. Keep clarification null unless action is "clarify" or "general_response".
6. Actions:
   - create_event: Schedule/create a fixed-time or all-day event.
   - schedule_in_free_slot: Schedule/squeeze in/book an event during a free/open slot ("whenever I am free").
   - check_availability: Find free time or check availability without booking ("without booking", "find some time... without booking").
   - update_event: Reschedule or edit an existing event (target_query, target_date_expr -> new date/time).
   - delete_event: Delete/cancel an existing event.
   - list_events: View/show schedule or events for a date/range (date_expr).
   - search_events: Find events by keyword (target_query).
   - get_upcoming_events: Show upcoming events.
   - count_events: Count events in a period (date_expr).
   - detect_conflicts: Find overlapping or double-booked events.
   - clarify: Ambiguous, incomplete, contradictory, or unsafe instructions.
   - general_response: Greetings, capability questions, or out-of-scope requests."""
