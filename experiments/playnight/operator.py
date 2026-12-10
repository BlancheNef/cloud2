"""Operate a single consenting experiment phone. The private ledger is never model input."""
import argparse
import datetime as dt
import json
import os
import re
import shlex
import subprocess
import time
from pathlib import Path
from urllib.parse import quote

REMOTE = os.environ.get("PLAYNIGHT_PHONE_DIR", "/data/local/tmp/playnight-1210")
LOCAL = Path(os.environ.get("PLAYNIGHT_LOCAL_DIR", Path(__file__).resolve().parents[2] / "llm-archive/playnight-1210"))
APPS = {
    "used": ("com.taobao.idlefish4ohos", "EntryAbility"),
    "jd": ("com.jd.hm.mall", "EntryAbility"),
    "video": ("yylx.danmaku.bili", "EntryAbility"),
    "reader": ("com.zhihu.hmos", "PhoneAbility"),
    "music": ("com.netease.cloudmusic.hm", "EntryAbility"),
    "map": ("com.amap.hmapp", "EntryAbility"),
    "weather": ("com.huawei.hmsapp.totemweather", "com.huawei.hmsapp.totemweather.MainAbility"),
    "dict": ("com.hm.youdao", "EntryAbility"),
    "web": ("com.huawei.hmos.browser", "MainAbility"),
    "note": ("com.huawei.hmos.notepad", "MainAbility"),
    "calc": ("com.huawei.hmos.calculator", "CalculatorAbility"),
    "calendar": ("com.huawei.hmos.calendar", "MainAbility"),
    "clock": ("com.huawei.hmos.clock", "com.huawei.hmos.clock.phone"),
}


def shell(s):
    r = subprocess.run(["hdc", "shell", s], capture_output=True, timeout=18)
    return r.stdout.decode("utf-8", errors="replace").strip()


def snapshot():
    return json.loads(shell("cat "+REMOTE+"/selectors.json"))


def append(event, **data):
    with (LOCAL/"operator.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(dict(at=time.time(), event=event, **data), ensure_ascii=False)+"\n")


def check(app):
    bundle = APPS[app][0]
    if not shell("/data/local/tmp/phone2/observe").endswith("bundle="+bundle):
        raise ValueError("unexpected foreground")
    s = snapshot()
    if s["bundle"] != bundle or abs(time.time()-s["at"]) > 12:
        raise ValueError("stale selectors")
    return s


def gesture(cmd):
    out = shell("uitest uiInput "+cmd)
    if "No Error" not in out:
        raise ValueError("gesture rejected")


def center(n):
    x1,y1,x2,y2=map(int,re.findall(r"-?\d+", n["Bounds"]))
    x,y=(x1+x2)//2,(y1+y2)//2
    if not (0 < x < 1316 and 130 < y < 2832): raise ValueError("outside display")
    return x,y


def tap(app, pattern, index=0):
    s=check(app)
    nodes=[n for n in s["controls"] or [] if re.fullmatch(pattern, n["ID"] or "@"+n["Type"], re.I)]
    x,y=center(nodes[index])
    gesture(f"click {x} {y}")
    return nodes[index]["ID"] or nodes[index]["Type"]


def run(app, action, param="", idx=0):
    b,a=APPS[app]
    if action in ("open","url"):
        cmd=f"aa start -b {b} -a {a}"
        if action=="url":
            if app!="web" or not param.startswith("https://"): raise ValueError("invalid browser URL")
            cmd+=" -A ohos.want.action.viewData -U "+shlex.quote(param)
        if "successfully" not in shell(cmd): raise ValueError("launch failed")
        time.sleep(1)
        if not shell("/data/local/tmp/phone2/observe").endswith("bundle="+b): raise ValueError("foreground not confirmed")
        return b
    if action=="tap": return tap(app,param,idx)
    s=check(app)
    if action=="scroll":
        if not any(n["Scroll"] for n in s["controls"] or []): raise ValueError("no scrollable container")
        gestures={"up":"swipe 670 2010 648 961 650","short":"swipe 644 1775 651 1340 560","down":"swipe 654 980 662 1925 605"}
        gesture(gestures[param]); return "swipe"
    if action=="input":
        if any(re.search(r"password|captcha|phone.?number|sms[_-]|one.?key.?login|authcode", n["ID"], re.I)
               for n in s["controls"] or []):
            raise ValueError("account input surface")
        if not any(n["Type"] in ("TextInput","TextArea","RichEditor","SearchField","Search","Web") for n in s["controls"] or []):
            raise ValueError("no input structure")
        gesture("text "+shlex.quote(param));return "entered"
    if action=="key" and param in ("Back","2054"): gesture("keyEvent "+param);return "key"
    raise ValueError("unknown operation")


def perform(app, action, param="", idx=0, reason=""):
    if (LOCAL/"manual.pause").exists():
        append("skip",app=app,action=action,error="operator paused for user");return False
    append("attempt",app=app,action=action,param=param,index=idx,reason=reason)
    try:
        outcome=run(app,action,param,idx)
        append("success",app=app,action=action,outcome=outcome)
        return True
    except (ValueError,KeyError,IndexError,subprocess.TimeoutExpired) as e:
        append("skip",app=app,action=action,error=str(e)[:120])
        return False


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("app",choices=APPS);p.add_argument("action");p.add_argument("param",nargs="?",default="")
    p.add_argument("--idx",type=int,default=0); p.add_argument("--why",default="")
    a=p.parse_args()
    if not perform(a.app,a.action,a.param,a.idx,a.why): raise SystemExit(1)
