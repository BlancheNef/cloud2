"""Stateless offline rule selection and online retrieval of matching count evidence."""
from src.agents.behavior import build_rule_candidates, extract_revisits, select_rules


class InvalidHistory(ValueError):
    """The client supplied a malformed or nonchronological session."""


def learn(sessions, window):
    if type(window) is not int or not 1 <= window <= 3600 or not isinstance(sessions, list):
        raise InvalidHistory("invalid training input")
    visits = []
    last = -1
    for session in sessions:
        if not isinstance(session, list):
            raise InvalidHistory("invalid session")
        for e in session:
            if (not isinstance(e, dict) or type(e.get("At")) is not int or not last <= e["At"] <= 4102444800
                    or not all(isinstance(e.get(k), str) and e[k] for k in ("From", "To"))
                    or not all(isinstance(e.get(k), str) for k in ("Page", "ToPage"))):
                raise InvalidHistory("invalid transition")
            last = e["At"]
        visits.extend(extract_revisits(session))
    candidates = build_rule_candidates(visits, revisit_window_seconds=window, temporal_windows=())
    chosen = select_rules([c for c in candidates if c["type"] == "TRANSITION"])
    def counts(group):
        return {k: group[k] for k in ("returns", "no_return_in_window", "incomplete")}
    return [dict(target=r["target_app_id"], **r["conditions"], direction=r["direction"],
                 matched=counts(r["evidence"]["matched"]), comparison=counts(r["evidence"]["comparison"]))
            for r in chosen]


def matching(rules, observation):
    if not isinstance(rules, list):
        raise ValueError("invalid rules")
    if observation["event"]["type"] != "app_changed":
        return []
    prev, curr = observation["trajectory"][-1], observation["current"]
    matches = []
    for rule in rules:
        if not isinstance(rule, dict):
            raise ValueError("invalid rule")
        if (rule.get("target") != prev["bundle"] or rule.get("switched_to") != curr["bundle"]
                or ("to_page" in rule and rule["to_page"] != curr.get("page", {}).get("path"))):
            continue
        if (rule.get("direction") not in ("INCREASE", "DECREASE")
                or type(rule.get("within_seconds")) is not int or not 1 <= rule["within_seconds"] <= 3600):
            raise ValueError("invalid rule conditions")
        entry = {k: rule[k] for k in ("target", "switched_to", "direction", "within_seconds")}
        if "to_page" in rule:
            entry["to_page"] = rule["to_page"]
        for side in ("matched", "comparison"):
            group = rule.get(side)
            keys = ("returns", "no_return_in_window", "incomplete")
            if not isinstance(group, dict) or not all(type(group.get(k)) is int and group[k] >= 0 for k in keys):
                raise ValueError("invalid counts")
            entry[side] = {k: group[k] for k in keys}
        matches.append(entry)
    return [e for e in matches if "to_page" in e] or matches
