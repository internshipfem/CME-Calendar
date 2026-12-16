import json
import re
import uuid
from datetime import date, datetime, time, timedelta
from typing import Any, Dict, List, Optional, Tuple

import pytz
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from dateutil import parser as dateutil_parser
from dateutil.rrule import DAILY, FR, MO, MONTHLY, SA, SU, TH, TU, WE, WEEKLY, YEARLY, rrule, rruleset
from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from cal.models import (
    Calendar,
    ChatbotConversation,
    ChatbotIdempotencyRecord,
    ChatbotPendingConfirmation,
    Event,
)
from .llm_client import call_gemma_intent
from .parser import parse_calendar_command
from .validator import validate_and_resolve

RRULE_FREQ_MAP = {
    "daily": DAILY,
    "weekly": WEEKLY,
    "monthly": MONTHLY,
    "yearly": YEARLY,
}

CONVERSATION_TTL_MINUTES = 30
CONFIRMATION_TTL_MINUTES = 10
IDEMPOTENCY_TTL_HOURS = 24


def _normalize_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return pytz.utc.localize(dt)
    return dt.astimezone(pytz.utc)


def _parse_exdates_utc(raw_exdates: Optional[str]) -> List[datetime]:
    if not raw_exdates:
        return []
    out: List[datetime] = []
    for item in raw_exdates.split(","):
        s = item.strip()
        if not s:
            continue
        try:
            out.append(_normalize_utc(dateutil_parser.isoparse(s)))
        except (ValueError, TypeError):
            continue
    return out


def _get_timezone(tz_name: Optional[str] = None) -> Tuple[pytz.BaseTzInfo, str]:
    default_tz = getattr(settings, "CME_CHATBOT_TIMEZONE", "Asia/Kolkata")
    candidate = tz_name or default_tz
    try:
        return pytz.timezone(candidate), candidate
    except pytz.UnknownTimeZoneError:
        return pytz.timezone(default_tz), default_tz


def _broadcast_calendar_update(
    calendar_uuid: str,
    ws_action: str,
    event_payload: Dict[str, Any],
    delete_mode: Optional[str] = None,
) -> None:
    """Broadcast authoritative WebSocket update matching CalendarConsumer format."""
    channel_layer = get_channel_layer()
    if channel_layer is None:
        return
    message: Dict[str, Any] = {
        "type": "calendar_update",
        "action": ws_action,
        "event": event_payload,
    }
    if delete_mode:
        message["delete_mode"] = delete_mode
    async_to_sync(channel_layer.group_send)(f"calendar_{calendar_uuid}", message)


def _accessible_calendars_qs(user):
    return Calendar.objects.filter(
        Q(user=user) | Q(is_internal=True) | Q(subscribers=user)
    ).distinct()


def _can_edit_calendar(user, calendar: Optional[Calendar]) -> bool:
    if not calendar or not user or not user.is_authenticated:
        return False
    if calendar.is_internal:
        return bool(user.is_staff or calendar.user_id == user.id)
    return bool(calendar.user_id == user.id)


def _get_or_create_default_personal_calendar(user) -> Calendar:
    cal = user.calendars.filter(is_internal=False).order_by("id").first()
    if cal:
        return cal
    cal = user.calendars.order_by("id").first()
    if cal:
        return cal
    return Calendar.objects.create(name=user.username, user=user, is_public=False, is_internal=False)


RRULE_CODE_MAP = {
    "MO": MO,
    "TU": TU,
    "WE": WE,
    "TH": TH,
    "FR": FR,
    "SA": SA,
    "SU": SU,
}


def _build_rrule_object(rule_str: str, start_utc: datetime, until_utc: datetime):
    s = (rule_str or "").strip()
    if s.lower() in RRULE_FREQ_MAP:
        return rrule(RRULE_FREQ_MAP[s.lower()], dtstart=start_utc, until=until_utc)
    if s.upper().startswith("FREQ="):
        parts = {}
        for item in s.split(";"):
            if "=" in item:
                k, v = item.split("=", 1)
                parts[k.strip().upper()] = v.strip().upper()
        freq_const = RRULE_FREQ_MAP.get(parts.get("FREQ", "").lower())
        if freq_const is None:
            return None
        interval = int(parts.get("INTERVAL", "1"))
        byday_raw = parts.get("BYDAY")
        byweekday = None
        if byday_raw:
            byweekday = [RRULE_CODE_MAP[c.strip()] for c in byday_raw.split(",") if c.strip() in RRULE_CODE_MAP]
        return rrule(freq_const, interval=interval, byweekday=byweekday or None, dtstart=start_utc, until=until_utc)
    return None


def _expand_event_occurrences(
    event: Event,
    window_start_utc: datetime,
    window_end_utc: datetime,
    tz: pytz.BaseTzInfo,
) -> List[Tuple[datetime, datetime]]:
    """Expand single or recurring Event occurrences overlapping [window_start_utc, window_end_utc]."""
    start_utc = _normalize_utc(event.start_date)
    end_utc = _normalize_utc(event.end_date)
    if event.all_day:
        duration = timedelta(hours=24)
    else:
        duration = max(timedelta(minutes=1), end_utc - start_utc)

    if not event.recurring_rule:
        if end_utc > window_start_utc and start_utc < window_end_utc:
            return [(start_utc, start_utc + duration if event.all_day else end_utc)]
        return []

    until_utc = (
        min(window_end_utc, _normalize_utc(event.recurrence_until))
        if event.recurrence_until
        else window_end_utc
    )
    if until_utc < start_utc:
        return []

    built_rule = _build_rrule_object(event.recurring_rule, start_utc, until_utc)
    if built_rule is None:
        if end_utc > window_start_utc and start_utc < window_end_utc:
            return [(start_utc, end_utc)]
        return []

    rset = rruleset()
    rset.rrule(built_rule)
    for ex_dt in _parse_exdates_utc(event.exception_dates):
        rset.exdate(ex_dt)

    occ_list: List[Tuple[datetime, datetime]] = []
    # Scan from slightly before window_start to catch events starting earlier that overlap window_start
    scan_start = window_start_utc - duration
    for occ_start in rset.between(scan_start, window_end_utc, inc=True):
        if event.all_day:
            local_day = occ_start.date()
            day_start_utc = tz.localize(datetime.combine(local_day, time(0, 0, 0))).astimezone(pytz.utc)
            day_end_utc = tz.localize(datetime.combine(local_day, time(23, 59, 59))).astimezone(pytz.utc)
            if day_end_utc > window_start_utc and day_start_utc < window_end_utc:
                occ_list.append((day_start_utc, day_end_utc))
        else:
            occ_end = occ_start + duration
            if occ_end > window_start_utc and occ_start < window_end_utc:
                occ_list.append((occ_start, occ_end))
    return occ_list


def _collect_busy_intervals(
    user,
    window_start_utc: datetime,
    window_end_utc: datetime,
    tz: pytz.BaseTzInfo,
    exclude_event_id: Optional[int] = None,
) -> List[Tuple[datetime, datetime, Event]]:
    cals = _accessible_calendars_qs(user)
    events = Event.objects.filter(calendar__in=cals).select_related("calendar")
    if exclude_event_id is not None:
        events = events.exclude(id=exclude_event_id)

    busy: List[Tuple[datetime, datetime, Event]] = []
    for ev in events:
        for occ_s, occ_e in _expand_event_occurrences(ev, window_start_utc, window_end_utc, tz):
            busy.append((occ_s, occ_e, ev))
    busy.sort(key=lambda item: item[0])
    return busy


def _get_working_window_bounds(
    target_date: date,
    window_name: Optional[str],
    tz: pytz.BaseTzInfo,
    now_local: datetime,
) -> Tuple[datetime, datetime]:
    cfg = getattr(
        settings,
        "CME_CHATBOT_WORKING_HOURS",
        {
            "start": (9, 0),
            "end": (18, 0),
            "windows": {
                "morning": ((9, 0), (12, 0)),
                "afternoon": ((12, 0), (17, 0)),
                "evening": ((17, 0), (21, 0)),
            },
        },
    )
    if window_name and window_name in cfg["windows"]:
        (sh, sm), (eh, em) = cfg["windows"][window_name]
    else:
        (sh, sm) = cfg["start"]
        (eh, em) = cfg["end"]

    w_start_local = tz.localize(datetime.combine(target_date, time(sh, sm)))
    w_end_local = tz.localize(datetime.combine(target_date, time(eh, em)))
    if target_date == now_local.date() and now_local > w_start_local:
        # Round up to next 15-min boundary
        mins = now_local.minute
        rem = (15 - (mins % 15)) % 15
        rounded = (now_local + timedelta(minutes=rem)).replace(second=0, microsecond=0)
        if rounded > w_start_local:
            w_start_local = rounded
    return w_start_local.astimezone(pytz.utc), w_end_local.astimezone(pytz.utc)


def _find_free_slots(
    user,
    target_date: date,
    duration_minutes: int,
    window_name: Optional[str],
    tz: pytz.BaseTzInfo,
    now_local: datetime,
    max_slots: int = 5,
) -> List[Dict[str, Any]]:
    w_start_utc, w_end_utc = _get_working_window_bounds(target_date, window_name, tz, now_local)
    if w_end_utc <= w_start_utc:
        return []

    busy = _collect_busy_intervals(user, w_start_utc, w_end_utc, tz)
    merged: List[Tuple[datetime, datetime]] = []
    for bs, be, _ in busy:
        cs = max(bs, w_start_utc)
        ce = min(be, w_end_utc)
        if ce <= cs:
            continue
        if not merged or cs > merged[-1][1]:
            merged.append((cs, ce))
        else:
            merged[-1] = (merged[-1][0], max(merged[-1][1], ce))

    needed = timedelta(minutes=duration_minutes)
    slots: List[Dict[str, Any]] = []
    cursor = w_start_utc
    for bs, be in merged:
        if bs - cursor >= needed:
            slot_end = cursor + needed
            slots.append(_format_slot(cursor, slot_end, tz))
            if len(slots) >= max_slots:
                return slots
        if be > cursor:
            cursor = be
    if w_end_utc - cursor >= needed and len(slots) < max_slots:
        slots.append(_format_slot(cursor, cursor + needed, tz))
    return slots


def _format_slot(start_utc: datetime, end_utc: datetime, tz: pytz.BaseTzInfo) -> Dict[str, Any]:
    sl = start_utc.astimezone(tz)
    el = end_utc.astimezone(tz)
    return {
        "start_utc": start_utc.isoformat(),
        "end_utc": end_utc.isoformat(),
        "start_local": sl.strftime("%Y-%m-%d %I:%M %p"),
        "end_local": el.strftime("%Y-%m-%d %I:%M %p"),
        "label": f"{sl.strftime('%I:%M %p').lstrip('0')} - {el.strftime('%I:%M %p').lstrip('0')}",
    }


def _load_or_create_conversation(user, conversation_id: Optional[str]) -> Tuple[ChatbotConversation, Dict[str, Any]]:
    now = timezone.now()
    # Clean expired state on this user
    ChatbotConversation.objects.filter(user=user, expires_at__lte=now).delete()

    conv = None
    if conversation_id:
        try:
            conv_uuid = uuid.UUID(str(conversation_id))
            conv = ChatbotConversation.objects.filter(
                user=user, conversation_id=conv_uuid, expires_at__gt=now
            ).first()
        except ValueError:
            conv = None

    if conv is None:
        conv = ChatbotConversation.objects.create(
            user=user,
            state_json="{}",
            expires_at=now + timedelta(minutes=CONVERSATION_TTL_MINUTES),
        )
    try:
        state = json.loads(conv.state_json or "{}")
    except json.JSONDecodeError:
        state = {}
    return conv, state


def _save_conversation_state(conv: ChatbotConversation, state: Dict[str, Any]) -> None:
    conv.state_json = json.dumps(state)
    conv.expires_at = timezone.now() + timedelta(minutes=CONVERSATION_TTL_MINUTES)
    conv.save(update_fields=["state_json", "expires_at", "updated_at"])


def _build_sanitized_context_for_llm(state: Dict[str, Any]) -> Optional[str]:
    parts = []
    if state.get("last_event_title"):
        parts.append(f"last_event_title={state['last_event_title']!r}")
    if state.get("last_date_expr"):
        parts.append(f"last_date_expr={state['last_date_expr']!r}")
    return ", ".join(parts) if parts else None


def _resolve_target_calendar_for_action(
    user,
    calendar_name: Optional[str],
    calendar_uuid: Optional[str],
    for_write: bool,
) -> Tuple[Optional[Calendar], Optional[Dict[str, Any]]]:
    if calendar_name:
        low = calendar_name.strip().lower()
        cals = _accessible_calendars_qs(user)
        if low in ("internal", "internal schedule", "internal cme schedule", "cme schedule"):
            matches = list(cals.filter(is_internal=True))
        elif low in ("personal", "personal calendar", "my calendar"):
            matches = list(cals.filter(user=user, is_internal=False))
        else:
            q_cal = calendar_name.strip()
            matches = list(cals.filter(name__icontains=q_cal))
            if not matches:
                q_trimmed = re.sub(r"\s+(?:calendar|schedule)$", "", q_cal, flags=re.IGNORECASE).strip()
                if q_trimmed and q_trimmed != q_cal:
                    matches = list(cals.filter(name__icontains=q_trimmed))

        if not matches:
            return None, {
                "status": "error",
                "message": f"Calendar '{calendar_name}' was not found or you do not have access to it.",
                "error": "calendar_not_found_or_denied",
            }
        if len(matches) > 1:
            return None, {
                "status": "clarification_required",
                "message": "Multiple calendars match that name. Which calendar did you mean?",
                "clarification": f"Please specify one of: {', '.join(c.name for c in matches)}",
                "options": [{"uuid": str(c.uuid), "name": c.name} for c in matches],
            }
        cal = matches[0]
        if for_write and not _can_edit_calendar(user, cal):
            return None, {
                "status": "permission_denied",
                "message": f"Permission denied: you have read-only access to '{cal.name}'.",
                "error": "calendar_write_forbidden",
            }
        return cal, None

    if calendar_uuid:
        try:
            cal_uid = uuid.UUID(str(calendar_uuid))
        except ValueError:
            return None, {"status": "error", "message": "Invalid calendar UUID.", "error": "invalid_calendar_uuid"}
        cal = _accessible_calendars_qs(user).filter(uuid=cal_uid).first()
        if not cal:
            return None, {
                "status": "permission_denied",
                "message": "Calendar not found or access denied.",
                "error": "calendar_not_accessible",
            }
        if for_write and not _can_edit_calendar(user, cal):
            return None, {
                "status": "permission_denied",
                "message": f"Permission denied: you do not have write permission on '{cal.name}'.",
                "error": "calendar_write_forbidden",
            }
        return cal, None

    return _get_or_create_default_personal_calendar(user), None


def _find_matching_events(
    user,
    query: Optional[str],
    target_date: Optional[date],
    tz: pytz.BaseTzInfo,
    resolved_event_id: Optional[int] = None,
) -> List[Event]:
    cals = _accessible_calendars_qs(user)
    qs = Event.objects.filter(calendar__in=cals).select_related("calendar")
    if resolved_event_id is not None:
        ev = qs.filter(id=resolved_event_id).first()
        return [ev] if ev else []
    if query:
        q_clean = query.strip()
        exact_qs = qs.filter(Q(title__icontains=q_clean) | Q(description__icontains=q_clean))
        if exact_qs.exists():
            qs = exact_qs
        else:
            # General fallback for pluralized or slightly decorated target queries (e.g. "workout sessions" -> "workout")
            tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9]+", q_clean)]
            noise = {"recurring", "series", "session", "sessions", "event", "events", "meeting", "meetings"}
            core = [t for t in tokens if t not in noise] or tokens
            stems = [t[:-1] if len(t) > 3 and t.endswith("s") else t for t in core]
            if stems:
                q_obj = Q()
                for st in stems:
                    q_obj &= (Q(title__icontains=st) | Q(description__icontains=st))
                qs = qs.filter(q_obj)
            else:
                qs = exact_qs
    candidates = list(qs.order_by("start_date", "id"))
    if target_date is None:
        return candidates

    # Filter candidates that occur on target_date (single or recurring)
    day_start_utc = tz.localize(datetime.combine(target_date, time(0, 0, 0))).astimezone(pytz.utc)
    day_end_utc = tz.localize(datetime.combine(target_date, time(23, 59, 59))).astimezone(pytz.utc)
    matched: List[Event] = []
    for ev in candidates:
        if _expand_event_occurrences(ev, day_start_utc, day_end_utc, tz):
            matched.append(ev)
    return matched


def _response_envelope(
    *,
    conversation_id: str,
    status: str,
    message: str,
    action: Optional[str] = None,
    clarification: Optional[str] = None,
    confirmation_required: bool = False,
    confirmation_token: Optional[str] = None,
    event: Optional[Dict[str, Any]] = None,
    events: Optional[List[Dict[str, Any]]] = None,
    alternatives: Optional[List[Dict[str, Any]]] = None,
    error: Optional[str] = None,
    meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    return {
        "conversation_id": conversation_id,
        "status": status,
        "message": message,
        "action": action,
        "clarification": clarification,
        "confirmation_required": confirmation_required,
        "confirmation_token": confirmation_token,
        "event": event,
        "events": events or [],
        "alternatives": alternatives or [],
        "error": error,
        "metadata": meta or {},
    }


def _create_pending_confirmation(
    user,
    conv: ChatbotConversation,
    action: str,
    payload: Dict[str, Any],
) -> ChatbotPendingConfirmation:
    now = timezone.now()
    ChatbotPendingConfirmation.objects.filter(user=user, expires_at__lte=now).delete()
    return ChatbotPendingConfirmation.objects.create(
        user=user,
        conversation=conv,
        action=action,
        payload_json=json.dumps(payload),
        expires_at=now + timedelta(minutes=CONFIRMATION_TTL_MINUTES),
    )


def process_chatbot_message(
    *,
    user,
    message_text: str,
    conversation_id: Optional[str] = None,
    calendar_uuid: Optional[str] = None,
    request_id: Optional[str] = None,
    tz_name: Optional[str] = None,
    reference_now: Optional[datetime] = None,
    allow_gemma: bool = True,
) -> Tuple[Dict[str, Any], int]:
    """Process one chatbot message end-to-end with strict safety, permissions, and idempotency."""
    tz, resolved_tz_name = _get_timezone(tz_name)
    now_local = (
        reference_now.astimezone(tz)
        if reference_now and reference_now.tzinfo
        else (tz.localize(reference_now) if reference_now else datetime.now(tz))
    )

    # Atomic idempotency check
    if request_id:
        now = timezone.now()
        ChatbotIdempotencyRecord.objects.filter(user=user, expires_at__lte=now).delete()
        existing = ChatbotIdempotencyRecord.objects.filter(
            user=user, request_id=request_id, expires_at__gt=now
        ).first()
        if existing:
            cached = json.loads(existing.response_json)
            cached.setdefault("metadata", {})["idempotent_replay"] = True
            return cached, 200

    conv, state = _load_or_create_conversation(user, conversation_id)

    # Step 1: Deterministic Python parser first
    py_res = parse_calendar_command(message_text, context=state)
    py_status = py_res["status"]
    meta = dict(py_res["metadata"])

    if py_status == "safe_noop":
        state.pop("pending_clarification", None)
        _save_conversation_state(conv, state)
        resp = _response_envelope(
            conversation_id=str(conv.conversation_id),
            status="safe_noop",
            message=py_res["payload"]["clarification"],
            action="general_response",
            meta={"route": "python_safe_noop"},
        )
        return resp, 200

    if py_status == "rejected_unsafe":
        resp = _response_envelope(
            conversation_id=str(conv.conversation_id),
            status="rejected",
            message=py_res["payload"]["clarification"],
            action="clarify",
            clarification=py_res["payload"]["clarification"],
            error="unsafe_instruction_rejected",
            meta={"route": "python_rejected_unsafe"},
        )
        return resp, 400

    if py_status == "rejected_unsupported":
        resp = _response_envelope(
            conversation_id=str(conv.conversation_id),
            status="unsupported",
            message=py_res["payload"]["clarification"],
            action="general_response",
            error="unsupported_non_calendar",
            meta={"route": "python_rejected_unsupported"},
        )
        return resp, 200

    # Step 2: Gemma fallback ONLY if deterministic parser marked unsupported_for_gemma
    source = "python"
    candidate_payload = py_res["payload"]
    route_tag = f"python_{py_status}"

    if py_status == "unsupported_for_gemma":
        if not allow_gemma:
            resp = _response_envelope(
                conversation_id=str(conv.conversation_id),
                status="clarification_required",
                message="I could not understand that command offline without local AI. Please rephrase.",
                action="clarify",
                clarification="Please rephrase with a clear calendar command (e.g., schedule, move, delete, show, or check availability).",
                error="gemma_disabled",
                meta={"route": "unsupported_no_gemma"},
            )
            return resp, 200

        g_parsed, _, _, g_err, _ = call_gemma_intent(
            message_text,
            context_summary=_build_sanitized_context_for_llm(state),
        )
        if g_err or g_parsed is None:
            resp = _response_envelope(
                conversation_id=str(conv.conversation_id),
                status="service_unavailable",
                message="Local AI assistant is temporarily unavailable, and that phrasing needs AI interpretation. Simple deterministic commands still work.",
                action="clarify",
                clarification="Please use a direct command (e.g., 'Schedule meeting tomorrow at 10 AM for 1 hour') or check Ollama.",
                error=g_err or "gemma_unavailable",
                meta={"route": "gemma_unavailable"},
            )
            return resp, 503

        source = "gemma"
        candidate_payload = g_parsed
        route_tag = "gemma_fallback"

    # Step 3: Strict semantic validation + deterministic temporal resolution
    val = validate_and_resolve(
        message_text,
        candidate_payload,
        source=source,
        meta=meta,
        context=state,
        reference_now=now_local,
        tz_name=resolved_tz_name,
    )

    if not val["valid"] or val["status"] == "needs_clarification":
        if val.get("missing"):
            state["pending_clarification"] = {
                "payload": val["payload"],
                "missing": val["missing"],
            }
            _save_conversation_state(conv, state)
        resp = _response_envelope(
            conversation_id=str(conv.conversation_id),
            status="clarification_required",
            message=val["clarification"],
            action=val["payload"].get("action") or "clarify",
            clarification=val["clarification"],
            error=",".join(val["errors"]) if val["errors"] else None,
            meta={"route": route_tag, "validation_errors": val["errors"]},
        )
        return resp, 200

    if val["status"] == "general_response":
        resp = _response_envelope(
            conversation_id=str(conv.conversation_id),
            status="completed",
            message=val["clarification"],
            action="general_response",
            meta={"route": route_tag},
        )
        return resp, 200

    # Clear pending clarification once a valid action is parsed
    state.pop("pending_clarification", None)

    # Step 4: Execute authorized calendar action
    payload = val["payload"]
    resolved = val["resolved"]
    action = payload["action"]
    resp, http_status = _execute_validated_action(
        user=user,
        conv=conv,
        state=state,
        action=action,
        payload=payload,
        resolved=resolved,
        meta=val["metadata"],
        calendar_uuid=calendar_uuid,
        tz=tz,
        now_local=now_local,
        route_tag=route_tag,
    )

    # Record idempotency on successful writes (HTTP 200/201) when request_id supplied
    if request_id and http_status in (200, 201) and resp.get("status") == "completed":
        try:
            ChatbotIdempotencyRecord.objects.create(
                user=user,
                request_id=request_id,
                response_json=json.dumps(resp),
                expires_at=timezone.now() + timedelta(hours=IDEMPOTENCY_TTL_HOURS),
            )
        except IntegrityError:
            pass

    return resp, http_status


def _execute_validated_action(
    *,
    user,
    conv: ChatbotConversation,
    state: Dict[str, Any],
    action: str,
    payload: Dict[str, Any],
    resolved: Dict[str, Any],
    meta: Dict[str, Any],
    calendar_uuid: Optional[str],
    tz: pytz.BaseTzInfo,
    now_local: datetime,
    route_tag: str,
) -> Tuple[Dict[str, Any], int]:
    conv_id = str(conv.conversation_id)

    # ---- CREATE EVENT / TASK ----
    if action == "create_event":
        cal, err_obj = _resolve_target_calendar_for_action(
            user, payload.get("calendar_name"), calendar_uuid, for_write=True
        )
        if err_obj:
            http_code = 403 if err_obj["status"] == "permission_denied" else 200
            return _response_envelope(
                conversation_id=conv_id,
                status=err_obj["status"],
                message=err_obj["message"],
                action=action,
                clarification=err_obj.get("clarification"),
                error=err_obj.get("error"),
                meta={"route": route_tag},
            ), http_code

        start_utc: datetime = resolved["start_utc"]
        end_utc: datetime = resolved["end_utc"]
        is_all_day = bool(payload.get("all_day"))
        desc = payload.get("description") or ""
        if meta.get("is_task") and "[Task]" not in desc:
            desc = f"[Task] {desc}".strip()

        # Conflict check (unless all-day reminder/task without strict block)
        if not is_all_day:
            conflicts = _collect_busy_intervals(user, start_utc, end_utc, tz)
            if conflicts:
                dur_mins = max(15, int((end_utc - start_utc).total_seconds() // 60))
                alts = _find_free_slots(user, start_utc.astimezone(tz).date(), dur_mins, None, tz, now_local, max_slots=3)
                conflict_titles = ", ".join(c[2].title for c in conflicts[:3])
                token_obj = _create_pending_confirmation(
                    user,
                    conv,
                    "create_event_override",
                    {
                        "calendar_uuid": str(cal.uuid),
                        "title": payload["title"],
                        "description": desc,
                        "location": payload.get("location") or "",
                        "start_utc": start_utc.isoformat(),
                        "end_utc": end_utc.isoformat(),
                        "all_day": is_all_day,
                        "recurring_rule": resolved.get("recurring_rule") or "",
                        "recurrence_until": resolved["recurrence_until_utc"].isoformat() if resolved.get("recurrence_until_utc") else None,
                    },
                )
                return _response_envelope(
                    conversation_id=conv_id,
                    status="confirmation_required",
                    message=f"Time conflict with existing event(s): {conflict_titles}. Confirm to schedule anyway, or pick a suggested free slot.",
                    action=action,
                    confirmation_required=True,
                    confirmation_token=str(token_obj.token),
                    events=[c[2].to_dict() for c in conflicts[:3]],
                    alternatives=alts,
                    meta={
                        "route": route_tag,
                        "conflict_count": len(conflicts),
                        "pending_event": {
                            "title": payload["title"],
                            "date_local": start_utc.astimezone(tz).date().isoformat(),
                            "duration_minutes": dur_mins,
                            "location": payload.get("location") or "",
                            "calendar_uuid": str(cal.uuid),
                            "calendar_name": cal.name,
                        },
                    },
                ), 200

        starts = resolved.get("weekday_starts_utc") or [start_utc]
        dur_td = end_utc - start_utc
        created_events: List[Event] = []

        with transaction.atomic():
            for st in starts:
                en = st if is_all_day else (st + dur_td)
                ev = Event.objects.create(
                    calendar=cal,
                    user=user,
                    title=payload["title"],
                    description=desc,
                    location=payload.get("location") or "",
                    start_date=st,
                    end_date=en,
                    all_day=is_all_day,
                    recurring_rule=resolved.get("recurring_rule") or "",
                    recurrence_until=resolved.get("recurrence_until_utc"),
                )
                created_events.append(ev)
                ev_dict = ev.to_dict()
                cal_uid = str(cal.uuid)
                transaction.on_commit(
                    lambda c_uid=cal_uid, d=ev_dict: _broadcast_calendar_update(c_uid, "create", d)
                )

        first_ev = created_events[0]
        state["last_event_id"] = first_ev.id
        state["last_event_title"] = first_ev.title
        state["last_date_expr"] = payload.get("date_expr")
        _save_conversation_state(conv, state)

        kind_lbl = "task" if meta.get("is_task") else "event"
        msg = f"Created {kind_lbl} '{first_ev.title}' on {cal.name}."
        if len(created_events) > 1:
            msg = f"Created {len(created_events)} weekly recurring '{first_ev.title}' series on {cal.name}."
        return _response_envelope(
            conversation_id=conv_id,
            status="completed",
            message=msg,
            action=action,
            event=first_ev.to_dict(),
            events=[e.to_dict() for e in created_events],
            meta={"route": route_tag, "is_task": bool(meta.get("is_task")), "calendar_name": cal.name},
        ), 201

    # ---- SCHEDULE IN FREE SLOT ----
    if action == "schedule_in_free_slot":
        cal, err_obj = _resolve_target_calendar_for_action(
            user, payload.get("calendar_name"), calendar_uuid, for_write=True
        )
        if err_obj:
            http_code = 403 if err_obj["status"] == "permission_denied" else 200
            return _response_envelope(
                conversation_id=conv_id,
                status=err_obj["status"],
                message=err_obj["message"],
                action=action,
                error=err_obj.get("error"),
                meta={"route": route_tag},
            ), http_code

        t_date: date = resolved["target_date"]
        dur_mins: int = resolved["duration_minutes"]
        win_name: Optional[str] = resolved.get("time_window")
        title = payload.get("title") or "Meeting"

        slots = _find_free_slots(user, t_date, dur_mins, win_name, tz, now_local, max_slots=3)
        if not slots:
            # Suggest slots across full working day as fallback alternatives
            full_day_alts = _find_free_slots(user, t_date, dur_mins, None, tz, now_local, max_slots=3) if win_name else []
            return _response_envelope(
                conversation_id=conv_id,
                status="no_slots_available",
                message=f"No {dur_mins}-minute free slot was found on {t_date.isoformat()}" + (f" ({win_name})" if win_name else "") + ".",
                action=action,
                alternatives=full_day_alts,
                meta={"route": route_tag},
            ), 200

        chosen = slots[0]
        s_utc = dateutil_parser.isoparse(chosen["start_utc"])
        e_utc = dateutil_parser.isoparse(chosen["end_utc"])

        with transaction.atomic():
            # Recheck availability immediately before saving
            if _collect_busy_intervals(user, s_utc, e_utc, tz):
                return _response_envelope(
                    conversation_id=conv_id,
                    status="conflict_retry",
                    message="That slot just became busy; please try again.",
                    action=action,
                    alternatives=slots[1:],
                    meta={"route": route_tag},
                ), 409
            ev = Event.objects.create(
                calendar=cal,
                user=user,
                title=title,
                description=payload.get("description") or "",
                location=payload.get("location") or "",
                start_date=s_utc,
                end_date=e_utc,
                all_day=False,
            )
            ev_dict = ev.to_dict()
            cal_uid = str(cal.uuid)
            transaction.on_commit(lambda c_uid=cal_uid, d=ev_dict: _broadcast_calendar_update(c_uid, "create", d))

        state["last_event_id"] = ev.id
        state["last_event_title"] = ev.title
        state["last_date_expr"] = payload.get("date_expr")
        _save_conversation_state(conv, state)

        return _response_envelope(
            conversation_id=conv_id,
            status="completed",
            message=f"Scheduled '{ev.title}' in available slot {chosen['label']} on {t_date.isoformat()} ({cal.name}).",
            action=action,
            event=ev_dict,
            alternatives=slots[1:],
            meta={"route": route_tag},
        ), 201

    # ---- UPDATE / RESCHEDULE EVENT ----
    if action == "update_event":
        matches = _find_matching_events(
            user,
            payload.get("target_query"),
            resolved.get("target_date"),
            tz,
            resolved_event_id=meta.get("resolved_event_id"),
        )
        if not matches:
            return _response_envelope(
                conversation_id=conv_id,
                status="not_found",
                message="No matching event was found to update.",
                action=action,
                clarification="Please check the event title or date and try again.",
                meta={"route": route_tag},
            ), 404
        if len(matches) > 1:
            return _response_envelope(
                conversation_id=conv_id,
                status="clarification_required",
                message="Multiple events matched your request. Which one would you like to update?",
                action=action,
                clarification="Please specify the exact event title or date/time.",
                events=[e.to_dict() for e in matches[:5]],
                meta={"route": route_tag},
            ), 200

        target_ev = matches[0]
        if not _can_edit_calendar(user, target_ev.calendar):
            return _response_envelope(
                conversation_id=conv_id,
                status="permission_denied",
                message=f"Permission denied: you do not have permission to edit '{target_ev.title}' on '{target_ev.calendar.name}'.",
                action=action,
                error="event_write_forbidden",
                meta={"route": route_tag},
            ), 403

        # Guard: Never silently mutate an entire recurring series on a single-occurrence edit
        if target_ev.recurring_rule and resolved.get("target_date"):
            return _response_envelope(
                conversation_id=conv_id,
                status="clarification_required",
                message=f"'{target_ev.title}' is a recurring series. Editing an individual occurrence will not silently change the entire series.",
                action=action,
                clarification="Please confirm whether you want to reschedule the entire recurring series or delete this occurrence and create a standalone event.",
                event=target_ev.to_dict(),
                meta={"route": route_tag, "recurring_edit_guard": True},
            ), 200

        existing_start_utc = _normalize_utc(target_ev.start_date)
        existing_end_utc = _normalize_utc(target_ev.end_date)
        existing_dur = max(timedelta(minutes=15), existing_end_utc - existing_start_utc)

        shift_mins = meta.get("relative_shift_minutes")
        if shift_mins is not None:
            new_start_utc = existing_start_utc + timedelta(minutes=shift_mins)
            new_end_utc = existing_end_utc + timedelta(minutes=shift_mins)
        else:
            cur_local_start = existing_start_utc.astimezone(tz)
            new_date = resolved.get("new_date") or cur_local_start.date()
            new_time = resolved.get("new_start_time") or cur_local_start.time()
            new_local_start = tz.localize(datetime.combine(new_date, new_time))
            new_start_utc = new_local_start.astimezone(pytz.utc)
            if payload.get("duration_minutes") is not None:
                new_end_utc = new_start_utc + timedelta(minutes=payload["duration_minutes"])
            elif resolved.get("new_end_time") is not None:
                new_local_end = tz.localize(datetime.combine(new_date, resolved["new_end_time"]))
                new_end_utc = new_local_end.astimezone(pytz.utc)
            else:
                new_end_utc = new_start_utc + existing_dur

        with transaction.atomic():
            target_ev.start_date = new_start_utc
            target_ev.end_date = new_end_utc
            target_ev.save(update_fields=["start_date", "end_date"])
            ev_dict = target_ev.to_dict()
            cal_uid = str(target_ev.calendar.uuid)
            transaction.on_commit(lambda c_uid=cal_uid, d=ev_dict: _broadcast_calendar_update(c_uid, "update", d))

        state["last_event_id"] = target_ev.id
        state["last_event_title"] = target_ev.title
        _save_conversation_state(conv, state)

        return _response_envelope(
            conversation_id=conv_id,
            status="completed",
            message=f"Updated '{target_ev.title}' to {new_start_utc.astimezone(tz).strftime('%Y-%m-%d %I:%M %p')}.",
            action=action,
            event=ev_dict,
            meta={"route": route_tag, "calendar_name": target_ev.calendar.name},
        ), 200

    # ---- DELETE EVENT (ALWAYS REQUIRES CONFIRMATION) ----
    if action == "delete_event":
        matches = _find_matching_events(
            user,
            payload.get("target_query"),
            resolved.get("target_date"),
            tz,
            resolved_event_id=meta.get("resolved_event_id"),
        )
        if not matches:
            return _response_envelope(
                conversation_id=conv_id,
                status="not_found",
                message="No matching event was found to delete.",
                action=action,
                clarification="Please verify the event title or date.",
                meta={"route": route_tag},
            ), 404
        if len(matches) > 1:
            return _response_envelope(
                conversation_id=conv_id,
                status="clarification_required",
                message="Multiple events matched your delete request. Which one did you want to delete?",
                action=action,
                clarification="Please specify the exact event title or date.",
                events=[e.to_dict() for e in matches[:5]],
                meta={"route": route_tag},
            ), 200

        target_ev = matches[0]
        if not _can_edit_calendar(user, target_ev.calendar):
            return _response_envelope(
                conversation_id=conv_id,
                status="permission_denied",
                message=f"Permission denied: you do not have permission to delete '{target_ev.title}' on '{target_ev.calendar.name}'.",
                action=action,
                error="event_delete_forbidden",
                meta={"route": route_tag},
            ), 403

        del_mode = payload.get("delete_mode")
        if target_ev.recurring_rule and not del_mode:
            return _response_envelope(
                conversation_id=conv_id,
                status="clarification_required",
                message=f"'{target_ev.title}' is a recurring event. Which occurrence(s) should be deleted?",
                action=action,
                clarification="Please specify: only this occurrence, this and following occurrences, or the entire series.",
                event=target_ev.to_dict(),
                meta={"route": route_tag, "requires_scope": True},
            ), 200

        occ_date_iso: Optional[str] = None
        if target_ev.recurring_rule and del_mode in ("this_occurrence", "this_and_following"):
            t_date = resolved.get("target_date")
            if t_date:
                if target_ev.all_day:
                    occ_date_iso = t_date.isoformat()
                else:
                    local_t = _normalize_utc(target_ev.start_date).astimezone(tz).time()
                    occ_date_iso = tz.localize(datetime.combine(t_date, local_t)).isoformat()
            else:
                # Default occurrence if unspecified: nearest upcoming occurrence from reference time
                ev_start = _normalize_utc(target_ev.start_date)
                occs = _expand_event_occurrences(
                    target_ev,
                    now_local.astimezone(pytz.utc) - timedelta(days=1),
                    now_local.astimezone(pytz.utc) + timedelta(days=90),
                    tz,
                )
                if occs:
                    occ_date_iso = occs[0][0].date().isoformat() if target_ev.all_day else occs[0][0].isoformat()
                else:
                    occ_date_iso = ev_start.date().isoformat() if target_ev.all_day else ev_start.isoformat()

        token_obj = _create_pending_confirmation(
            user,
            conv,
            "delete_event",
            {
                "event_id": target_ev.id,
                "calendar_uuid": str(target_ev.calendar.uuid),
                "delete_mode": del_mode or "entire_series",
                "occurrence_date": occ_date_iso,
            },
        )
        return _response_envelope(
            conversation_id=conv_id,
            status="confirmation_required",
            message=f"Please confirm deleting '{target_ev.title}'" + (f" ({del_mode})" if del_mode else "") + ".",
            action=action,
            confirmation_required=True,
            confirmation_token=str(token_obj.token),
            event=target_ev.to_dict(),
            meta={
                "route": route_tag,
                "delete_mode": del_mode or "entire_series",
                "occurrence_date": occ_date_iso,
                "calendar_name": target_ev.calendar.name,
            },
        ), 200

    # ---- CHECK AVAILABILITY ----
    if action == "check_availability":
        t_date: date = resolved["target_date"]
        if resolved.get("window_start_utc") and resolved.get("window_end_utc"):
            ws = resolved["window_start_utc"]
            we = resolved["window_end_utc"]
            busy = _collect_busy_intervals(user, ws, we, tz)
            if not busy:
                return _response_envelope(
                    conversation_id=conv_id,
                    status="completed",
                    message=f"You are free on {t_date.isoformat()} between {payload['start_time_expr']} and {payload['end_time_expr']}.",
                    action=action,
                    alternatives=[_format_slot(ws, we, tz)],
                    meta={"route": route_tag, "is_free": True},
                ), 200
            dur_mins = resolved.get("duration_minutes") or 60
            alts = _find_free_slots(user, t_date, dur_mins, None, tz, now_local, max_slots=3)
            return _response_envelope(
                conversation_id=conv_id,
                status="completed",
                message=f"You have {len(busy)} conflicting event(s) during that time on {t_date.isoformat()}.",
                action=action,
                events=[b[2].to_dict() for b in busy],
                alternatives=alts,
                meta={"route": route_tag, "is_free": False},
            ), 200

        slots = _find_free_slots(
            user,
            t_date,
            resolved["duration_minutes"],
            resolved.get("time_window"),
            tz,
            now_local,
            max_slots=5,
        )
        if not slots:
            return _response_envelope(
                conversation_id=conv_id,
                status="completed",
                message=f"No {resolved['duration_minutes']}-minute open slots found on {t_date.isoformat()}.",
                action=action,
                alternatives=[],
                meta={"route": route_tag, "is_free": False},
            ), 200
        return _response_envelope(
            conversation_id=conv_id,
            status="completed",
            message=f"Found {len(slots)} available {resolved['duration_minutes']}-minute slot(s) on {t_date.isoformat()}: {', '.join(s['label'] for s in slots)}.",
            action=action,
            alternatives=slots,
            meta={"route": route_tag, "is_free": True},
        ), 200

    # ---- LIST / COUNT / SEARCH / UPCOMING / CONFLICTS ----
    cals = _accessible_calendars_qs(user)
    if action == "list_events":
        rs, re_ = resolved["range_start_utc"], resolved["range_end_utc"]
        ev_qs = Event.objects.filter(calendar__in=cals).select_related("calendar")
        if payload.get("target_query") == "[Task]":
            ev_qs = ev_qs.filter(description__icontains="[Task]")
        found = []
        for ev in ev_qs.order_by("start_date"):
            occs = _expand_event_occurrences(ev, rs, re_, tz)
            if occs:
                d = ev.to_dict()
                d["occurrence_count_in_range"] = len(occs)
                found.append(d)
        return _response_envelope(
            conversation_id=conv_id,
            status="completed",
            message=f"Found {len(found)} event(s) for {payload['date_expr']}.",
            action=action,
            events=found,
            meta={"route": route_tag, "count": len(found)},
        ), 200

    if action == "count_events":
        if "range_start_utc" in resolved:
            rs, re_ = resolved["range_start_utc"], resolved["range_end_utc"]
        else:
            rs = tz.localize(datetime.combine(now_local.date(), time(0, 0, 0))).astimezone(pytz.utc)
            re_ = rs + timedelta(days=7)
        ev_qs = Event.objects.filter(calendar__in=cals)
        kw = (payload.get("target_query") or "").strip().lower()
        if kw and kw not in ("meetings", "events"):
            ev_qs = ev_qs.filter(Q(title__icontains=kw) | Q(description__icontains=kw))
        total_occ = 0
        matched_events = []
        for ev in ev_qs:
            occs = _expand_event_occurrences(ev, rs, re_, tz)
            if occs:
                total_occ += len(occs)
                matched_events.append(ev.to_dict())
        return _response_envelope(
            conversation_id=conv_id,
            status="completed",
            message=f"You have {total_occ} scheduled occurrence(s)" + (f" for {payload['date_expr']}" if payload.get("date_expr") else "") + ".",
            action=action,
            events=matched_events,
            meta={"route": route_tag, "count": total_occ},
        ), 200

    if action == "search_events":
        kw = (payload.get("target_query") or "").strip()
        ev_qs = Event.objects.filter(calendar__in=cals).filter(
            Q(title__icontains=kw) | Q(description__icontains=kw) | Q(location__icontains=kw)
        ).order_by("start_date")
        found = [ev.to_dict() for ev in ev_qs[:25]]
        return _response_envelope(
            conversation_id=conv_id,
            status="completed",
            message=f"Found {len(found)} event(s) matching '{kw}'.",
            action=action,
            events=found,
            meta={"route": route_tag, "count": len(found)},
        ), 200

    if action == "get_upcoming_events":
        limit = meta.get("result_limit") or 10
        now_utc = now_local.astimezone(pytz.utc)
        horizon_utc = now_utc + timedelta(days=30)
        upcoming_items: List[Tuple[datetime, Dict[str, Any]]] = []
        for ev in Event.objects.filter(calendar__in=cals):
            for occ_s, occ_e in _expand_event_occurrences(ev, now_utc, horizon_utc, tz):
                if occ_e >= now_utc:
                    d = ev.to_dict()
                    d["occurrence_start"] = occ_s.isoformat()
                    upcoming_items.append((occ_s, d))
        upcoming_items.sort(key=lambda x: x[0])
        out_events = [item[1] for item in upcoming_items[:limit]]
        return _response_envelope(
            conversation_id=conv_id,
            status="completed",
            message=f"Showing {len(out_events)} upcoming event(s).",
            action=action,
            events=out_events,
            meta={"route": route_tag, "count": len(out_events)},
        ), 200

    if action == "detect_conflicts":
        if "range_start_utc" in resolved:
            rs, re_ = resolved["range_start_utc"], resolved["range_end_utc"]
        else:
            rs = tz.localize(datetime.combine(now_local.date(), time(0, 0, 0))).astimezone(pytz.utc)
            re_ = rs + timedelta(days=7)
        busy = _collect_busy_intervals(user, rs, re_, tz)
        overlaps: List[Dict[str, Any]] = []
        seen_pairs = set()
        for i in range(len(busy)):
            s1, e1, ev1 = busy[i]
            if ev1.all_day:
                continue
            for j in range(i + 1, len(busy)):
                s2, e2, ev2 = busy[j]
                if ev2.all_day:
                    continue
                if s2 >= e1:
                    break
                pair_key = tuple(sorted([ev1.id, ev2.id]) + [s2.isoformat()])
                if pair_key not in seen_pairs:
                    seen_pairs.add(pair_key)
                    overlaps.append({
                        "event_a": ev1.to_dict(),
                        "event_b": ev2.to_dict(),
                        "overlap_start": max(s1, s2).astimezone(tz).isoformat(),
                        "overlap_end": min(e1, e2).astimezone(tz).isoformat(),
                    })
        return _response_envelope(
            conversation_id=conv_id,
            status="completed",
            message=f"Detected {len(overlaps)} overlapping conflict(s).",
            action=action,
            events=overlaps,
            meta={"route": route_tag, "conflict_count": len(overlaps)},
        ), 200

    return _response_envelope(
        conversation_id=conv_id,
        status="error",
        message="Unsupported action.",
        action=action,
        error="unsupported_action",
    ), 400


def confirm_pending_action(
    *,
    user,
    confirmation_token: str,
    decision: str = "confirm",
    tz_name: Optional[str] = None,
) -> Tuple[Dict[str, Any], int]:
    """Atomically validate, consume, recheck permissions, and execute a pending confirmation."""
    tz, _ = _get_timezone(tz_name)
    try:
        token_uuid = uuid.UUID(str(confirmation_token))
    except ValueError:
        return {"status": "error", "message": "Invalid confirmation token.", "error": "invalid_token"}, 400

    now = timezone.now()
    with transaction.atomic():
        # Atomic single-use claim prevents replay/race conditions
        claimed = ChatbotPendingConfirmation.objects.filter(
            token=token_uuid,
            user=user,
            consumed_at__isnull=True,
            expires_at__gt=now,
        ).update(consumed_at=now)

        if claimed == 0:
            exists_other = ChatbotPendingConfirmation.objects.filter(token=token_uuid).first()
            if exists_other and exists_other.user_id != user.id:
                return {"status": "permission_denied", "message": "Confirmation token belongs to another user.", "error": "token_user_mismatch"}, 403
            return {"status": "error", "message": "Confirmation token is invalid, expired, or already used.", "error": "token_invalid_or_replayed"}, 409

        token_obj = ChatbotPendingConfirmation.objects.select_related("conversation").get(token=token_uuid)
        conv_id = str(token_obj.conversation.conversation_id) if token_obj.conversation else ""

        if decision.lower() in ("cancel", "deny", "reject", "no"):
            return _response_envelope(
                conversation_id=conv_id,
                status="cancelled",
                message="Pending action cancelled. No calendar changes were made.",
                action=token_obj.action,
            ), 200

        data = json.loads(token_obj.payload_json)

        if token_obj.action == "create_event_override":
            cal = Calendar.objects.filter(uuid=data["calendar_uuid"]).first()
            if not cal or not _can_edit_calendar(user, cal):
                return _response_envelope(
                    conversation_id=conv_id,
                    status="permission_denied",
                    message="Permission denied: calendar access changed before confirmation.",
                    action="create_event",
                    error="permission_revoked",
                ), 403
            ev = Event.objects.create(
                calendar=cal,
                user=user,
                title=data["title"],
                description=data.get("description", ""),
                location=data.get("location", ""),
                start_date=dateutil_parser.isoparse(data["start_utc"]),
                end_date=dateutil_parser.isoparse(data["end_utc"]),
                all_day=bool(data.get("all_day")),
                recurring_rule=data.get("recurring_rule", ""),
                recurrence_until=dateutil_parser.isoparse(data["recurrence_until"]) if data.get("recurrence_until") else None,
            )
            ev_dict = ev.to_dict()
            cal_uid = str(cal.uuid)
            transaction.on_commit(lambda c_uid=cal_uid, d=ev_dict: _broadcast_calendar_update(c_uid, "create", d))
            return _response_envelope(
                conversation_id=conv_id,
                status="completed",
                message=f"Confirmed and created '{ev.title}' on {cal.name}.",
                action="create_event",
                event=ev_dict,
            ), 201

        if token_obj.action == "delete_event":
            ev = Event.objects.select_related("calendar").filter(id=data["event_id"]).first()
            if not ev:
                return _response_envelope(
                    conversation_id=conv_id,
                    status="not_found",
                    message="Target event no longer exists.",
                    action="delete_event",
                    error="event_already_deleted",
                ), 404
            if not ev.calendar or str(ev.calendar.uuid) != str(data["calendar_uuid"]) or not _can_edit_calendar(user, ev.calendar):
                return _response_envelope(
                    conversation_id=conv_id,
                    status="permission_denied",
                    message="Permission denied: you are no longer authorized to delete this event.",
                    action="delete_event",
                    error="permission_revoked",
                ), 403

            cal_uid = str(ev.calendar.uuid)
            mode = data.get("delete_mode", "entire_series")
            ev_title = ev.title

            if mode == "entire_series" or not ev.recurring_rule:
                ev_id = ev.id
                ev.delete()
                transaction.on_commit(
                    lambda c_uid=cal_uid, eid=ev_id: _broadcast_calendar_update(
                        c_uid, "delete", {"id": eid, "calendar_id": c_uid}
                    )
                )
                return _response_envelope(
                    conversation_id=conv_id,
                    status="completed",
                    message=f"Deleted '{ev_title}'.",
                    action="delete_event",
                    event={"id": ev_id, "calendar_id": cal_uid},
                ), 200

            occ_str = data.get("occurrence_date")
            if not occ_str:
                return _response_envelope(
                    conversation_id=conv_id,
                    status="error",
                    message="Missing occurrence date for recurring deletion.",
                    action="delete_event",
                    error="missing_occurrence_date",
                ), 400

            occ_dt = dateutil_parser.isoparse(occ_str)
            ev_start_utc = _normalize_utc(ev.start_date)
            if occ_dt.tzinfo is None:
                occ_utc = pytz.utc.localize(datetime.combine(occ_dt.date(), ev_start_utc.time())) if ev.all_day else pytz.utc.localize(occ_dt)
            else:
                occ_utc = occ_dt.astimezone(pytz.utc)

            if mode == "this_occurrence":
                exdates_dt = _parse_exdates_utc(ev.exception_dates)
                if occ_utc not in exdates_dt:
                    exdates_dt.append(occ_utc)
                ev.exception_dates = ",".join(dt.isoformat() for dt in exdates_dt)
                ev.save(update_fields=["exception_dates"])
                ev_dict = ev.to_dict()
                transaction.on_commit(
                    lambda c_uid=cal_uid, d=ev_dict: _broadcast_calendar_update(
                        c_uid, "update", d, delete_mode="this"
                    )
                )
                return _response_envelope(
                    conversation_id=conv_id,
                    status="completed",
                    message=f"Deleted occurrence of '{ev_title}'.",
                    action="delete_event",
                    event=ev_dict,
                ), 200

            if mode == "this_and_following":
                if occ_utc <= ev_start_utc:
                    ev_id = ev.id
                    ev.delete()
                    transaction.on_commit(
                        lambda c_uid=cal_uid, eid=ev_id: _broadcast_calendar_update(
                            c_uid, "delete", {"id": eid, "calendar_id": c_uid}
                        )
                    )
                    return _response_envelope(
                        conversation_id=conv_id,
                        status="completed",
                        message=f"Deleted entire series '{ev_title}' (from first occurrence).",
                        action="delete_event",
                        event={"id": ev_id, "calendar_id": cal_uid},
                    ), 200

                new_until = occ_utc - timedelta(seconds=1)
                if ev.recurrence_until:
                    existing_until = _normalize_utc(ev.recurrence_until)
                    if new_until < existing_until:
                        ev.recurrence_until = new_until
                else:
                    ev.recurrence_until = new_until

                exdates_dt = [dt for dt in _parse_exdates_utc(ev.exception_dates) if dt < occ_utc]
                ev.exception_dates = ",".join(dt.isoformat() for dt in exdates_dt) if exdates_dt else None
                ev.save(update_fields=["recurrence_until", "exception_dates"])
                ev_dict = ev.to_dict()
                transaction.on_commit(
                    lambda c_uid=cal_uid, d=ev_dict: _broadcast_calendar_update(
                        c_uid, "update", d, delete_mode="following"
                    )
                )
                return _response_envelope(
                    conversation_id=conv_id,
                    status="completed",
                    message=f"Deleted this and all following occurrences of '{ev_title}'.",
                    action="delete_event",
                    event=ev_dict,
                ), 200

    return {"status": "error", "message": "Unsupported confirmation action.", "error": "unsupported_confirmation_action"}, 400
