"""Compare the optional context on identical prefixes. Model calls never see the role plan."""
import argparse
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from collections import defaultdict
from pathlib import Path
from src.server import handle_predict
from .evaluate import parse, outcomes
from .session import PLAN
from .interruptions import LOOKUPS


def checkpoints(rows, start, low, high):
    # One entry and, if present, the last page change within the first 90s of
    # each chapter. Selection uses time and foreground only, never the outcome.
    from .operator import APPS
    chosen={}
    for i,(minute,app,*_) in enumerate(PLAN[:-1]):
        if not low<=minute<high:continue
        start_t=start+minute*60
        available=[r for r in rows if r.get("payload",{}).get("current",{}).get("bundle")==APPS[app][0]
            and start_t-6<=r["at"]<min(start+PLAN[i+1][0]*60, start_t+90) and "reply" in r]
        if not available:continue
        entries=[r for r in available if r["payload"]["event"]["type"]=="app_changed"]
        if entries: chosen[entries[0]["id"]]=entries[0]
        pages=[r for r in available if r["payload"]["event"]["type"]=="page_changed"]
        if pages: chosen[pages[-1]["id"]]=pages[-1]
    for minute,src,dest,hold,_ in LOOKUPS:
        if not low<=minute<high:continue
        t=start+minute*60
        for offset,app in ((0,dest),(hold,src)):
            match=next((r for r in rows if "payload" in r and "reply" in r
                        and t+offset-7<=r["at"]<=t+offset+12
                        and r["payload"]["event"]["type"]=="app_changed"
                        and r["payload"]["current"]["bundle"]==APPS[app][0]),None)
            if match:chosen[match["id"]]=match
    return list(chosen.values())


def main():
    p=argparse.ArgumentParser();p.add_argument("log",type=Path);p.add_argument("out",type=Path)
    p.add_argument("--start",type=int,required=True,help="device Unix start")
    p.add_argument("--lo",type=float,default=0);p.add_argument("--hi",type=float,default=40)
    p.add_argument("--variant",choices=["candidate","repeat"],default="candidate");a=p.parse_args()
    os.environ["CLOUD2_TASK_CONTEXT"]="1" if a.variant=="candidate" else "0"
    rows,switches,end=parse(a.log.read_text(encoding="utf-8"))
    sample=checkpoints(rows,a.start%86400,a.lo,a.hi)
    def replay(row):
        begin=time.monotonic()
        res=handle_predict(row["payload"])
        elapsed=time.monotonic()-begin
        updated={**row,"reply":res,"elapsed":elapsed}
        return {"id":row["id"],"app":row["payload"]["current"]["bundle"],"visit":row["visit"],
            "original":row["reply"],"replay":res,
            "original_score":outcomes([row],switches,end)[0],
            "replay_score":outcomes([updated],switches,end)[0],
            "same_delay_replay_score":outcomes([{**row,"reply":res}],switches,end)[0]}
    a.out.parent.mkdir(parents=True,exist_ok=True)
    existing=json.loads(a.out.read_text(encoding="utf-8")) if a.out.exists() else []
    done={r["id"] for r in existing}
    with ThreadPoolExecutor(max_workers=2) as pool:
        for record in pool.map(replay,[r for r in sample if r["id"] not in done]):
            existing.append(record)
            a.out.write_text(json.dumps(existing,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"{a.variant}: {len(existing)} paired checkpoints")

if __name__=="__main__":main()
