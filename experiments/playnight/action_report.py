"""Score both arms with one recorded clock. Replicates 1–4 are not counted in the 62-request total."""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from statistics import median

from .action_ab import ARMS, FOCUS
from .action_sequence import action_sequence
from .evaluate import outcomes, parse
from .full_replay import lines
from .operator import APPS
from .trajectory import NAMES


def report(trial, output, dest):
    rows,switches,_=parse((trial/"actual.log").read_text(encoding="utf-8"))
    start=1796868896%86400
    end=start+3978
    switches=[x for x in switches if start<=x[0]<end]
    records=lines(output/"paired.jsonl")
    runs={(x["id"],x["rep"],x["arm"]):x for x in records}
    expected={(r["id"],rep,a) for r in rows for rep in range(5 if r["id"] in FOCUS else 1) for a in ARMS}
    if len(records)!=len(expected) or set(runs)!=expected:
        raise ValueError("incomplete or duplicate pipelines")
    names={v[0]:NAMES[k] for k,v in APPS.items()}
    fallback_reason="模型返回的动作或目标无效"
    archive=[x for path in (output/"calls").glob("*.jsonl") for x in lines(path)]
    responses={x["call_id"]:x for x in archive if x["event"]=="result"}
    invalid={}
    for x in archive:
        if x["event"]!="request" or x["agent"]!="resources":continue
        u=json.loads(x["payload"]["messages"][-1]["content"])
        o=u["observation"]
        try:
            msg=json.loads(responses[x["call_id"]]["raw_response"])["choices"][0]["message"]["content"]
            reply=json.loads(msg)
        except (ValueError, KeyError, TypeError):
            continue  # Unparseable pipelines did not yield a final resource decision.
        if reply.get("action")=="retain" and reply.get("target") not in u["retain_candidates"]:
            key=(o["current"]["visit_id"],"actions" if "observed_action_sequence" in o else "pages",
                 json.dumps(u["scene"],sort_keys=True))
            invalid.setdefault(key,[]).append(reply)
    paired=[]
    detail=["# 动作序列对照 · 真实回包","","第 1 次用于全程统计，第 2–5 次只用于观察四个重点请求的重复性。",""]
    for r in rows:
        i=r["id"]
        seq=action_sequence(r["payload"])
        detail.extend([f"## 第 {i} 号","","新增输入","", "```json",json.dumps(seq,ensure_ascii=False,indent=2),"```",""])
        for rep in range(5 if i in FOCUS else 1):
            pair={"id":i,"run":rep+1,"app":names.get(r["payload"]["current"]["bundle"],"系统或其他应用")}
            detail.extend([f"### 第 {rep+1} 次",""])
            for arm in ARMS:
                record=runs[i,rep,arm];reply=record["reply"]
                target=names.get(reply["target"],"其他应用") if reply["target"] else ""
                score=lambda elapsed: outcomes([dict(r,reply=reply,elapsed=elapsed)],switches,end)[0]["verdict"]
                pair.update({arm+"_action":reply["action"],arm+"_target":target,arm+"_window":score(r["elapsed"]),
                             arm+"_measured_window":score(record["elapsed"])})
                fallback=reply["reason"]==fallback_reason
                pair[arm+"_invalid_target"]=fallback
                detail.extend(["**"+("逐页摘要" if arm=="pages" else "逐页摘要加动作序列")+"**","",
                               "```json",json.dumps(reply,ensure_ascii=False,indent=2),"```",""])
                if fallback:
                    key=(r["visit"],arm,json.dumps(reply["scene"],sort_keys=True))
                    raw=invalid[key]
                    assert len(raw)==1
                    detail.extend(["候选校验前的模型原始输出","", "```json",json.dumps(raw[0],ensure_ascii=False,indent=2),"```",""])
            paired.append(pair)
    with dest.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(paired[0]))
        w.writeheader();w.writerows(paired)
    (output/"review.md").write_text("\n".join(detail),encoding="utf-8")
    base=[p for p in paired if p["run"]==1]
    counts={a:dict(Counter(p[a+"_window"] for p in base)) for a in ARMS}
    focus={i:{a:dict(Counter((p[a+"_action"]+" "+p[a+"_target"]).strip() for p in paired if p["id"]==i))
              for a in ARMS} for i in FOCUS}
    return dict(full=counts,focus=focus,measured_time_changes={a:sum(p[a+"_window"]!=p[a+"_measured_window"] for p in base) for a in ARMS},
                changed_decisions=sum((p["pages_action"],p["pages_target"])!=(p["actions_action"],p["actions_target"]) for p in base),
                median_pipeline_seconds={a:median(x["elapsed"] for x in records if x["rep"]==0 and x["arm"]==a) for a in ARMS})


if __name__=="__main__":
    p=argparse.ArgumentParser()
    for n in ("trial","output","dest"):p.add_argument(n,type=Path)
    a=p.parse_args();print(json.dumps(report(a.trial,a.output,a.dest),ensure_ascii=False,indent=2))
