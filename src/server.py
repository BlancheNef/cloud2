"""HTTP transport for online prediction and offline behavior learning."""
import json
import os
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from src.orchestrator import run_online
from src.phone2 import InvalidRequest, split_request, validate_observation
from src.revisits import InvalidHistory, learn

MAX_BODY_BYTES = 128 * 1024  # phone2 bounds both requests and replies.


def _legacy(payload):
    """Keep unversioned clients and archived v1 experiments independent of phone2."""
    required = ("foreground", "recently_visible", "available_memory_mib", "installed")
    missing = [k for k in required if k not in payload]
    if missing:
        raise InvalidRequest("missing_fields", fields=missing)
    # Legacy pages can contain nested node lists instead of the v2 page summary.
    pending = [payload]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            if value.keys() & {"text", "hint", "originalText"}:
                raise InvalidRequest("private_control_fields")
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    keys = ("foreground", "recently_visible", "page", "database_page", "touches_since_last_context",
            "local_hour", "personal_episodes", "repeated_transitions")
    return ({k: payload[k] for k in keys if k in payload},
            {"installed": payload["installed"], "available_memory_mib": payload["available_memory_mib"]})


def handle_predict(payload: dict) -> dict:
    version = payload.get("schema_version", 1)
    if type(version) is not int or version not in (1, 2):
        raise InvalidRequest("unsupported_schema_version")
    scene, resources = split_request(payload) if version == 2 else _legacy(payload)
    return run_online(scene, resources)


def handle_behavior(payload):
    try:
        return {"rules": learn(payload.get("sessions"), payload.get("revisit_window_seconds"))}
    except InvalidHistory as error:
        raise InvalidRequest("invalid_behavior_input") from error


class PredictHandler(BaseHTTPRequestHandler):
    def send_json(self, status, data):
        body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(body) > MAX_BODY_BYTES:
            return self.send_json(502, {"error": "reply_too_large"})
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        handler = {"/predict": handle_predict, "/behavior": handle_behavior}.get(self.path)
        if handler is None:
            return self.send_json(404, {"error": "unknown_path"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size <= 0:
                raise ValueError()
            if size > MAX_BODY_BYTES:
                return self.send_json(413, {"error": "body_too_large"})
            payload = json.loads(self.rfile.read(size))
        except (ValueError, RecursionError):
            return self.send_json(400, {"error": "invalid_json_body"})
        if not isinstance(payload, dict):
            return self.send_json(400, {"error": "expected_json_object"})

        try:
            result = handler(payload)
        except InvalidRequest as error:
            return self.send_json(400, error.body)
        except (OSError, HTTPException, ValueError, KeyError, IndexError, TypeError):
            return self.send_json(502, {"error": "prediction_failed"})
        self.send_json(200, result)


if __name__ == "__main__":
    address = (os.environ.get("CLOUD2_HOST", "127.0.0.1"), int(os.environ.get("CLOUD2_PORT", "4056")))
    with ThreadingHTTPServer(address, PredictHandler) as server:
        print(f"Listening on http://{address[0]}:{address[1]}", flush=True)
        server.serve_forever()
