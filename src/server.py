import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import URLError
from src.orchestrator import run_online


def handle_predict(payload: dict) -> dict:
    """处理手机已过滤的在线观测，返回候选资源动作。"""
    scene_context = {
        "foreground": payload["foreground"],
        "recently_visible": payload["recently_visible"],
    }

    for field in (
        "page",
        "database_page",
        "touches_since_last_context",
        "local_hour",
        "personal_episodes",
        "repeated_transitions",
    ):
        if field in payload:
            scene_context[field] = payload[field]

    resource_state = {
        "available_memory_mib": payload["available_memory_mib"],
        "installed": payload["installed"],
    }

    return run_online(scene_context, resource_state)


MAX_BODY_BYTES = 128 * 1024
REQUIRED_FIELDS = ("foreground", "recently_visible", "available_memory_mib", "installed")


class PredictHandler(BaseHTTPRequestHandler):
    def send_json(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path != "/predict":
            return self.send_json(404, {"error": "unknown_path"})

        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size <= 0:
                raise ValueError()
            if size > MAX_BODY_BYTES:
                return self.send_json(413, {"error": "body_too_large"})
            payload = json.loads(self.rfile.read(size))
        except ValueError:
            return self.send_json(400, {"error": "invalid_json_body"})

        if not isinstance(payload, dict):
            return self.send_json(400, {"error": "expected_json_object"})

        missing = [key for key in REQUIRED_FIELDS if key not in payload]
        if missing:
            return self.send_json(400, {"error": "missing_fields", "fields": missing})

        try:
            result = handle_predict(payload)
        except (URLError, TimeoutError, ValueError, KeyError, IndexError, TypeError):
            return self.send_json(502, {"error": "prediction_failed"})

        self.send_json(200, result)


if __name__ == "__main__":
    address = (os.environ.get("CLOUD2_HOST", "127.0.0.1"), 4056)
    with ThreadingHTTPServer(address, PredictHandler) as server:
        print(f"Listening on http://{address[0]}:{address[1]}", flush=True)
        server.serve_forever()
