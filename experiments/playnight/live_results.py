"""Score newly collected phone replies using the phone's clock and observed foreground."""
from collections import Counter
import argparse
import csv
from datetime import datetime
import json
from pathlib import Path
from statistics import median

from .evaluate import outcomes, parse, seconds
from .operator import APPS
from .trajectory import NAMES


def report(folder, start, duration):
    wall = datetime.fromisoformat((folder/"start.utc").read_text().strip()).timestamp()
    raw=(folder/"actual.log").read_text(encoding="utf-8")
    all_rows,all_switches,_=parse(raw)
    rows=[r for r in all_rows if start<=r["at"]<start+duration]
    switches=[s for s in all_switches if start<=s[0]<start+duration]
    scored={r["id"]:r for r in outcomes(rows,switches,start+duration)}
    names={spec[0]:NAMES[k] for k,spec in APPS.items()}
    def name(bundle):
        return names.get(bundle,"系统或其他") if bundle else ""
    public=[]
    for r in rows:
        p=r.get("payload",{});dec=r.get("reply",{});v=scored.get(r["id"],{})
        public.append(dict(id=r["id"],at_seconds=round(r["at"]-start,1),
                event=p.get("event",{}).get("type"),app=name(p.get("current",{}).get("bundle")),
                from_app=name((p.get("trajectory") or [{}])[-1].get("bundle")),action=dec.get("action"),
                target=name(dec.get("target")),window=v.get("verdict","missing_reply"),
                elapsed_s=r.get("elapsed"),earlier=len(p.get("earlier_visits") or []),
                pressure_sample="reclaim" in p.get("memory",{}),
                invalid_target=dec.get("reason")=="模型返回的动作或目标无效"))
    ledger=[json.loads(line) for line in (folder/"operator.jsonl").read_text(encoding="utf-8").splitlines()]
    stats=dict(duration=duration,requests=len(rows),replies=len(scored),
               actions=dict(Counter(x["action"] for x in public if x["action"])),
               windows=dict(Counter(x["window"] for x in public)),changes=len(switches),
               role_apps=sorted({name(b) for _,b in switches if b in names}),
               invalid_targets=sum(x["invalid_target"] for x in public),
               median_s=median(x["elapsed_s"] for x in public if x["elapsed_s"] is not None) if scored else None,
               earlier=sum(x["earlier"]>0 for x in public),pressure_samples=sum(x["pressure_sample"] for x in public),
               sample_errors=sum(1 for l in raw.splitlines() if " sample_error " in l and
                         l[:1].isdigit() and start<=seconds(l.split()[0])<start+duration),
               successful_gestures=sum(x["event"]=="success" and x.get("action") in ("input","key","tap","scroll")
                                       and wall<=x["at"]<wall+duration for x in ledger))
    # Join the role operator's *actual* launch to the observed transition. IDs
    # from an earlier session are never meaningful on a different phone trace.
    lookups=[]
    for lookup in (l for l in ledger if l["event"]=="lookup"):
        outing={"source":NAMES[lookup["back"]],"destination":NAMES[lookup["app"]]}
        def find(app,at):
            return next((r for r in rows if -1<=r["at"]-at<=15 and
                         r.get("payload",{}).get("event",{}).get("type")=="app_changed" and
                         r["payload"]["current"]["bundle"]==APPS[app][0]),None)
        back=next((l for l in ledger if l["at"]>=lookup["at"] and l["event"]=="attempt" and
                   l["at"]<lookup["at"]+65 and l.get("app")==lookup["back"] and l.get("action")=="open"),None)
        for direction,app,launch in (("out",lookup["app"],lookup),("back",lookup["back"],back)):
            r=find(app,start+launch["at"]-wall) if launch else None
            outing[direction]=r["id"] if r else None
            outing[direction+"_window"]=scored.get(r["id"],{}).get("verdict","missing_reply") if r else None
        lookups.append(outing)
    stats["short_lookups"]=lookups
    if public:
        with (folder/"live-checkpoints.csv").open("w",encoding="utf-8-sig",newline="") as f:
            w=csv.DictWriter(f,fieldnames=public[0]);w.writeheader();w.writerows(public)
    (folder/"live-summary.json").write_text(json.dumps(stats,indent=2,ensure_ascii=False),encoding="utf-8")
    return stats


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("folder",type=Path)
    p.add_argument("--phone-start",type=float,required=True,help="phone UTC seconds since midnight")
    p.add_argument("--duration",type=float,default=3978)
    a=p.parse_args()
    print(json.dumps(report(a.folder,a.phone_start,a.duration),ensure_ascii=False,indent=2))
