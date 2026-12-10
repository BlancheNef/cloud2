"""Repeat the role on a real attached phone in wall time. Never plays logged requests."""
import datetime as dt
import re
import subprocess
import time

from .operator import LOCAL, append, perform, check
from .interruptions import LOOKUPS
from .session import PLAN, actions, evidence, current_ids, SEARCH, look, public_page


def search(app, term):
    # Require a search surface before typing. Never fill a login or comment field.
    ids=current_ids(app)
    def fields(rows):
        return [i for i,t in rows if t in ("TextInput","Search","SearchField") and "search" in i.lower()]
    if not fields(ids):
        entries=[i for i,t in ids if i and re.fullmatch(SEARCH,i) and not
                 re.search(r"scan|camera|voice|microphone|permission|clear|cancel",i,re.I)]
        if not entries or not perform(app,"tap",re.escape(entries[0])):
            return
        time.sleep(2)
    ids=fields(current_ids(app))
    if not ids:
        append("skip",app=app,action="search",error="no identified search field")
        return
    if perform(app,"tap",re.escape(ids[0])) and perform(app,"input",term):
        perform(app,"key","2054")


def draft(final):
    # Only write into an editor reached by tapping New in this very operation.
    if not any(i=="createNote" for i,_ in current_ids("note")):
        append("skip",app="note",action="draft",error="no new-note control")
        return
    if not perform("note","tap","createNote"):
        return
    time.sleep(2)
    editors=[(i,t) for i,t in current_ids("note") if t in ("RichEditor","TextArea")]
    if editors:
        i,t=editors[0]
        if perform("note","tap",re.escape(i) if i else "@"+t):
            text=("实验草稿：两人预算1200元，确认底座、双手柄和卡带。" if not final else
                  "实验草稿：决定先借一套试一晚，确认摇杆、电视输出和已有卡带再买。")
            if perform("note","input",text):
                perform("note","key","Back")


def plan():
    tasks=[]
    for minute,app,intent,tag in PLAN[:-1]:
        def enter(app=app,intent=intent,tag=tag,minute=minute):
            append("chapter",app=app,intent=intent,tag=tag,minute=minute)
            perform(app,"open",reason=intent)
        tasks.append((minute*60,app,enter))
        ops=actions(tag,app)
        queries={"二手":"Switch 双人 底座","评测":"马力欧赛车8 双人 同屏 Switch",
                 "比价":"Nintendo Switch OLED 国行","配件":"Switch Joy-Con 手柄",
                 "验机":"Switch 二手 手柄 漂移 验机","查词":"drift","休息":"Mario Kart 8 soundtrack",
                 "面交":"武汉 江汉路地铁站","消遣":"马力欧赛车8 配乐 Rainbow Road"}
        if tag in queries:
            ops=[(10,lambda a=app,q=queries[tag]:search(a,q)),
                 (39,lambda a=app:look(a,"short")),(85,lambda a=app:look(a,"up"))]
        if tag in ("比价","配件"):
            ops.append((60,lambda:perform("jd","tap","SCMISearch_card_main_image",1)))
        if tag=="二手":
            ops.extend([(53,lambda:perform("used","tap",r"dx_feedback_card_\d+")),
                        (115,lambda:look("used","short"))])
        if tag=="天气":
            ops.append((42,lambda:public_page("https://weather.cma.cn/")))
        if tag in ("草稿","收尾"):
            ops=[(12,lambda final=tag=="收尾":draft(final))]
        for offset,fn in ops:
            tasks.append((minute*60+offset,app,fn))
    for minute,src,dest,hold,reason in LOOKUPS:
        def leave(src=src,dest=dest,reason=reason,minute=minute):
            check(src)
            append("lookup",app=dest,back=src,intent=reason,minute=minute)
            perform(dest,"open",reason=reason)
        def back(src=src,dest=dest):
            check(dest)
            perform(src,"open",reason="结束短查，回到刚才的任务")
        tasks.extend([(minute*60,dest,leave),(minute*60+hold+1,src,back)])
    return sorted(tasks,key=lambda x:x[0])


def main():
    # Exclusive creation prevents appending a second run to an existing trace.
    with (LOCAL/"start.utc").open("x",encoding="utf-8") as f:
        f.write(dt.datetime.now(dt.timezone.utc).isoformat())
    start=time.monotonic()
    for offset,app,fn in plan():
        time.sleep(max(0,start+offset-time.monotonic()))
        try:
            fn()
            evidence(app)
        except (ValueError,KeyError,OSError,IndexError,TimeoutError,subprocess.TimeoutExpired) as exc:
            append("skip",app=app,error=str(exc)[:100])
    time.sleep(max(0,start+3978-time.monotonic()))
    append("finished",duration_s=time.monotonic()-start)


if __name__=="__main__":
    main()
