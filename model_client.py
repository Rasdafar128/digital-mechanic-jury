"""Request one model completion and record provider-reported tokens for this turn."""
from http.client import HTTPException
import json
import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def complete(base, payload, *, stage, timeout, calls=None):
    headers = {"Content-Type": "application/json"}
    key = os.getenv("MODEL_API_KEY")
    if key:
        headers["Authorization"] = "Bearer " + key
    req = Request(base.rstrip("/") + "/chat/completions", json.dumps(payload).encode(), headers)
    entry = {"stage": stage, "prompt_tokens": None, "completion_tokens": None}
    if calls is not None:
        calls.append(entry)
    try:
        with urlopen(req, timeout=timeout) as response:
            data = json.loads(response.read(100000))
    except HTTPError as exc:
        if exc.code in (401, 403, 404, 408, 429) or 500 <= exc.code < 600:
            entry["endpoint_unavailable"] = True
        exc.close()
        raise
    except (OSError, HTTPException) as exc:
        entry["endpoint_unavailable"] = True
        raise OSError("Нет ответа от сервиса модели.") from exc
    if not isinstance(data, dict):
        raise ValueError("Ответ модели должен быть объектом.")
    usage = data.get("usage")
    if isinstance(usage, dict):
        for name in ("prompt_tokens", "completion_tokens"):
            value = usage.get(name)
            if type(value) is int and value >= 0:
                entry[name] = value
    return data
