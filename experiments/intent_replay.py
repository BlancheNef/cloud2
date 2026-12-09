"""Replay synthetic phone2 visits against the real cloud2 pipeline, without scheduling the phone."""
import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from src.server import handle_predict


CAM, PHO, CAL, CLK, DAY, NOTE = ["com.huawei.hmos." + s for s in
                                  ("camera", "photos", "calculator", "clock", "calendar", "notepad")]
ZHI = "com.zhihu.hmos"
# Synthetic structural clues, not captured private UI or action labels.
PAGES = {
    "lens": (CAM, "Viewfinder", ["shutterButton", "thumbnail"]),
    "preview": (PHO, "PhotoViewer", ["filmStrip", "backButton"]),
    "albums": (PHO, "AlbumList", ["albumGrid", "tabs"]),
    "calc": (CAL, "Calculator", ["keypad", "display"]),
    "clock": (CLK, "Clock", ["clockTabs"]),
    "calendar": (DAY, "Month", ["calendarGrid"]),
    "note": (NOTE, "Editor", ["editor", "toolbar"]),
    "feed": (ZHI, "pages/Index", ["tab_bar"]),
    "article": (ZHI, "pages/Index", ["fixedReactionBar"]),
}


def session(start, entries):
    rows = []
    for key, seconds in entries:
        bundle, path, ids = PAGES[key]
        container = "/NavDestination" if key in ("article", "preview", "note") else "/NavBar"
        rows.append((start, seconds, bundle, {"path": path, "containers": [container], "visible_control_ids": ids}))
        start += seconds
    return rows


def corpus():
    # Six separate sessions. Never count an overnight gap as observed background time.
    days = []
    for d in range(6):
        routine = [("calendar", 60), ("lens", 45), ("preview", 12+d), ("lens", 35),
                   ("note", 95), ("feed", 24), ("article", 65), ("calc", 15+d),
                   ("article", 70), ("clock", 85), ("calendar", 45), ("calc", 62),
                   ("note", 90), ("lens", 30), ("albums", 50), ("calendar", 76)]
        if d % 2:
            routine[0] = ("clock", 54)
            routine[11] = ("clock", 65)
        days.append(session(1770000000 + d*86400, routine))
    # Unseen ordering, mixed continuations and a misleading recency cue.
    test = session(1770000000 + 6*86400, [
        ("clock", 50), ("calendar", 45), ("lens", 26), ("preview", 14), ("lens", 35),
        ("note", 80), ("feed", 24), ("article", 88), ("calc", 18), ("article", 65),
        ("feed", 30), ("calendar", 75), ("calc", 64), ("clock", 80), ("lens", 28),
        ("albums", 70), ("calendar", 55), ("note", 75)])
    return days, test


def episodes(rows):
    return [{"From": a[2], "Page": a[3]["path"], "To": b[2], "ToPage": b[3]["path"], "At": b[0]}
            for a, b in zip(rows, rows[1:]) if a[2] != b[2]]


def payload(rows, i):
    def kind(j):
        return ("observation_started" if j == 0 else
                "app_changed" if rows[j][2] != rows[j-1][2] else "page_changed")

    def loc(j):
        return {"visit_id": j+1, "bundle": rows[j][2], "page": rows[j][3]}

    history = [loc(j) | {"observed_duration_ms": rows[j][1]*1000, "entered_by": kind(j),
                         "left_by": kind(j+1), "activity": {"list_moved_frames": 2 if rows[j][2] == ZHI else 0,
                                                            "items_changed_frames": 0}}
               for j in range(max(0, i-12), i)]
    recent = list(dict.fromkeys(row[2] for row in reversed(rows[:i+1])))[::-1]
    return {"schema_version": 2, "event": {"type": kind(i), "from_visit_id": i, "to_visit_id": i+1},
            "current": loc(i), "trajectory": history, "recently_visible": recent,
            "installed": sorted({p[0] for p in PAGES.values()}),
            "memory": {"total_mib": 11438, "available_mib": 2200, "available_pct": 19.2}}


# Choose evaluation points before running any model calls. Index names stay out of requests.
CASES = {3: "拍摄后查看单张照片", 5: "离开拍摄进入笔记编辑页", 7: "从信息流进入正文",
         8: "阅读中切到计算器", 10: "正文返回信息流", 12: "日历后打开计算器", 15: "离开相机浏览相册列表"}


def challenge():
    # Include a real exception to the learned routine and a missing page.
    rows = session(1770000000 + 7*86400, [
        ("note", 55), ("lens", 20), ("albums", 62), ("clock", 70), ("feed", 30),
        ("article", 60), ("calc", 17), ("article", 75), ("lens", 32), ("preview", 63),
        ("calendar", 44), ("lens", 20), ("preview", 13), ("lens", 41), ("note", 58)])
    t, d, b, _ = rows[12]
    rows[12] = (t, d, b, {})
    return rows, {2: "相册网格", 6: "阅读后使用计算器", 9: "打破单张照片的重访规律", 12: "图库缺少页面结构"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--rules", type=Path)
    parser.add_argument("--challenge", action="store_true")
    parser.add_argument("--learn", action="store_true", help="write rules from training sessions only")
    args = parser.parse_args()
    days, heldout = corpus()
    if args.learn:
        from src.revisits import learn
        rules = learn([episodes(s) for s in days], 45)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(rules, indent=2)+"\n", encoding="utf-8")
        return
    heldout, cases = challenge() if args.challenge else (heldout, CASES)
    rules = json.loads(args.rules.read_text(encoding="utf-8")) if args.rules else None

    def run(i):
        p = payload(heldout, i)
        if rules is not None:
            p["behavior_rules"] = rules
        start = time.monotonic()
        result = handle_predict(p)
        return {"visit_id": i+1, "scenario": cases[i], "next_observed": heldout[i+1][2],
                "dwell_seconds": heldout[i][1], "elapsed_s": round(time.monotonic()-start, 2),
                "result": result}

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, cases))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(results, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")


if __name__ == "__main__":
    main()
