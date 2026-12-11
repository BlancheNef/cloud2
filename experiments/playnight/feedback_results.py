"""Verify feedback routing against the actual model archives and score observed returns."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path

from .evaluate import outcomes, parse
from .operator import APPS
from .trajectory import NAMES


def read(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def report(trial, out):
    rows,switches,_=parse((trial/"actual.log").read_text(encoding="utf-8"))
    end=json.loads((trial/"clock.json").read_text(encoding="utf-8"))["phone_start"]%86400+3978
    switches=[s for s in switches if end-3978<=s[0]<end]
    runs=read(out/"results.jsonl")
    assert [r["id"] for r in rows]==[n["id"] for n in runs]
    calls={}
    for path in (out/"calls").glob("*.jsonl"):
        for record in read(path):
            if record["event"]!="request":continue
            payload=json.loads(record["payload"]["messages"][1]["content"])
            key=payload["observation"]["current"]["visit_id"],record["agent"]
            assert key not in calls
            calls[key]=payload
    names={v[0]:NAMES[k] for k,v in APPS.items()}
    by_visit={r["visit"]:(r,n) for r,n in zip(rows,runs)}
    def name(b):return names.get(b,"系统或其他") if b else ""
    def score(r,reply,elapsed):
        if reply is None:return "missing_reply"
        return outcomes([dict(r,reply=reply,elapsed=elapsed)],switches,end)[0]["verdict"]
    records=[]
    focus=[]
    for r,n in zip(rows,runs):
        visit=r["visit"];prior=n["feedback"]
        reply=n.get("reply");old=r.get("reply")
        scene=calls.get((visit,"scene"));resources=calls.get((visit,"resources"))
        assert scene is not None
        assert "prior_resource" not in scene and "prior_resource" not in scene["observation"]
        if prior:
            source,old_run=by_visit[prior["for_visit_id"]]
            sent=source["payload"]
            eligible=(set(sent["installed"]) & set(sent["recently_visible"]))-{sent["current"]["bundle"]}
            ready=round(source["at"]*1000)+old_run["elapsed_ms"]
            until=min(round(r["at"]*1000),ready+prior["resource"]["window_ms"])
            expected=next((dict(bundle=b,after_reply_ms=round(t*1000)-ready) for t,b in switches
                           if b in eligible and ready<round(t*1000)<=until),None)
            assert prior["resource"].get("observed_candidate_return")==expected
            s=scene["observation"]["prior_scene"]
            assert s["for_visit_id"]==prior["for_visit_id"] and all(s[k]==v for k,v in prior["scene"].items())
            if resources:
                f=resources["prior_resource"]
                assert f["for_visit_id"]==prior["for_visit_id"] and all(f[k]==v for k,v in prior["resource"].items())
        else:
            assert "prior_scene" not in scene["observation"] and (not resources or "prior_resource" not in resources)
        if reply:
            assert resources and resources["scene"]==reply["scene"]
        if r["id"] in (58,59):
            focus.append(dict(id=r["id"],visit_id=visit,scene_input=scene,
                resource_input={k:v for k,v in (resources or {}).items() if k not in ("installed","prewarm_candidates")},
                phone_reply=reply,feedback_from_phone=prior,error=n.get("error")))
        elapsed=n["elapsed_ms"]/1000
        records.append(dict(id=r["id"],foreground=name(r["payload"]["current"]["bundle"]),
            prior_visit=prior["for_visit_id"] if prior else "",prior_outcome=prior["resource"]["outcome"] if prior else "",
            prior_considered=name(prior["resource"]["considered_target"]) if prior else "",
            observed_candidate=name(prior["resource"].get("observed_candidate_return",{}).get("bundle")) if prior else "",
            action=(reply or {}).get("action",""),target=name((reply or {}).get("target")),
            considered=name((reply or {}).get("considered_target")),
            live=score(r,old,r.get("elapsed",0)),loop=score(r,reply,elapsed),
            loop_at_live_arrival=score(r,reply,r["elapsed"]) if old else "no_reference_time"))
    with (out/"checkpoints.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=records[0]);writer.writeheader();writer.writerows(records)
    (out/"58-59.json").write_text(json.dumps(focus,ensure_ascii=False,indent=2),encoding="utf-8")
    common=[r for r in records if "missing_reply" not in (r["live"],r["loop"])]
    result=dict(count=len(records),with_feedback=sum(bool(r["prior_visit"]) for r in records),
                live=dict(Counter(r["live"] for r in records)),loop=dict(Counter(r["loop"] for r in records)),
                common=len(common),common_live=dict(Counter(r["live"] for r in common)),
                common_loop_fixed_clock=dict(Counter(r["loop_at_live_arrival"] for r in common)))
    print(json.dumps(result,indent=2))
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("trial",type=Path);p.add_argument("out",type=Path)
    a=p.parse_args();report(a.trial,a.out)
