"""Accelerated timeline replay through the Go phone client and a private HTTP server."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.error import HTTPError
import json
import os
from pathlib import Path
import subprocess
from threading import Thread
from time import monotonic

from src.server import PredictHandler, ThreadingHTTPServer
from .evaluate import parse
from .end_to_end_audit import audit
from .full_replay import append, compare_scene, lines
from .full_report import report


def replay(trial, sessions, phone, out, start, duration):
    out = out.resolve()
    out.mkdir(exist_ok=True, parents=True)
    if (out / "requests.jsonl").exists():
        raise ValueError("use a new output directory")
    os.environ.update(CLOUD2_TASK_CONTEXT="1", CLOUD2_ACTION_SEQUENCE="1", LLM_ARCHIVE_DIR=str(out/"calls"))
    rows, _, _ = parse((trial/"actual.log").read_text(encoding="utf-8"))
    clock = start % 86400
    rows = [r for r in rows if clock <= r["at"] < clock + duration]
    if [r["id"] for r in rows] != list(range(1,63)):
        raise ValueError("expected all 62 ordered playnight requests inside the time window")
    for r in rows:
        append(out/"requests.jsonl", r["payload"])
    env = dict(os.environ, PHONE2_CONTEXT_REPLAY_DIR=str(out), PHONE2_BEHAVIOR_DIR=str(out/"habits"))
    (out/"habits").mkdir()
    phone = phone.resolve()
    subprocess.run(["go","test","./src","-run","^TestReplayEarlierVisits$","-count=1"],cwd=phone,env=env,check=True)
    client = out / ("phone2.exe" if os.name=="nt" else "phone2")
    subprocess.run(["go","build","-trimpath","-o",str(client),"./src"],cwd=phone,check=True)
    earlier = lines(out/"earlier.jsonl")
    assert len(earlier)==len(rows)
    history = json.loads(sessions.read_text(encoding="utf-8"))
    history = [[e for e in group if start <= e["At"] < start+duration] for group in history]
    history = [g for g in history if g]
    departures = [e for group in history for e in group]
    if len(departures)!=31 or not all(start <= e["At"] < start+duration for e in departures):
        raise ValueError("expected the in-session journal for playnight")
    # Manual pre-holdout review, automatic 24-departure batch, manual end-of-run review.
    checkpoints = [(max(2400, departures[12]["At"]-start),13),
                   (departures[23]["At"]-start+1,24),(duration,31)]
    completed = []
    def call(*args):
        p=subprocess.run([str(client),*args],env=env,capture_output=True,timeout=85)
        if p.returncode:
            raise RuntimeError(p.stderr.decode("utf-8",errors="replace"))
        return p.stdout

    def refresh(now):
        while checkpoints and checkpoints[0][0] <= now:
            offset,n=checkpoints.pop(0)
            allowed = departures[n-1]["At"]
            prefix = [[e for e in group if e["At"] <= allowed] for group in history]
            prefix = [g for g in prefix if g]
            assert sum(map(len,prefix))==n and allowed<=start+now
            (out/"habits/sessions.json").write_text(json.dumps(prefix),encoding="utf-8")
            call("behavior","refresh")
            rules=json.loads((out/"habits/rules.json").read_text(encoding="utf-8"))
            append(out/"behavior.jsonl",dict(prefix=n,segments=len(prefix),offset=offset,rules=len(rules)))

    with ThreadingHTTPServer(("127.0.0.1",0),PredictHandler) as server:
        env["PHONE2_PREDICT_URL"]=f"http://127.0.0.1:{server.server_port}/predict"
        worker=Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            for row,old_visits in zip(rows,earlier):
                refresh(row["at"]-clock)
                p=dict(row["payload"])
                for k in ("last_decision","earlier_visits","behavior_rules"):
                    p.pop(k,None)
                if old_visits:
                    p["earlier_visits"]=old_visits
                arrived=[r for r in completed if r["ready"]<=row["at"]]
                if arrived:
                    last=max(arrived,key=lambda r:r["visit"])
                    p["last_decision"]=dict(for_visit_id=last["visit"],action=last["reply"]["action"],
                        target=last["reply"]["target"],execution_status="not_executed")
                request=out/"current.json"
                request.write_text(json.dumps(p,ensure_ascii=False),encoding="utf-8")
                t=monotonic()
                try:
                    raw=call("predict","replay",str(request))
                except RuntimeError as e:
                    append(out/"retries.jsonl",dict(id=row["id"],error=str(e)))
                    raw=call("predict","replay",str(request))
                elapsed=monotonic()-t
                reply=json.loads(raw)
                rec=dict(id=row["id"],visit=row["visit"],last_decision=p.get("last_decision"),reply=reply,
                         earlier_count=len(old_visits or []),elapsed=elapsed,ready=row["at"]+elapsed)
                completed.append(rec)
                append(out/"results.jsonl",rec)
                print(f"HTTP prediction {row['id']}/{len(rows)}",flush=True)
            refresh(duration)
        finally:
            server.shutdown()
            worker.join()
    grade_and_report(trial,out,clock,duration)


def grade_and_report(trial,out,clock,duration,*,report_only=False):
    rows,_,_=parse((trial/"actual.log").read_text(encoding="utf-8"))
    rows=[r for r in rows if clock<=r["at"]<clock+duration]
    os.environ["LLM_ARCHIVE_DIR"]=str(out/"calls")
    cached={g["id"] for g in lines(out/"grades.jsonl")} if (out/"grades.jsonl").exists() else set()
    with ThreadPoolExecutor(max_workers=4) as reviewers:
        futures={}
        no_balance = False
        for r,new,older in zip(rows,lines(out/"results.jsonl"),lines(out/"earlier.jsonl"),strict=True):
            assert r["id"]==new["id"]
            if not report_only and r["id"] not in cached:
                futures[reviewers.submit(compare_scene,r,new,older,clock)]=r["id"]
        for f in as_completed(futures):
            if f.cancelled():
                continue
            try:
                append(out/"grades.jsonl",f.result())
            except HTTPError as e:
                if e.code!=402:
                    raise
                if not no_balance:
                    print("Judge balance exhausted. Saving available grades and all predictions.",flush=True)
                    no_balance=True
                    for pending in futures:
                        pending.cancel()
    result=report(trial,out,clock,duration,Path(__file__).with_name("checkpoints.csv"),out/"checkpoints.csv",
                  allow_partial_grades=True)
    result["audit"]=audit(out,rows)
    (out/"summary.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(json.dumps(result,indent=2),flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("trial","sessions","phone","out"):
        p.add_argument(arg,type=Path)
    p.add_argument("--start",type=int,default=1796868896)
    p.add_argument("--duration",type=int,default=3978)
    p.add_argument("--grade-only",action="store_true")
    p.add_argument("--report-only",action="store_true",help="generate reports from archives without calling a model")
    a=p.parse_args()
    if a.grade_only or a.report_only:
        grade_and_report(a.trial,a.out.resolve(),a.start%86400,a.duration,report_only=a.report_only)
    else:
        replay(a.trial,a.sessions,a.phone,a.out,a.start,a.duration)
