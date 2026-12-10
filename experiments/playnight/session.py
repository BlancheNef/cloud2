"""Wall-clock role script. Run from a configured experiment phone with its own watch log.

Opening a page does not establish that a search, edit or purchase happened. The action
ledger records failed attempts, foreground checks, and selector evidence separately.
"""
import datetime as dt
import json
import re
import time
from .operator import APPS, LOCAL, REMOTE, append, check, perform, shell, snapshot

# All times are minutes from the first marketplace launch, not simulated durations.
# First two scenes are hand-operated. From minute 40 the intent labels are held out.
PLAN = [
    (0, "used", "比较两台二手主机的附件和报价", "二手"),
    (2.6, "video", "查找同屏实机，确认两个人能否在电视上一起玩", "评测"),
    (7.3, "jd", "另找新机参照价，不在二手卖家的信息里打转", "比价"),
    (10.8, "calc", "用自设报价估一个含卡带和交通的总额", "预算"),
    (13.6, "note", "写下室友共用的预算上限和缺件问题", "草稿"),
    (16.9, "reader", "看到手柄漂移这个词，读一次二手验机经验", "验机"),
    (21.0, "dict", "暂时离开阅读，查 drift 的含义", "查词"),
    (23.2, "reader", "回到刚才的阅读，找能现场试的操作", "续读"),
    (26.0, "web", "核对不同机型是否支持电视模式", "查证"),
    (29.1, "used", "用刚查到的条件重新检查商品，换一件对照", "筛选"),
    (32.4, "calc", "加入一个可能需要更换手柄的备选金额", "重算"),
    (35.1, "music", "先不做购买决定，搜游戏音乐，歇一会儿", "休息"),
    (40.0, "map", "假设周末面交，先看一个公共地铁站是否好找", "面交"),
    (43.5, "weather", "犹豫室外见面是否方便，去看天气界面", "天气"),
    (45.4, "map", "回到地点方案，考虑有室内等候位置的出口", "续查"),
    (47.7, "calendar", "翻看周末日期，不建约会，尚未决定购买", "日期"),
    (49.5, "clock", "独立的短暂分心，看一下时间", "看钟"),
    (50.8, "video", "这次只是想看游戏音乐视频，并非继续查机器", "消遣"),
    (54.3, "jd", "单独查手柄配件，以免低价裸机反而更贵", "配件"),
    (57.2, "calc", "最后算两个人分摊的金额", "分摊"),
    (60.2, "used", "回看候选，暂缓购买，不联系卖家", "暂缓"),
    (63.0, "note", "留下最终结论和等室友确认的两项条件", "收尾"),
    (66.3, "end", "结束实验，不执行资源调度", "结束"),
]

def current_ids(app):
    return [(n["ID"],n["Type"]) for n in check(app)["controls"] or []]


def evidence(app):
    try:
        s=check(app)
        # Do not archive free-form control IDs. Counts and selected, expected
        # structural landmarks suffice for operator verification.
        markers=("tv_price","detail_bottom_bar","search_tab_0","PlayVideoComponent_page_0",
                 "search.bar.input.key","fixedReactionBar","tab_bar","createNote","noteContent",
                 "ScrollableArea","keypad","pegasus-inline-grid")
        ids={n["ID"] for n in s["controls"] or []}
        append("screen",app=app,path=s["path"],markers=sorted(ids.intersection(markers)),
               controls=len(s["controls"] or []),editors=[typ for typ in ("TextInput","TextArea","RichEditor")
                       if any(n["Type"]==typ for n in s["controls"] or [])])
    except (ValueError,KeyError): append("screen_unconfirmed",app=app)


def look(app, direction):
    perform(app,"scroll",direction)


def search(app, query, pattern):
    ids=current_ids(app)
    def named_field(pairs):
        return any(t in ("TextInput","TextArea","SearchField","Search") and "search" in i.lower() for i,t in pairs)
    if not named_field(ids):
        if not perform(app,"tap",pattern):return
        time.sleep(2)
        ids=current_ids(app)
        if not named_field(ids) and not any(t=="TextInput" and not i for i,t in ids):
            append("skip",app=app,action="search",error="no verified search input");return
    if not perform(app,"input",query):return
    time.sleep(1)
    perform(app,"key","2054")


def public_page(url):
    perform("web","url",url,reason="打开公开产品资料")


def calculate(expr):
    # Study fixture only, amounts are fictional. Resolve keys from this phone.
    keymap=json.loads((LOCAL/"calc-keys.json").read_text(encoding="utf-8"))
    if any(k not in keymap for k in expr):return
    for ch in expr:
        if not perform("calc","tap",re.escape(keymap[ch])):break
        time.sleep(.22)


SEARCH = r"(?i).*(?:search_bar|searchBar|search_box|searchBox|search_input|searchInput|search_layout|searchLayout|search_container|searchContainer|home_search|searchView|searchEntry|search_text|searchText|search_icon|searchIcon).*"
def native(app, query):
    search(app,query,SEARCH)


def memo(final):
    a="note"
    ids=current_ids(a)
    if any(i=="createNote" for i,_ in ids):
        if not perform(a,"tap","createNote"):return
        time.sleep(2)
        (LOCAL/"draft-created").write_text("experiment-only",encoding="utf-8")
    elif not (LOCAL/"draft-created").exists():
        return
    ids=current_ids(a)
    # Type only into an explicitly created draft with an actual editor.
    pat=next((re.escape(i) if i else "@"+t for i,t in ids if t in ("RichEditor","TextArea")),None)
    if pat and perform(a,"tap",pat):
        text=("实验草稿：客厅游戏夜。两人上限1200。先核对底座、双手柄和卡带；不着急下单。"
              if not final else " 结论：先借一套试一晚。若再买，现场验摇杆和电视输出；问室友已有哪盘游戏。")
        perform(a,"input",text,reason="写入本次新建的实验笔记")


def actions(tag,app):
    # Offsets in seconds, deliberately allow time for reading and playback.
    if tag in ("比价","配件"):
        q="Nintendo Switch OLED 国行" if tag=="比价" else "Switch Joy-Con 手柄"
        return [(8,lambda:native(app,q)),(37,lambda:look(app,"short")),(81,lambda:look(app,"up")),
                (123,lambda:look(app,"down"))]
    if tag in ("预算","重算","分摊"):
        expr={"预算":"C980+135+24=","重算":"C980+135+24+160=","分摊":"C1139/2="}[tag]
        return [(14,lambda:calculate(expr))]
    if tag in ("草稿","收尾"):return [(12,lambda:memo(tag=="收尾"))]
    if tag=="验机":return [(9,lambda:native(app,"Switch 二手 手柄 漂移 验机")),
                           (35,lambda:look(app,"short")),(69,lambda:look(app,"up")),(143,lambda:look(app,"short"))]
    if tag=="查词":return [(12,lambda:native(app,"drift")),(63,lambda:look(app,"short"))]
    if tag in ("续读","续查"):return [(18,lambda:look(app,"short")),(68,lambda:look(app,"down"))]
    if tag=="查证":return [(4,lambda:public_page("https://www.nintendo.com/us/gaming-systems/switch/compare/")),
                          (40,lambda:look(app,"short")),(95,lambda:look(app,"up"))]
    if tag in ("筛选","暂缓"):
        return [(16,lambda:look(app,"short")),(45,lambda:perform(app,"key","Back") if
                 any(i=="detail_bottom_bar" for i,t in current_ids(app)) else None),
                (62,lambda:look(app,"up")),(90,lambda:perform(app,"tap",r"dx_feedback_card_\d+",1)),
                (127,lambda:look(app,"short"))]
    if tag=="休息":return [(12,lambda:native(app,"Mario Kart 8 soundtrack")),(58,lambda:look(app,"short")),(178,lambda:look(app,"up"))]
    if tag=="面交":return [(9,lambda:native(app,"武汉 江汉路地铁站")),(84,lambda:look(app,"short"))]
    if tag=="天气":return [(21,lambda:look(app,"up")),(69,lambda:look(app,"down"))]
    if tag=="消遣":return [(9,lambda:perform(app,"key","Back") if any(i.startswith("PlayVideoComponent") for i,t in current_ids(app)) else None),
                          (42,lambda:look(app,"up")),(87,lambda:look(app,"short"))]
    return []


def main():
    start=dt.datetime.fromisoformat((LOCAL/"start.utc").read_text(encoding="utf-8").strip()).timestamp()
    def until(t):
        wait=start+t-time.time()
        if wait>0:time.sleep(wait)
    for i,(minute,app,intent,tag) in enumerate(PLAN[2:],2):
        if app!="end" and time.time()>=start+60*PLAN[i+1][0]:continue
        elapsed=time.time()-start
        until(60*minute)
        if elapsed<=60*minute+3:
            append("chapter",app=app,intent=intent,tag=tag,minute=minute)
        if app=="end":break
        if elapsed<=60*minute+3:perform(app,"open",reason=intent)
        for offset,fn in actions(tag,app):
            if elapsed>minute*60+offset+3:continue
            until(minute*60+offset)
            try:fn()
            except (ValueError,IndexError,KeyError,OSError) as exc:append("skip",app=app,error=str(exc)[:100])
            time.sleep(1);evidence(app)
        until((PLAN[i+1][0]*60)-6);evidence(app)

if __name__=="__main__":main()
