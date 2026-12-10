"""Check actual model archives against the phone inputs, replies and replay clock."""
from collections import Counter, defaultdict
import json

from src.action_sequence import action_sequence
from src.invoke_llm import parse_reply
from .full_replay import lines


def audit(out, rows):
    records = [r for path in sorted((out/"calls").glob("*.jsonl")) for r in lines(path)]
    responses = {r["call_id"]:r for r in records if r["event"]=="result"}
    by_visit = defaultdict(list)
    for rec in records:
        if rec["event"]!="request" or rec["agent"] not in ("scene","resources"):
            continue
        payload=json.loads(rec["payload"]["messages"][1]["content"])
        by_visit[payload["observation"]["current"]["visit_id"],rec["agent"]].append((rec,payload))
    counts=Counter()
    focus={}
    seen=[]
    for r,new,earlier in zip(rows,lines(out/"results.jsonl"),lines(out/"earlier.jsonl"),strict=True):
        pairs=[by_visit[r["visit"],agent][-1] for agent in ("scene","resources")]
        (srec,scene_in),(arec,resource_in)=pairs
        obs=scene_in["observation"]
        assert obs==resource_in["observation"]
        assert all(obs[k]==r["payload"][k] for k in ("event","trajectory","current"))
        assert (obs.get("earlier_visits") or [])==(earlier or [])
        assert obs["observed_action_sequence"]==action_sequence(r["payload"])
        scene=parse_reply(json.loads(responses[srec["call_id"]]["raw_response"]))
        assert scene==resource_in["scene"]==new["reply"]["scene"]
        arrived=max((v for v in seen if v["ready"]<=r["at"]),key=lambda v:v["visit"],default=None)
        expected=(dict(for_visit_id=arrived["visit"],action=arrived["reply"]["action"],
                       target=arrived["reply"]["target"],execution_status="not_executed") if arrived else None)
        assert expected==resource_in.get("last_decision")==new["last_decision"]
        assert abs(new["ready"]-(r["at"]+new["elapsed"]))<1e-6
        seen.append(new)
        raw=parse_reply(json.loads(responses[arec["call_id"]]["raw_response"]))
        fallback=new["reply"]["action"]=="none" and raw.get("action")!="none"
        counts["pairs"]+=1
        counts["new_previous_decision"]+=expected is not None
        counts["different_from_recorded_previous"]+=expected!=r["payload"].get("last_decision")
        counts["model_none"]+=raw.get("action")=="none"
        counts["validation_none"]+=fallback
        counts["matched_habits"]+=bool(obs.get("revisit_evidence"))
        if r["id"] in (17,18,57,58):
            focus[r["id"]]=dict(raw_action=raw["action"],raw_target=raw["target"],validation_none=fallback)
    return dict(counts=dict(counts),focus=focus)
