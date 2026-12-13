"""Join a private watch log by request id, then evaluate the observed 45-second horizon."""
import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

REQUEST = re.compile(r"^([\d:.]+) predict_request id=(\d+) visit=(\d+) ")
RESULT = re.compile(r"^([\d:.]+) predict_result id=(\d+) elapsed_ms=(\d+) (\{.*\})$")
SWITCH = re.compile(r"^([\d:.]+) app_changed from=(\S+) to=(\S+)")


def seconds(stamp):
    h,m,s=stamp.split(":")
    return int(h)*3600+int(m)*60+float(s)


def parse(log):
    rows={}; switches=[]; last=0; pending=None
    for line in log.splitlines():
        if m:=re.match(r"^(\d\d:\d\d:\d\d\.\d+)",line): last=seconds(m[1])
        if m:=SWITCH.match(line):
            switches.append((seconds(m[1]),m[3]))
        if m:=REQUEST.match(line):
            pending=int(m[2]); rows[pending]={"id":pending,"at":seconds(m[1]),"visit":int(m[3])}
        elif line.startswith("{") and pending is not None:
            p=json.loads(line)
            if (isinstance(p,dict) and p.get("schema_version")==2 and pending in rows
                    and rows[pending]["visit"]==p.get("current",{}).get("visit_id")):
                rows[pending]["payload"]=p
            pending=None
        if m:=RESULT.match(line):
            if int(m[2]) in rows:
                rows[int(m[2])].update(reply=json.loads(m[4]),elapsed=int(m[3])/1000)
    return list(rows.values()),switches,last


def outcomes(rows,switches,end,window=45):
    out=[]
    for r in rows:
        if "reply" not in r or "payload" not in r:continue
        t=r["at"]; ready=t+r["elapsed"]; target=r["reply"]["target"]
        future=[(at,b) for at,b in switches if at>t]
        hit=next((at for at,b in future if b==target),None)
        verdict=("abstain" if not target else "late" if hit is not None and hit<=ready else
                 "target_in_window" if hit is not None and hit<=ready+window else
                 "censored" if end<ready+window else "no_target_in_window")
        action = r["reply"]["action"]
        if action == "kill":
            verdict = {"target_in_window": "kill_return_risk",
                       "no_target_in_window": "kill_no_return_observed"}.get(verdict, verdict)
        out.append(dict(id=r["id"],visit=r["visit"],action=action,verdict=verdict,
                        next_hit=bool(action != "kill" and target and future and future[0][1]==target),elapsed=r["elapsed"]))
    return out


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("log",type=Path)
    a=p.parse_args(); rows,switches,end=parse(a.log.read_text(encoding="utf-8"))
    from collections import Counter
    result=outcomes(rows,switches,end)
    print(json.dumps({"requests":len(rows),"parsed_results":len(result),"switches":len(switches),
          "window_counts":dict(Counter(i["verdict"] for i in result)),
          "median_inference_seconds":median(i["elapsed"] for i in result) if result else None}))
