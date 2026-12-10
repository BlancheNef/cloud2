"""Export the experiment's chronological foreground intervals without personal UI data."""
import argparse
import csv
import json
import re
from datetime import datetime
from pathlib import Path
from .evaluate import parse, seconds
from .operator import APPS
from .session import PLAN

NAMES = {"used":"闲鱼","jd":"京东","video":"哔哩哔哩","reader":"知乎","music":"网易云音乐",
         "map":"高德地图","weather":"华为天气","dict":"有道","web":"华为浏览器","note":"备忘录",
         "calc":"计算器","calendar":"日历","clock":"时钟"}


def export(log,ledger,epoch,end,output):
    raw=log.read_text(encoding="utf-8")
    rows,switches,_=parse(raw)
    start=epoch%86400; until=start+(end-epoch)
    known={data[0]:k for k,data in APPS.items()}
    events=[(max(at,start),known.get(app,"system")) for at,app in switches if start-1<=at<until]
    errors=[seconds(m[1]) for m in re.finditer(r"^([\d:.]+) sample_error ",raw,re.M)]
    operator=[json.loads(s) for s in ledger.read_text(encoding="utf-8").splitlines()]
    clock_file=ledger.parent/"start.utc"
    operator_start=(datetime.fromisoformat(clock_file.read_text(encoding="utf-8").strip()).timestamp()
                    if clock_file.exists() else epoch)
    with output.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f)
        w.writerow(["进入后秒","离开时秒","前台应用","至下次切换秒","角色目的或操作依据","预测请求数","采样错误数","程序确认的手势操作数"])
        for i,(at,app) in enumerate(events):
            stop=events[i+1][0] if i+1<len(events) else until
            # Operator and the phone use separate clocks a few seconds apart.
            launches=[a for a in operator if a["event"]=="attempt" and a["action"] in ("open","url") and
                      a["app"]==app and a.get("reason") and abs((a["at"]-operator_start)-(at-start))<14]
            if launches: reason=launches[-1]["reason"]
            else:
                active=next((p for p in reversed(PLAN[:-1]) if p[0]*60 <=at-start+3),None)
                reason=(active[2] if active and active[1]==app else
                        "无独立标签，当时的章节目的是"+active[2] if active else "无独立角色标签")
            gestures=sum(a["event"]=="success" and a.get("app")==app and a.get("action") in
                         ("input","tap","key","scroll") and at-start<=a["at"]-operator_start<stop-start for a in operator)
            w.writerow([round(at-start,1),round(stop-start,1),NAMES.get(app,"系统界面"),round(stop-at,1),reason,
                        sum(at<=r["at"]<stop for r in rows),sum(at<=err<stop for err in errors),gestures])


if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("log","ledger","output"):p.add_argument(name,type=Path)
    p.add_argument("--start",type=int,required=True);p.add_argument("--end",type=int,required=True)
    a=p.parse_args();export(a.log,a.ledger,a.start,a.end,a.output)
