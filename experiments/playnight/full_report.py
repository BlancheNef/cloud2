"""Export aggregate and per-request results; never publish raw app inventories or page IDs."""
from collections import Counter
import argparse
import csv
import json
from pathlib import Path
from statistics import median

from .evaluate import outcomes, parse
from .full_replay import lines, reference
from .operator import APPS
from .trajectory import NAMES


def report(trial, output, start, duration, checkpoints, destination, *, allow_partial_grades=False):
    rows, switches, _ = parse((trial/"actual.log").read_text(encoding="utf-8"))
    end = start + duration
    switches = [(t,b) for t,b in switches if start <= t < end]
    rows = [r for r in rows if start <= r["at"] < end]
    runs = {r["id"]:r for r in lines(output/"results.jsonl")}
    grades = {r["id"]:r for r in lines(output/"grades.jsonl")} if (output/"grades.jsonl").exists() else {}
    expected = {r["id"] for r in rows}
    if expected != runs.keys() or not grades.keys() <= expected or (not allow_partial_grades and expected != grades.keys()):
        raise ValueError("replay or grading is incomplete")
    names = {spec[0]:NAMES[k] for k,spec in APPS.items()}
    def name(b):
        return names.get(b, "系统或其他应用") if b else "—"
    records = []
    for r in rows:
        i = r["id"]
        new, g = runs[i], grades.get(i, {"role":reference(r, start)})
        def verdict(reply, elapsed):
            return outcomes([dict(r, reply=reply, elapsed=elapsed)],switches,end)[0]["verdict"]
        payload = r["payload"]
        retainable = (set(payload["recently_visible"]) & set(payload["installed"])) - {payload["current"]["bundle"]}
        observed_opportunity = any(verdict({"action":"retain","target":b},r["elapsed"]) == "target_in_window"
                                   for b in retainable)
        records.append(dict(id=i, minute=round((r["at"]-start)/60,2), app=name(r["payload"]["current"]["bundle"]),
                            event=r["payload"]["event"]["type"], earlier_count=new["earlier_count"],
                            observed_retain_opportunity=observed_opportunity,
                            original_action=r["reply"]["action"], original_target=name(r["reply"]["target"]),
                            latest_action=new["reply"]["action"], latest_target=name(new["reply"]["target"]),
                            original_window=verdict(r["reply"],r["elapsed"]),
                            latest_window=verdict(new["reply"],r["elapsed"]),
                            latest_measured_window=verdict(new["reply"],new["elapsed"]),
                            role=g["role"], original_goal=g.get("original",{}).get("goal"),
                            latest_goal=g.get("latest",{}).get("goal"),
                            original_overclaim=g.get("original",{}).get("overclaim"),
                            latest_overclaim=g.get("latest",{}).get("overclaim")))
    def aggregate(records):
        judged = [x for x in records if x["role"] and x["latest_goal"] is not None]
        return dict(count=len(records),earlier=sum(x["earlier_count"]>0 for x in records),judged=len(judged),
                    observed_retain_opportunities=sum(x["observed_retain_opportunity"] for x in records),
                    windows={k:dict(Counter(r[k] for r in records)) for k in
                             ("original_window","latest_window","latest_measured_window")},
                    points={k:sum(r[k] for r in judged) for k in ("original_goal","latest_goal")},
                    overclaims={k:sum(r[k] for r in judged) for k in ("original_overclaim","latest_overclaim")})
    with checkpoints.open(encoding="utf-8-sig") as f:
        selected={int(r["请求号"]) for r in csv.DictReader(f)}
    result=dict(all=aggregate(records),prior_19=aggregate([r for r in records if r["id"] in selected]),
                median_live_seconds=median(r["elapsed"] for r in rows),
                median_local_replay_seconds=median(r["elapsed"] for r in runs.values()))
    with destination.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(records[0]))
        w.writeheader()
        w.writerows(records)
    def cell(v):
        return str(v).replace("|","\\|").replace("\r"," ").replace("\n"," ")
    detail=["# 全量回放逐条复盘", "",
            "原版取自手机当时收到的回包，新版为当前框架的独立回放。角色目的及实际后续仅供复盘。",""]
    for event, row in zip(records, rows):
        i=row["id"]
        detail.extend([f"## 第 {i} 号 · {event['app']} · 第 {event['minute']:.2f} 分钟","",
                       f"角色目的为「{event['role'] or '无独立标签'}」。新增较早页面 {event['earlier_count']} 条。","",
                       "| 项目 | 原版 | 新版 |","|---|---|---|"])
        old=row["reply"]
        new=runs[i]["reply"]
        for field in ("context","task","activity","next_activity","evidence","alternative"):
            detail.append(f"| {field} | {cell(old['scene'].get(field,''))} | {cell(new['scene'].get(field,''))} |")
        detail.extend([f"| 资源建议 | {old['action']} · {event['original_target']} | {new['action']} · {event['latest_target']} |",
                       f"| 资源理由 | {cell(old['reason'])} | {cell(new['reason'])} |",
                       f"| 窗口判定 | {event['original_window']} | {event['latest_window']} |",""])
    (output/"review.md").write_text("\n".join(detail),encoding="utf-8")
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name_ in ("trial","output","destination"):
        p.add_argument(name_,type=Path)
    p.add_argument("--start",type=int,required=True)
    p.add_argument("--duration",type=int,required=True)
    args=p.parse_args()
    print(json.dumps(report(args.trial,args.output,args.start%86400,args.duration,
                      Path(__file__).with_name("checkpoints.csv"),args.destination),indent=2,ensure_ascii=False))
