"""Decode phone2's v2 wire format before anything reaches a model or its archive."""
import re

from src.feedback import EXECUTION_STATES, RESOURCE_ACTIONS, RETAIN_WINDOW_MS, split_feedback
from src.revisits import matching


class InvalidRequest(ValueError):
    def __init__(self, error, **details):
        self.body = {"error": error, **details}
        super().__init__(error)


# phone2/src/trajectory/{summary,sequence,history}.go
RECENT_LIMIT = 12
SEQUENCE_LIMIT = 24
EARLIER_LIMIT = 6
LOCATION = {"visit_id", "bundle", "page"}
VISIT = LOCATION | {"entered_by", "left_by", "observed_duration_ms", "activity"}
COUNTERS = {"list_moved_frames", "items_changed_frames", "sample_errors"}
BOUNDARIES = ("app_changed", "page_changed")
URL_ID = re.compile(r"^(?:[a-z][a-z0-9+.-]*://|//|data:|blob:|mailto:|tel:)", re.I)
NODE_TYPES = {
    "Text", "Image", "TextInput", "TextArea", "RichEditor", "Button", "Search", "SearchField",
    "List", "ListItem", "Grid", "GridItem", "Web", "NavBar", "NavDestination", "Tabs", "Scroll",
    "Swiper", "Video", "Toggle", "Checkbox", "other",
}

# phone2/src/observe/gesture.go. A target names a role, never a key code or raw ID.
GESTURES = {"tap", "long_press", "swipe_up", "swipe_down", "swipe_left", "swipe_right"}
EDGES = {"side_swipe", "bottom_swipe_up"}
TARGETS = {
    "history_entry", "back", "delete_history", "digit", "operator", "equals", "auxiliary_key",
    "list", "grid", "scroll", "swiper", "listitem", "griditem", "button", "tabbar", "image",
    "text", "textinput", "textarea", "richeditor", "search", "searchfield", "toggle",
    "checkbox", "video", "web", "scroll_container", "control", "unknown",
}


def _uint(n):
    return type(n) is int and n >= 0


def _strings(items):
    return isinstance(items, list) and all(isinstance(s, str) and s.strip() for s in items)


def _valid_interaction(item):
    if not isinstance(item, dict) or item.keys() != {"action", "target", "count"}:
        return False
    action, target, count = item["action"], item["target"], item["count"]
    if not (isinstance(action, str) and isinstance(target, str) and _uint(count) and count > 0):
        return False
    if action in EDGES:
        return target == "system_edge"
    if action == "unknown":
        return target == "unknown"
    return action in GESTURES and target in TARGETS


def _valid_page(page):
    if not isinstance(page, dict) or page.keys() - {"path", "containers", "visible_control_ids", "structure"}:
        return False
    ids = page.get("visible_control_ids", [])
    if (not isinstance(page.get("path", ""), str) or not _strings(page.get("containers", []))
            or not _strings(ids) or any(URL_ID.match(v.strip()) for v in ids)):
        return False
    if "structure" not in page:
        return True
    s = page["structure"]
    if not isinstance(s, dict) or s.keys() != {"nodes", "clickable_nodes", "scrollable_nodes", "type_counts"}:
        return False
    if not _uint(s["nodes"]) or any(not _uint(s[k]) or s[k] > s["nodes"]
                                   for k in ("clickable_nodes", "scrollable_nodes")):
        return False
    counts = s["type_counts"]
    return (isinstance(counts, dict) and counts.keys() <= NODE_TYPES and all(_uint(n) for n in counts.values())
            and sum(counts.values()) == s["nodes"])


def _valid_location(v, after):
    return (isinstance(v, dict) and _uint(v.get("visit_id")) and v["visit_id"] > after
            and isinstance(v.get("bundle"), str) and v["bundle"].strip()
            and _valid_page(v.get("page", {})))


def _valid_summary(v):
    a = v.get("activity")
    return (v.get("entered_by") in ("observation_started", *BOUNDARIES)
            and v.get("left_by") in BOUNDARIES and _uint(v.get("observed_duration_ms"))
            and isinstance(a, dict) and _uint(a.get("sample_errors", 0))
            and _uint(a.get("list_moved_frames")) and _uint(a.get("items_changed_frames")))


def validate_observation(observation):
    event, visits, current = (observation[k] for k in ("event", "trajectory", "current"))
    if not isinstance(visits, list) or not 1 <= len(visits) <= RECENT_LIMIT or not isinstance(event, dict):
        raise InvalidRequest("invalid_observation")
    previous = 0
    for v in visits:
        if not _valid_location(v, previous) or v.keys() - VISIT:
            raise InvalidRequest("invalid_visit")
        previous = v["visit_id"]
        if not _valid_summary(v) or v["activity"].keys() - COUNTERS - {"interaction_sequence"}:
            raise InvalidRequest("invalid_visit_summary")
        if "interaction_sequence" in v["activity"]:
            seq = v["activity"]["interaction_sequence"]
            if (not isinstance(seq, list) or not 1 <= len(seq) <= SEQUENCE_LIMIT
                    or not all(_valid_interaction(x) for x in seq)):
                raise InvalidRequest("invalid_interaction_sequence")
    if not _valid_location(current, previous) or current.keys() - LOCATION:
        raise InvalidRequest("invalid_visit")
    for before, after in zip(visits, visits[1:]):
        if after["visit_id"] == before["visit_id"] + 1 and (
                after["entered_by"] != before["left_by"]
                or (before["left_by"] == "app_changed") != (before["bundle"] != after["bundle"])):
            raise InvalidRequest("invalid_transition")
    last = visits[-1]
    if (event.keys() != {"type", "from_visit_id", "to_visit_id"}
            or not _uint(event["from_visit_id"]) or event["from_visit_id"] != previous
            or not _uint(event["to_visit_id"]) or event["to_visit_id"] != current["visit_id"]
            or event["type"] != last["left_by"]
            or (event["type"] == "app_changed") != (last["bundle"] != current["bundle"])):
        raise InvalidRequest("invalid_transition")


def _earlier(visits, observation):
    # EarlierVisit intentionally omits interactions and can skip arbitrary visits.
    first = observation["trajectory"][0]["visit_id"]
    apps = {observation["current"]["bundle"], observation["trajectory"][-1]["bundle"]}
    previous = 0
    if not isinstance(visits, list) or len(visits) > EARLIER_LIMIT:
        raise InvalidRequest("invalid_earlier_visits")
    for v in visits:
        if (not _valid_location(v, previous) or v["visit_id"] >= first or v["bundle"] not in apps
                or v.keys() - VISIT - {"previous_observed_bundle", "ended_ago_ms"}
                or not isinstance(v.get("previous_observed_bundle", ""), str)
                or not _uint(v.get("ended_ago_ms")) or not _valid_summary(v)
                or v["activity"].keys() - COUNTERS):
            raise InvalidRequest("invalid_earlier_visits")
        previous = v["visit_id"]
    return visits


def _resource_state(payload, visit_id):
    memory = payload["memory"]
    if not (isinstance(memory, dict) and _uint(memory.get("total_mib")) and memory["total_mib"] > 0
            and _uint(memory.get("available_mib")) and memory["available_mib"] <= memory["total_mib"]
            and type(memory.get("available_pct")) in (float, int) and 0 <= memory["available_pct"] <= 100):
        raise InvalidRequest("invalid_memory")
    if "reclaim" in memory:
        w = memory["reclaim"]
        if not (isinstance(w, dict) and w.keys() == {"window_ms", "direct_scan_pages", "file_refault_pages"}
                and all(_uint(n) for n in w.values()) and w["window_ms"] > 0):
            raise InvalidRequest("invalid_memory")
    resources = {"memory": memory}
    for key in ("recently_visible", "installed"):
        if not _strings(payload[key]):
            raise InvalidRequest("invalid_app_list", field=key)
        resources[key] = payload[key]
    if "kill_candidates" in payload:
        targets = payload["kill_candidates"]
        if not _strings(targets) or len(targets) > RECENT_LIMIT:
            raise InvalidRequest("invalid_kill_candidates")
        resources["kill_candidates"] = targets
    if "last_decision" in payload:
        last = payload["last_decision"]
        if not (isinstance(last, dict) and last.keys() == {"for_visit_id", "action", "target", "execution_status"}
                and _uint(last["for_visit_id"]) and 0 < last["for_visit_id"] < visit_id
                and last["action"] in RESOURCE_ACTIONS
                and isinstance(last["target"], str) and bool(last["target"]) == (last["action"] != "none")
                and last["execution_status"] in EXECUTION_STATES):
            raise InvalidRequest("invalid_last_decision")
        resources["last_decision"] = last
    return resources


def split_request(payload):
    """Keep device resource state and prior scheduling decisions out of Agent 1."""
    required = ("event", "trajectory", "current", "recently_visible", "installed", "memory")
    missing = [key for key in required if key not in payload]
    if missing:
        raise InvalidRequest("missing_fields", fields=missing)
    observation = {key: payload[key] for key in ("event", "trajectory", "current")}
    validate_observation(observation)
    if "earlier_visits" in payload:
        observation["earlier_visits"] = _earlier(payload["earlier_visits"], observation)
    if "behavior_rules" in payload:
        try:
            evidence = matching(payload["behavior_rules"], observation)
        except ValueError as error:
            raise InvalidRequest("invalid_behavior_rules") from error
        if evidence:
            observation["revisit_evidence"] = evidence

    scene = {"observation": observation}
    resources = _resource_state(payload, observation["current"]["visit_id"])
    if "feedback_window_ms" in payload:
        window = payload["feedback_window_ms"]
        if type(window) is not int or window != RETAIN_WINDOW_MS:
            raise InvalidRequest("unsupported_feedback_window")
        scene["request_forecast"] = True
        resources["feedback_window_ms"] = window
    if "prediction_feedback" in payload:
        try:
            scene_prior, resource_prior = split_feedback(
                payload["prediction_feedback"], observation["trajectory"], resources["feedback_window_ms"]
            )
        except (ValueError, KeyError) as error:
            raise InvalidRequest("invalid_prediction_feedback") from error
        observation["prior_scene"] = scene_prior
        resources["prior_resource"] = resource_prior
    return scene, resources
