import json
import uuid
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from cal.models import ChatbotConversation
from .llm_client import check_ollama_health
from .services import confirm_pending_action, process_chatbot_message


def _unauthorized_json():
    return JsonResponse(
        {
            "status": "unauthorized",
            "message": "Authentication is required to access chatbot APIs.",
            "error": "authentication_required",
        },
        status=401,
    )


def _parse_json_body(request):
    try:
        data = json.loads(request.body.decode("utf-8") or "{}")
        if not isinstance(data, dict):
            return None, "Request body must be a JSON object."
        return data, None
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, "Invalid JSON request body."


@require_POST
def chatbot_message_view(request):
    if not request.user.is_authenticated:
        return _unauthorized_json()

    data, err = _parse_json_body(request)
    if err:
        return JsonResponse({"status": "error", "message": err, "error": "invalid_json"}, status=400)

    message_text = data.get("message")
    if not isinstance(message_text, str) or not message_text.strip():
        return JsonResponse(
            {"status": "error", "message": "Field 'message' must be a non-empty string.", "error": "missing_message"},
            status=400,
        )

    payload, status_code = process_chatbot_message(
        user=request.user,
        message_text=message_text,
        conversation_id=data.get("conversation_id"),
        calendar_uuid=data.get("calendar_uuid"),
        request_id=data.get("request_id"),
        tz_name=data.get("timezone"),
    )
    return JsonResponse(payload, status=status_code)


@require_POST
def chatbot_confirm_view(request):
    if not request.user.is_authenticated:
        return _unauthorized_json()

    data, err = _parse_json_body(request)
    if err:
        return JsonResponse({"status": "error", "message": err, "error": "invalid_json"}, status=400)

    token = data.get("confirmation_token")
    if not token:
        return JsonResponse(
            {"status": "error", "message": "Field 'confirmation_token' is required.", "error": "missing_token"},
            status=400,
        )

    decision = str(data.get("decision") or "confirm")
    payload, status_code = confirm_pending_action(
        user=request.user,
        confirmation_token=str(token),
        decision=decision,
        tz_name=data.get("timezone"),
    )
    return JsonResponse(payload, status=status_code)


@require_GET
def chatbot_health_view(request):
    if not request.user.is_authenticated:
        return _unauthorized_json()

    ollama_info = check_ollama_health()
    return JsonResponse(
        {
            "status": "ok",
            "deterministic_ready": True,
            "ollama": ollama_info,
            "hybrid_mode": "python_first_with_local_gemma",
        },
        status=200,
    )


@require_POST
def chatbot_reset_view(request):
    if not request.user.is_authenticated:
        return _unauthorized_json()

    data, err = _parse_json_body(request)
    if err:
        return JsonResponse({"status": "error", "message": err, "error": "invalid_json"}, status=400)

    conv_id = data.get("conversation_id")
    if conv_id:
        try:
            uid = uuid.UUID(str(conv_id))
            ChatbotConversation.objects.filter(user=request.user, conversation_id=uid).delete()
        except ValueError:
            return JsonResponse({"status": "error", "message": "Invalid conversation_id.", "error": "invalid_uuid"}, status=400)
    else:
        ChatbotConversation.objects.filter(user=request.user).delete()

    return JsonResponse(
        {
            "status": "reset",
            "message": "Chatbot conversation state cleared.",
            "timestamp": timezone.now().isoformat(),
        },
        status=200,
    )
