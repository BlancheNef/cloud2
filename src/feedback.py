"""Validate a single device-local forecast and its observable outcome."""

# Must match phone2 action.RetainDuration and the 45-second resource prompt.
RETAIN_WINDOW_MS = 45_000
RESOURCE_ACTIONS = ("none", "retain", "prewarm", "kill")
EXECUTION_STATES = ("not_executed", "pending", "executed", "skipped", "failed")

def split_feedback(value, trajectory, window):
    def exact(obj, keys):
        return isinstance(obj, dict) and set(obj) == set(keys.split())

    if not exact(value, "for_visit_id scene resource"):
        raise ValueError("fields")
    visit, scene, resource = (value[k] for k in ("for_visit_id", "scene", "resource"))
    if type(visit) is not int or not any(v["visit_id"] == visit for v in trajectory):
        raise ValueError("unknown prior visit")
    if not exact(scene, "task alternative check_next") or not all(isinstance(v, str) for v in scene.values()):
        raise ValueError("scene")
    keys = "action considered_target reason window_ms elapsed_since_reply_ms outcome"
    if not isinstance(resource,dict) or not exact(
            {k:v for k,v in resource.items() if k not in ("return_offset_ms","observed_candidate_return","execution_status")}, keys):
        raise ValueError("resource")
    if resource.get("execution_status", "not_executed") not in EXECUTION_STATES:
        raise ValueError("execution status")
    action, target, reason, width, elapsed, state = (resource[k] for k in keys.split())
    if (action not in RESOURCE_ACTIONS or not isinstance(target,str)
            or not isinstance(reason,str) or type(width) is not int or width != window
            or type(elapsed) is not int or elapsed < 0 or (action != "none" and not target)):
        raise ValueError("assessment")
    observed = state in ("before_reply", "returned_in_window")
    if observed != ("return_offset_ms" in resource):
        raise ValueError("return time")
    if observed:
        offset = resource["return_offset_ms"]
        if (type(offset) is not int or offset > min(width,elapsed)
                or (offset <= 0) != (state == "before_reply")):
            raise ValueError("return time")
    if (state not in ("pending","returned_in_window","before_reply","not_observed_in_window","unknown_gap","no_target")
            or (state == "no_target") != (target == "")
            or (state == "pending" and elapsed >= width)
            or (state == "not_observed_in_window" and elapsed < width)):
        raise ValueError("outcome")
    source=next(v["bundle"] for v in trajectory if v["visit_id"]==visit)
    if target==source:
        raise ValueError("prior foreground target")
    if "observed_candidate_return" in resource:
        seen=resource["observed_candidate_return"]
        if (not exact(seen,"bundle after_reply_ms") or not isinstance(seen["bundle"],str)
                or not seen["bundle"] or seen["bundle"]==source or type(seen["after_reply_ms"]) is not int
                or not 0 < seen["after_reply_ms"] <= min(width,elapsed)):
            raise ValueError("observed candidate return")
    return (dict(for_visit_id=visit, foreground_at_prediction=source, **scene),
            dict(for_visit_id=visit, foreground_at_prediction=source, **resource))
