"""Prepare only an explicitly scripted session from phone2 logs and replay it over HTTP."""
import argparse
import json
import subprocess
from pathlib import Path
from urllib.request import Request, urlopen


def prepare(plan, log_rows, split):
    apps = {r["bundle"] for r in plan}
    if not 1 < split < len(plan)-1:
        raise ValueError("invalid train/test split")
    end = len(plan)
    actual = log_rows[-end:]
    if [r["current"]["bundle"] for r in actual] != [r["bundle"] for r in plan]:
        raise ValueError("the observed visits must match the whole controlled sequence in order")
    for a, b in zip(actual, actual[1:]):
        first = a["current"]["visit_id"]
        between = [v for v in b["trajectory"] if v["visit_id"] >= first]
        if ([v["visit_id"] for v in between] != list(range(first, b["current"]["visit_id"])) or
                any(v["bundle"] != a["current"]["bundle"] for v in between)):
            raise ValueError("an intervening application or a missing visit was observed")
    train = [[]]
    for i in range(1, split):
        if plan[i].get("new_session"):
            train.append([])
            continue
        a, b = actual[i]["trajectory"][-1], actual[i]["current"]
        train[-1].append({"At": plan[i]["at"], "From": a["bundle"], "To": b["bundle"],
                      "Page": a.get("page", {}).get("path", ""), "ToPage": b.get("page", {}).get("path", "")})
    cases = []
    for i in range(split, end-1):
        r = actual[i]
        p = {key: r[key] for key in ("schema_version", "event", "trajectory", "current", "memory")}
        p["trajectory"] = [v for v in r["trajectory"] if v["visit_id"] >= actual[0]["current"]["visit_id"]]
        assert all(v["bundle"] in apps for v in p["trajectory"])
        p["installed"] = sorted(apps)
        p["recently_visible"] = list(dict.fromkeys(row["bundle"] for row in reversed(plan[:i+1])))[::-1]
        cases.append({"payload": p, "next_observed": plan[i+1]["bundle"]})
    return {"sessions": train, "cases": cases}


def post(url, data):
    req = Request(url, data=json.dumps(data).encode(), headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=75) as response:
        return json.load(response)


def main():
    cli = argparse.ArgumentParser()
    sub = cli.add_subparsers(dest="command", required=True)
    make = sub.add_parser("prepare")
    make.add_argument("plan", type=Path)
    make.add_argument("split", type=int)
    make.add_argument("out", type=Path)
    run = sub.add_parser("score")
    run.add_argument("fixture", type=Path)
    run.add_argument("old")
    run.add_argument("new")
    run.add_argument("out", type=Path)
    args = cli.parse_args()
    if args.command == "prepare":
        plan = json.loads(args.plan.read_text(encoding="utf-8"))
        # Limit retrieval to the final N request lines; never save the original watch log.
        log = subprocess.check_output(["hdc", "shell",
            f"""grep '^{{"schema_version":2,"event":{{"type":"app_changed"' /data/local/tmp/phone2/watch.log | tail -n {len(plan)}"""])
        data = prepare(plan, [json.loads(line) for line in log.splitlines() if line.strip()], args.split)
    else:
        trial = json.loads(args.fixture.read_text(encoding="utf-8"))
        rules = post(args.new+"/behavior", {"sessions": trial["sessions"], "revisit_window_seconds": 45})["rules"]
        data = {"rules": rules, "cases": []}
        for case in trial["cases"]:
            row = {"next_observed": case["next_observed"], "visit_id": case["payload"]["current"]["visit_id"]}
            for label, base, history in [("old", args.old, {}), ("new", args.new, {}),
                                         ("new_with_rules", args.new, {"behavior_rules": rules})]:
                row[label] = post(base+"/predict", dict(case["payload"], **history))
            data["cases"].append(row)
    args.out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
