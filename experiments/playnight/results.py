"""Publish checkpoint scores without copying requests, responses or device identifiers."""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from statistics import median

from .evaluate import outcomes, parse
from .operator import APPS
from .replay import checkpoints
from .trajectory import NAMES


def load(path):
    return {row["id"]: row for row in json.loads(path.read_text(encoding="utf-8"))}


def report(directory, output, epoch, duration):
    start = epoch % 86400
    end = start + duration
    raw = (directory / "actual.log").read_text(encoding="utf-8")
    rows, switches, _ = parse(raw)
    rows = [r for r in rows if start <= r["at"] < end]
    switches = [(t, app) for t, app in switches if start <= t < end]
    names = {data[0]: NAMES[k] for k, data in APPS.items()}
    candidate = load(directory / "heldout.json")
    repeat = load(directory / "heldout-repeat.json")
    grades = load(directory / "heldout-grades.json")
    sample = sorted(checkpoints(rows, start, 40, duration / 60), key=lambda r: r["at"])
    counts = {k: Counter() for k in ("live", "candidate", "repeat")}
    def name(bundle):
        return names.get(bundle, "其他") if bundle else "—"
    with output.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["请求号","实验分钟","前台","事件","角色目的",
                    "线上目标","候选目标","原版重跑目标","线上判定","候选判定","重跑判定",
                    "线上语义分","候选语义分","线上过度推断","候选过度推断"])
        for row in sample:
            i = row["id"]
            variants = (row["reply"], candidate[i]["replay"], repeat[i]["replay"])
            verdicts = []
            for k, response in zip(counts, variants):
                # Identical arrival times so a slower replay does not buy a later window.
                score = outcomes([{**row, "reply":response}], switches, end)[0]["verdict"]
                counts[k][score] += 1
                verdicts.append(score)
            g = grades[i]
            w.writerow([i,round((row["at"] - start) / 60, 2),name(row["payload"]["current"]["bundle"]),
                        row["payload"]["event"]["type"],g["intent"],*(name(r["target"]) for r in variants),
                        *verdicts,g["original"]["goal"],g["replay"]["goal"],
                        int(g["original"]["overclaim"]),int(g["replay"]["overclaim"])])
    scored = [grades[r["id"]] for r in sample]
    complete = [r for r in rows if "reply" in r and "payload" in r]
    traces = [json.loads(line) for line in (directory / "timings.jsonl").read_text(encoding="utf-8").splitlines() if line]
    matched = [x["startup_ms"] for x in traces if x.get("event")=="startup"]
    return {
        "requests":len(rows), "replies":len(complete), "switches":len(switches),
        "role_apps":len({a for _,a in switches if a in names}),
        "median_predict_seconds":median(r["elapsed"] for r in complete) if complete else None,
        "holdout":len(sample), "windows":counts,
        "semantics":{k:{"points":sum(g[k]["goal"] for g in scored),
                       "overclaims":sum(g[k]["overclaim"] for g in scored)} for k in ("original","replay")},
        "trace_events":Counter(x["event"] for x in traces),
        "median_matched_startup_ms":median(matched) if matched else None,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("directory", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--start", type=int, required=True)
    p.add_argument("--duration", type=int, required=True)
    a = p.parse_args()
    print(json.dumps(report(a.directory, a.output, a.start, a.duration), ensure_ascii=False, indent=2))
