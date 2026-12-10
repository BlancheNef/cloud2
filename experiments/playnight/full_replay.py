"""Replay the playnight session using the current online handler and the recorded device timeline."""
import argparse
import json
import os
from pathlib import Path
import random
import time
from concurrent.futures import ThreadPoolExecutor

from src.invoke_llm import invoke_llm
from src.server import handle_predict
from .evaluate import parse
from .judge import RUBRIC, label


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def append(path, record):
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
        f.flush()


def last_available(rows, completed, at):
    # The phone remembers the highest visit id whose result has arrived.
    eligible = [r for r in rows if r["id"] in completed and r["at"] + r["elapsed"] <= at]
    if not eligible:
        return None
    row = max(eligible, key=lambda r: r["visit"])
    res = completed[row["id"]]["reply"]
    return dict(for_visit_id=row["visit"], action=res["action"], target=res["target"],
                execution_status="not_executed")


def reference(row, start):
    # These fallback routes were observed on the phone. The planned chapter alone
    # gives the wrong label when a system prompt or link interrupts the script.
    corrected = {35:"查面交地点时公共地点链接转到了浏览器",
                 41:"天气应用被首次使用提示挡住，改用浏览器查看天气",
                 59:None, 60:"闲鱼被权限界面挡住，回到京东复核配件，不作购买决定"}
    return corrected[row["id"]] if row["id"] in corrected else label(row, start)


def compare_scene(row, result, earlier, start):
    truth = reference(row, start)
    if not truth:
        return {"id": row["id"], "role": None}
    names = ["original", "latest"]
    random.Random(row["id"] + 1847).shuffle(names)
    scenes = {"original":row["reply"]["scene"], "latest":result["reply"]["scene"]}
    p = row["payload"]
    req = dict(role_intent=truth, current=p["current"], trajectory=p["trajectory"],
               A=scenes[names[0]], B=scenes[names[1]])
    if earlier:
        req["earlier_visits"] = earlier
    grade = invoke_llm(RUBRIC, req, agent="offline_full_judge")
    out = {"id":row["id"], "role":truth, "note":grade.get("note", "")}
    for key, name in zip("AB", names):
        g = grade[key]
        if type(g["goal"]) is not int or g["goal"] not in (0,1,2) or type(g["overclaim"]) is not bool:
            raise ValueError("invalid grade")
        out[name] = g
    return out


def run(trial, context, output, start):
    os.environ["CLOUD2_TASK_CONTEXT"] = "1"
    output.mkdir(parents=True, exist_ok=True)
    os.environ["LLM_ARCHIVE_DIR"] = str(output / "calls")
    rows, _, _ = parse((trial/"actual.log").read_text(encoding="utf-8"))
    contexts = lines(context/"earlier.jsonl")
    assert lines(context/"requests.jsonl") == [r["payload"] for r in rows]
    assert len(contexts) == len(rows) and all("reply" in r for r in rows)
    path = output/"results.jsonl"
    cached = lines(path) if path.exists() else []
    assert [r["id"] for r in cached] == [r["id"] for r in rows[:len(cached)]]
    completed = {r["id"]:r for r in cached}
    old = {r["id"]:r for r in rows}
    gradepath = output/"grades.jsonl"
    graded = {r["id"] for r in lines(gradepath)} if gradepath.exists() else set()
    futures = []
    with ThreadPoolExecutor(max_workers=2) as review:
        for r, earlier in zip(rows, contexts):
            i = r["id"]
            if i not in completed:
                p = dict(r["payload"])
                # Cross-check the virtual clock against exactly what the old client saw.
                assert last_available(rows, {k:old[k] for k in completed}, r["at"]) == p.pop("last_decision", None)
                last = last_available(rows, completed, r["at"])
                if last:
                    p["last_decision"] = last
                if earlier:
                    p["earlier_visits"] = earlier
                t = time.monotonic()
                reply = handle_predict(p)
                completed[i] = dict(id=i, visit=r["visit"], last_decision=last, reply=reply,
                                    elapsed=time.monotonic()-t, earlier_count=len(earlier or []))
                append(path, completed[i])
                print(f"request {i}/{len(rows)}", flush=True)
            if i not in graded:
                futures.append(review.submit(compare_scene, r, completed[i], earlier, start))
            for f in futures[:]:
                if f.done():
                    append(gradepath, f.result())
                    futures.remove(f)
        for f in futures:
            append(gradepath, f.result())


if __name__ == "__main__":
    p=argparse.ArgumentParser()
    for name in ("trial","context","output"):
        p.add_argument(name,type=Path)
    p.add_argument("--start",type=int,required=True,help="phone start time as a Unix timestamp")
    a=p.parse_args()
    run(a.trial,a.context,a.output,a.start % 86400)
