import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import URLError
from src.orchestrator import run_online
from src.feedback import RETAIN_WINDOW_MS, split_feedback
from src.revisits import InvalidHistory, learn, matching


class InvalidRequest(ValueError):
    def __init__(self, error, **details):
        self.body = {"error": error, **details}
        super().__init__(error)


def handle_predict(payload: dict) -> dict:
    """在调用模型前按请求版本校验并拆分上下文。"""
    version = payload.get("schema_version", 1)
    if type(version) is not int or version not in (1, 2):
        raise InvalidRequest("unsupported_schema_version")
    required = REQUIRED_FIELDS if version == 1 else (
        "event", "trajectory", "current", "recently_visible", "installed", "memory"
    )
    missing = [key for key in required if key not in payload]
    if missing:
        raise InvalidRequest("missing_fields", fields=missing)
    if version == 2:
        observation = {key: payload[key] for key in ("event", "trajectory", "current")}
        validate_observation(observation)
        if "earlier_visits" in payload:
            observation["earlier_visits"] = validate_earlier_visits(payload["earlier_visits"], observation)
        if "behavior_rules" in payload:
            try:
                matches = matching(payload["behavior_rules"], observation)
            except ValueError:
                raise InvalidRequest("invalid_behavior_rules")
            if matches:
                observation["revisit_evidence"] = matches
        memory = payload["memory"]
        if not (isinstance(memory, dict)
                and type(memory.get("total_mib")) is int and memory["total_mib"] > 0
                and type(memory.get("available_mib")) is int and 0 <= memory["available_mib"] <= memory["total_mib"]
                and type(memory.get("available_pct")) in (float, int) and 0 <= memory["available_pct"] <= 100):
            raise InvalidRequest("invalid_memory")
        if "reclaim" in memory:
            w = memory["reclaim"]
            fields = {"window_ms", "direct_scan_pages", "file_refault_pages"}
            if not (isinstance(w, dict) and set(w) == fields and
                    all(type(w[k]) is int and w[k] >= 0 for k in fields) and w["window_ms"] > 0):
                raise InvalidRequest("invalid_memory")
        for key in ("recently_visible", "installed"):
            if not isinstance(payload[key], list) or not all(isinstance(a, str) and a for a in payload[key]):
                raise InvalidRequest("invalid_app_list", field=key)
        resources = {key: payload[key] for key in ("installed", "recently_visible", "memory")}
        if "last_decision" in payload:
            last = payload["last_decision"]
            if not (isinstance(last, dict) and type(last.get("for_visit_id")) is int
                    and 0 < last["for_visit_id"] < observation["current"]["visit_id"]
                    and last.get("action") in ("none", "retain", "prewarm")
                    and isinstance(last.get("target"), str)
                    and bool(last["target"]) == (last["action"] != "none")
                    and last.get("execution_status") == "not_executed"):
                raise InvalidRequest("invalid_last_decision")
            resources["last_decision"] = last
        scene_context = {"observation": observation}
        if "feedback_window_ms" in payload:
            window = payload["feedback_window_ms"]
            if type(window) is not int or window != RETAIN_WINDOW_MS:
                raise InvalidRequest("unsupported_feedback_window")
            scene_context["request_forecast"] = True
            resources["feedback_window_ms"] = window
        if "prediction_feedback" in payload:
            try:
                scene_prior, resource_prior = split_feedback(payload["prediction_feedback"],
                        observation["trajectory"], resources["feedback_window_ms"])
            except (ValueError, KeyError):
                raise InvalidRequest("invalid_prediction_feedback")
            observation["prior_scene"] = scene_prior
            resources["prior_resource"] = resource_prior
        return run_online(scene_context, resources)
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


def validate_earlier_visits(visits, observation):
    # These are selected older observations, never a continuous transition chain.
    minimum_recent_id = observation["trajectory"][0]["visit_id"]
    apps = {observation["current"]["bundle"], observation["trajectory"][-1]["bundle"]}
    prev = 0
    if not isinstance(visits, list) or len(visits) > 6:
        raise InvalidRequest("invalid_earlier_visits")
    for v in visits:
        if not (isinstance(v, dict) and type(v.get("visit_id")) is int
                and prev < v["visit_id"] < minimum_recent_id
                and isinstance(v.get("bundle"), str) and v["bundle"] in apps
                and isinstance(v.get("previous_observed_bundle", ""), str)
                and type(v.get("ended_ago_ms")) is int and v["ended_ago_ms"] >= 0):
            raise InvalidRequest("invalid_earlier_visits")
        prev = v["visit_id"]
        allowed = {"visit_id", "bundle", "page", "previous_observed_bundle", "ended_ago_ms",
                   "entered_by", "left_by", "observed_duration_ms", "activity"}
        if (not valid_summary(v) or v.keys() - allowed
                or v["activity"].keys() - {"list_moved_frames", "items_changed_frames", "sample_errors"}
                or not valid_earlier_page(v.get("page", {}))):
            raise InvalidRequest("invalid_earlier_visits")
    return visits


def valid_earlier_page(page):
    if not isinstance(page, dict) or page.keys() - {"path", "containers", "visible_control_ids", "structure"}:
        return False
    if not isinstance(page.get("path", ""), str):
        return False
    for key in ("containers", "visible_control_ids"):
        values = page.get(key, [])
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            return False
    if "structure" not in page:
        return True
    s = page["structure"]
    if not isinstance(s, dict) or s.keys() != {"nodes", "clickable_nodes", "scrollable_nodes", "type_counts"}:
        return False
    if any(type(s[k]) is not int or not 0 <= s[k] <= s["nodes"]
           for k in ("nodes", "clickable_nodes", "scrollable_nodes")):
        return False
    counts = s["type_counts"]
    return (isinstance(counts, dict) and all(type(n) is int and n >= 0 for n in counts.values())
            and sum(counts.values()) == s["nodes"])


def valid_summary(visit):
    activity = visit.get("activity")
    return (visit.get("entered_by") in ("observation_started", "app_changed", "page_changed")
            and visit.get("left_by") in ("app_changed", "page_changed")
            and type(visit.get("observed_duration_ms")) is int and visit["observed_duration_ms"] >= 0
            and isinstance(activity, dict)
            and ("sample_errors" not in activity or
                 type(activity["sample_errors"]) is int and activity["sample_errors"] >= 0)
            and all(type(activity.get(k)) is int and activity[k] >= 0
                    for k in ("list_moved_frames", "items_changed_frames")))


def validate_observation(observation):
    event, visits, current = (observation[k] for k in ("event", "trajectory", "current"))
    if not isinstance(visits, list) or not visits or not isinstance(event, dict):
        raise InvalidRequest("invalid_observation")
    previous_id = 0
    for visit in [*visits, current]:
        if not (isinstance(visit, dict) and type(visit.get("visit_id")) is int
                and visit["visit_id"] > previous_id and isinstance(visit.get("bundle"), str)
                and visit["bundle"] and isinstance(visit.get("page", {}), dict)):
            raise InvalidRequest("invalid_visit")
        previous_id = visit["visit_id"]
    for visit in visits:
        if not valid_summary(visit):
            raise InvalidRequest("invalid_visit_summary")
    last = visits[-1]
    if (type(event.get("from_visit_id")) is not int or event["from_visit_id"] != last["visit_id"]
            or type(event.get("to_visit_id")) is not int or event["to_visit_id"] != current["visit_id"]
            or event.get("type") != last["left_by"]
            or (event["type"] == "app_changed") != (last["bundle"] != current["bundle"])):
        raise InvalidRequest("invalid_transition")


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
        if self.path not in ("/predict", "/behavior"):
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

        try:
            if self.path == "/behavior":
                try:
                    rules = learn(payload.get("sessions"), payload.get("revisit_window_seconds"))
                except InvalidHistory as error:
                    raise InvalidRequest("invalid_behavior_input") from error
                result = {"rules": rules}
            else:
                result = handle_predict(payload)
        except InvalidRequest as error:
            return self.send_json(400, error.body)
        except (URLError, TimeoutError, ValueError, KeyError, IndexError, TypeError):
            return self.send_json(502, {"error": "prediction_failed"})

        self.send_json(200, result)


if __name__ == "__main__":
    address = (os.environ.get("CLOUD2_HOST", "127.0.0.1"), int(os.environ.get("CLOUD2_PORT", "4056")))
    with ThreadingHTTPServer(address, PredictHandler) as server:
        print(f"Listening on http://{address[0]}:{address[1]}", flush=True)
        server.serve_forever()
