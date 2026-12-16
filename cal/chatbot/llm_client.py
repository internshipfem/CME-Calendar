import json
import os
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from .schema import ACTION_SCHEMA, HYBRID_SYSTEM_PROMPT

DEFAULT_OLLAMA_BASE = os.environ.get("CME_OLLAMA_BASE_URL", "http://127.0.0.1:11434")
DEFAULT_OLLAMA_CHAT = os.environ.get("CME_OLLAMA_URL", f"{DEFAULT_OLLAMA_BASE}/api/chat")
DEFAULT_MODEL = os.environ.get("CME_OLLAMA_MODEL", "gemma2:2b")


def get_ollama_config() -> Tuple[str, str, str]:
    try:
        from django.conf import settings
        if settings.configured:
            base = getattr(settings, "CME_OLLAMA_BASE_URL", DEFAULT_OLLAMA_BASE)
            chat = getattr(settings, "CME_OLLAMA_URL", f"{base}/api/chat")
            model = getattr(settings, "CME_OLLAMA_MODEL", DEFAULT_MODEL)
            return base, chat, model
    except Exception:
        pass
    return DEFAULT_OLLAMA_BASE, DEFAULT_OLLAMA_CHAT, DEFAULT_MODEL


def check_ollama_health(timeout_s: float = 3.0) -> Dict[str, Any]:
    """Check whether local Ollama is reachable and gemma2:2b is available."""
    base_url, _, model_name = get_ollama_config()
    result: Dict[str, Any] = {
        "available": False,
        "base_url": base_url,
        "model": model_name,
        "model_installed": False,
        "running_models": [],
        "error": None,
    }
    try:
        with urllib.request.urlopen(f"{base_url}/api/tags", timeout=timeout_s) as resp:
            tags_data = json.loads(resp.read().decode("utf-8"))
        models = [m.get("name", "") for m in tags_data.get("models", [])]
        result["available"] = True
        result["model_installed"] = any(
            m == model_name or m.startswith(f"{model_name}:") for m in models
        )
        try:
            with urllib.request.urlopen(f"{base_url}/api/ps", timeout=timeout_s) as ps_resp:
                ps_data = json.loads(ps_resp.read().decode("utf-8"))
            result["running_models"] = [
                {
                    "name": m.get("name"),
                    "size_vram": m.get("size_vram", 0),
                    "size": m.get("size", 0),
                }
                for m in ps_data.get("models", [])
            ]
        except Exception:
            pass
    except urllib.error.URLError as exc:
        result["error"] = f"Ollama unavailable: {exc.reason}"
    except TimeoutError:
        result["error"] = "Ollama health check timed out."
    except Exception as exc:
        result["error"] = f"Ollama health check error: {exc}"
    return result


def call_gemma_intent(
    user_text: str,
    context_summary: Optional[str] = None,
    timeout_s: float = 45.0,
    options_override: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str], float, Optional[str], Dict[str, Any]]:
    """Call local Gemma 2 2B via Ollama /api/chat with strict JSON Schema format."""
    _, chat_url, model_name = get_ollama_config()
    options: Dict[str, Any] = {
        "temperature": 0,
        "num_ctx": 2048,
        "num_predict": 384,
    }
    if options_override:
        options.update(options_override)

    messages: List[Dict[str, str]] = [{"role": "system", "content": HYBRID_SYSTEM_PROMPT}]
    if context_summary:
        # Only pass sanitized non-secret conversational state (e.g., last event title/date)
        messages.append({"role": "system", "content": f"Recent context: {context_summary}"})
    messages.append({"role": "user", "content": user_text})

    payload = {
        "model": model_name,
        "stream": False,
        "format": ACTION_SCHEMA,
        "options": options,
        "messages": messages,
    }
    req = urllib.request.Request(
        chat_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            meta = json.loads(resp.read().decode("utf-8"))
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        raw_content = meta.get("message", {}).get("content", "")
        parsed = json.loads(raw_content)
        if not isinstance(parsed, dict):
            return None, raw_content, elapsed_ms, "Gemma output JSON was not an object.", meta
        return parsed, raw_content, elapsed_ms, None, meta
    except urllib.error.URLError as exc:
        return None, None, (time.perf_counter() - t0) * 1000.0, f"Ollama unavailable: {exc.reason}", {}
    except TimeoutError:
        return None, None, (time.perf_counter() - t0) * 1000.0, "Ollama request timed out.", {}
    except (json.JSONDecodeError, ValueError, KeyError) as exc:
        return None, None, (time.perf_counter() - t0) * 1000.0, f"Malformed Gemma response: {exc}", {}
    except Exception as exc:
        return None, None, (time.perf_counter() - t0) * 1000.0, f"Unexpected Ollama error: {exc}", {}
