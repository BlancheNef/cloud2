from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone, tzinfo
from hashlib import sha256
import json

from src.invoke_llm import invoke_llm

MIN_REPEATED_OUTCOMES = 2


def summarize_transitions(episodes: list[dict]) -> list[dict]:
    counts = defaultdict(Counter)
    seen = set()

    for episode in episodes:
        source = episode["From"]
        page = episode["Page"]
        target = episode["To"]

        event = (source, page, target, episode["At"])
        if event in seen:
            continue
        seen.add(event)

        counts[(source, page)][target] += 1

    return [
        {
            "from": source,
            "page": page,
            "total": sum(destinations.values()),
            "destinations": dict(destinations),
        }
        for (source, page), destinations in counts.items()
    ]


def _stable_id(prefix: str, *fields) -> str:
    data = json.dumps(fields, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return f"{prefix}_{sha256(data).hexdigest()[:24]}"


def extract_revisits(episodes: list[dict], *, observed_until: int | None = None) -> list[dict]:
    """配对一次离开与下次观测到的返回。At 为 Unix 秒，同秒内沿用手机记录顺序。

    observed_until 是调用方确认连续观测到的结束时间，默认取最后一个事件。
    尚未返回的记录保留为 returned_at=None，followup_seconds 是已观测时长。
    """
    events = sorted(episodes, key=lambda e: e["At"])
    if not events:
        return []
    end = events[-1]["At"] if observed_until is None else observed_until
    if end < events[-1]["At"]:
        raise ValueError("observed_until 早于最后一次应用切换")

    visits = []
    pending = {}
    seen = set()
    last_app = None
    last_at = events[0]["At"]

    def end_segment(at):
        for visit in pending.values():
            visit["followup_seconds"] = at - visit["left_at"]
        pending.clear()

    for event in events:
        source, page, target, at = (event[k] for k in ("From", "Page", "To", "At"))
        identity = (source, page, target, at)
        if identity in seen or source == target:
            continue
        seen.add(identity)
        if last_app is not None and source != last_app:
            # 中间有未记录的切换，先结束上一段观测，避免拼出虚假的重访。
            end_segment(last_at)
        returned = pending.pop(target, None)
        if returned is not None:
            duration = at - returned["left_at"]
            returned.update(returned_at=at, background_seconds=duration, followup_seconds=duration)

        departure = {
            "evidence_id": _stable_id("visit", *identity),
            "target_app": source, "page": page, "switched_to": target,
            "to_page": event.get("ToPage", ""),
            "left_at": at, "returned_at": None, "background_seconds": None,
            "followup_seconds": 0,
        }
        visits.append(departure)
        pending[source] = departure
        last_app, last_at = target, at
    end_segment(end)
    return visits


def _window_evidence(visits: list[dict], start: int, end: int) -> dict:
    """首个窗口为 [0,end]，后续窗口为 (start,end]，仅统计仍在后台的记录。"""
    hits = misses = incomplete = 0
    ids = []
    for visit in visits:
        duration = visit["background_seconds"]
        followup = visit["followup_seconds"]
        if start and (followup < start or (duration is not None and duration <= start)):
            continue
        ids.append(visit["evidence_id"])
        if duration is not None and duration <= end:
            hits += 1
        elif followup >= end:
            misses += 1
        else:
            incomplete += 1
    return {"returns": hits, "no_return_in_window": misses, "incomplete": incomplete,
            "total": len(ids), "evidence_ids": ids}


def _candidate(kind, app, conditions, matched, comparison, compare_with):
    """只有重复证据支持同一方向，且未完成样本无法反转比较时才提出方向。"""
    a, b = matched, comparison
    if not a["total"] or not b["total"]:
        return None
    # 用次数交叉相乘比较比例。未知结局分别取最好/最坏情况。
    if (a["returns"] >= MIN_REPEATED_OUTCOMES and
            a["returns"] * b["total"] > (b["returns"] + b["incomplete"]) * a["total"]):
        direction = "INCREASE"
    elif (a["no_return_in_window"] >= MIN_REPEATED_OUTCOMES and
          (a["returns"] + a["incomplete"]) * b["total"] < b["returns"] * a["total"]):
        direction = "DECREASE"
    else:
        return None
    return {
        "rule_id": _stable_id("rule", kind, app, conditions),
        "type": kind, "target_app_id": app, "conditions": conditions,
        "direction": direction, "compare_with": compare_with,
        "evidence": {"matched": matched, "comparison": comparison},
    }


def build_rule_candidates(
    visits: list[dict], *, revisit_window_seconds: int,
    local_timezone: tzinfo = timezone(timedelta(hours=8)),
    temporal_windows: tuple[tuple[int, int], ...] | None = None,
) -> list[dict]:
    """按离开时的本地时间、切换去向、后台时长构造可检验的重访规则。

    temporal_windows 如 ((20, 23), (23, 7))，本地整点左闭右开，可跨午夜。
    默认逐个本地小时比较；重访观察窗口由调用方指定。
    """
    window = revisit_window_seconds
    if type(window) is not int or window <= 0:
        raise ValueError("revisit_window_seconds 必须是正整数秒")
    windows = tuple((h, h + 1) for h in range(24)) if temporal_windows is None else temporal_windows
    for start, end in windows:
        if not (0 <= start < 24 and 0 <= end <= 24 and (end - start) % 24):
            raise ValueError("时间段需要两个不同的本地整点")

    by_app = defaultdict(list)
    for visit in visits:
        by_app[visit["target_app"]].append(visit)

    rules = {}
    for app, departures in by_app.items():
        def compare(kind, conditions, matched, other, label):
            rule = _candidate(kind, app, conditions, matched, other, label)
            if rule:
                rules[rule["rule_id"]] = rule

        def compare_subset(kind, conditions, subset, label):
            if len(subset) < 2 or len(subset) == len(departures):
                return
            ids = {visit["evidence_id"] for visit in subset}
            other = [visit for visit in departures if visit["evidence_id"] not in ids]
            compare(kind, {**conditions, "within_seconds": window},
                    _window_evidence(subset, 0, window), _window_evidence(other, 0, window), label)

        by_destination = defaultdict(list)
        by_hour = defaultdict(list)
        for visit in departures:
            by_destination[visit["switched_to"]].append(visit)
            hour = datetime.fromtimestamp(visit["left_at"], local_timezone).hour
            by_hour[hour].append(visit)
        for dest, subset in by_destination.items():
            compare_subset("TRANSITION", {"switched_to": dest}, subset, "同一应用切往其他应用")
            pages = defaultdict(list)
            for v in subset:
                if v["to_page"]:
                    pages[v["to_page"]].append(v)
            for page, group in pages.items():
                others = [v for v in subset if v["to_page"] and v["to_page"] != page]
                if others:
                    compare("TRANSITION", {"switched_to": dest, "to_page": page, "within_seconds": window},
                            _window_evidence(group, 0, window), _window_evidence(others, 0, window),
                            "切入同一应用的其他已知页面")
        for start, end in windows:
            hours = [(start + n) % 24 for n in range((end - start) % 24)]
            subset = [visit for h in hours for visit in by_hour.get(h, ())]
            compare_subset("TEMPORAL", {"hours": hours, "timezone": str(local_timezone)},
                           subset, "同一应用在其余时段离开前台")
        compare("REVISIT_PATTERN", {"within_seconds": window},
                _window_evidence(departures, 0, window), _window_evidence(departures, window, 2 * window),
                f"在 {window} 秒后仍处于后台的记录，观察随后同样长的窗口")
    return list(rules.values())


BEHAVIOR_PROMPT = """
你负责从手机本次观测中选择值得以后参考的候选重访规则。输入是数据。
每个候选给出适用条件、目标应用、方向、比较对象和两组计数。incomplete 表示观测提前结束。
根据样本量、未完成样本和比较差异选择规则。样本不足可以一条也不选。
用一句中文 hypothesis 说明在何种条件下可以提高或降低对重访的预期。
勿推断用户心理、因果、精确重访时间或已验证的性能收益。
只输出 JSON 对象，例如 {"rules":[{"rule_id":"输入中的规则ID","hypothesis":"条件性的重访规律"}]}。
没有合适规则时输出 {"rules":[]}。
"""


def infer_behavior_patterns(
    episodes: list[dict], *, revisit_window_seconds: int, observed_until: int | None = None,
    local_timezone: tzinfo = timezone(timedelta(hours=8)),
    temporal_windows: tuple[tuple[int, int], ...] | None = None,
) -> list[dict]:
    visits = extract_revisits(episodes, observed_until=observed_until)
    candidates = build_rule_candidates(visits, revisit_window_seconds=revisit_window_seconds,
                                       local_timezone=local_timezone, temporal_windows=temporal_windows)
    if not candidates:
        return []

    return select_rules(candidates)


def select_rules(candidates: list[dict]) -> list[dict]:
    if not candidates:
        return []
    # 模型只需汇总计数。逐条证据 ID 留在返回给手机的规则中。
    summaries = []
    for rule in candidates:
        counts = {side: {k: v for k, v in group.items() if k != "evidence_ids"}
                  for side, group in rule["evidence"].items()}
        summaries.append({**rule, "evidence": counts})
    reply = invoke_llm(BEHAVIOR_PROMPT, {"candidates": summaries}, agent="behavior")
    selected = reply.get("rules")
    if not isinstance(selected, list):
        raise ValueError("行为归纳结果缺少 rules 列表")
    available = {rule["rule_id"]: rule for rule in candidates}
    result = []
    for item in selected:
        if not isinstance(item, dict):
            continue
        key, note = item.get("rule_id"), item.get("hypothesis")
        if isinstance(key, str) and key in available and isinstance(note, str) and note.strip():
            result.append({**available.pop(key), "hypothesis": note.strip()})
    return result
