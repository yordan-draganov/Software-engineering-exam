import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Union

import requests
from flask import Flask, Response, jsonify, request
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest


PRIMARY_BACKEND = os.getenv(
    "PRIMARY_BACKEND", "https://jsonplaceholder.typicode.com/todos"
)
SECONDARY_BACKEND = os.getenv("SECONDARY_BACKEND", "https://dummyjson.com/todos")
REQUEST_TIMEOUT_SECONDS = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "3"))

app = Flask(__name__)

fallback_counter = Counter(
    "todo_fallback_total",
    "Total number of times the secondary backend was used as fallback.",
)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "message": record.getMessage(),
            "logger": record.name,
        }

        for key, value in getattr(record, "extra_fields", {}).items():
            payload[key] = value

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, ensure_ascii=False)


logger = logging.getLogger("todo-fallback")
logger.setLevel(logging.INFO)
handler = logging.StreamHandler()
handler.setFormatter(JsonFormatter())
logger.handlers.clear()
logger.addHandler(handler)
logger.propagate = False


JsonPayload = Union[dict, list]


def fetch_json(url: str) -> JsonPayload:
    response = requests.get(url, timeout=REQUEST_TIMEOUT_SECONDS)
    response.raise_for_status()
    return response.json()


def normalize_todos(raw_data: JsonPayload) -> list:
    if isinstance(raw_data, dict) and "todos" in raw_data:
        return raw_data["todos"]

    if isinstance(raw_data, list):
        return raw_data

    return []


@app.get("/todos")
def get_todos():
    started_at = time.perf_counter()
    force_fallback = request.args.get("force_fallback") in {"1", "true", "yes"}

    try:
        if force_fallback:
            raise requests.RequestException("Forced primary failure for fallback demo")

        raw_data = fetch_json(PRIMARY_BACKEND)
        source = "primary"
    except requests.RequestException as exc:
        fallback_counter.inc()
        logger.warning(
            "Primary backend failed. Fallback backend will be used.",
            extra={
                "extra_fields": {
                    "primary_backend": PRIMARY_BACKEND,
                    "fallback_backend": SECONDARY_BACKEND,
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                }
            },
        )
        raw_data = fetch_json(SECONDARY_BACKEND)
        source = "fallback"

    duration_ms = round((time.perf_counter() - started_at) * 1000, 2)
    todos = normalize_todos(raw_data)

    return jsonify(
        {
            "source": source,
            "count": len(todos),
            "duration_ms": duration_ms,
            "todos": todos,
        }
    )


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)


@app.get("/health")
def health():
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
