"""Short lookups inside longer chapters. Keep both quick returns and long absences."""
import datetime as dt
import time
from .operator import LOCAL, append, check, perform

LOOKUPS = [
    # First was performed manually before this schedule was added.
    (11.74,"calc","jd",23,"看商品页确认套装后回到原来的计算"),
    (20.10,"reader","clock",19,"看一眼时间，回到验机阅读"),
    (31.50,"used","calc",28,"暂时回计算器核对预估成本，再回二手详情"),
    (42.02,"map","clock",18,"查面交地点时短暂看时间，再看地图"),
    (53.26,"video","music",20,"游戏配乐让人想起刚才的歌，短查后回视频"),
    (58.48,"calc","note",24,"分摊时回看草稿里的预算上限，再回计算器"),
]


def main():
    start=dt.datetime.fromisoformat((LOCAL/"start.utc").read_text().strip()).timestamp()
    for minute,src,dest,hold,reason in LOOKUPS[1:]:
        at=start+minute*60
        if at<time.time():continue
        time.sleep(max(0,at-time.time()))
        try:check(src)
        except (ValueError,KeyError):
            append("lookup_skipped",app=src,minute=minute);continue
        append("lookup",app=dest,back=src,intent=reason,minute=minute)
        if perform(dest,"open",reason=reason):
            time.sleep(hold)
            perform(src,"open",reason="结束临时查看，回到原任务")


if __name__=="__main__":main()
