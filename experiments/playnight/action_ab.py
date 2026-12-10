"""Paired open-loop replay: frozen request context, fresh scene + resource calls in both arms."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import random
from time import monotonic
from unittest.mock import patch

from src.agents.scene import understand_scene
from src.agents.resources import decide_resources
from src.action_sequence import action_sequence
from .evaluate import parse
from .full_replay import lines, append

FOCUS = (17,18,57,58)
ARMS = ("pages","actions")


def archive_inputs(folder):
    by_visit = {}
    for f in sorted(folder.glob("*.jsonl")):
        for rec in lines(f):
            if rec["event"] != "request" or rec["agent"] not in ("scene","resources"):
                continue
            payload = rec["payload"]
            system,user = payload["messages"]
            u = json.loads(user["content"])
            vid = u["observation"]["current"]["visit_id"]
            calls = by_visit.setdefault(vid,{})
            if rec["agent"] in calls or payload["model"] != os.environ["DEEPSEEK_API_MODEL"]:
                raise ValueError("duplicate reference request or model mismatch")
            calls[rec["agent"]] = (system["content"],u)
    return by_visit


def generate(row, calls, arm):
    obs = dict(calls["scene"][1]["observation"])
    if arm=="actions":
        obs["observed_action_sequence"]=action_sequence(obs)
    scene = understand_scene({"observation":obs})
    p = row["payload"]
    action = decide_resources(scene,foreground=p["current"]["bundle"],observation=obs,
                              installed=p["installed"],recently_visible=p["recently_visible"],memory=p["memory"],
                              last_decision=calls["resources"][1].get("last_decision"))
    return dict(scene=scene,**action)


def verify(row, calls):
    # Ensure the page arm reproduces both archived prompts and every input value.
    for key in ("event","trajectory","current"):
        assert row["payload"][key] == calls["scene"][1]["observation"][key]
    with patch("src.agents.scene.invoke_llm",return_value=calls["resources"][1]["scene"]) as s, \
            patch("src.agents.resources.invoke_llm",return_value={"action":"none","target":"","reason":"verify"}) as r:
        generate(row,calls,"pages")
        assert s.call_args.args == calls["scene"] and r.call_args.args == calls["resources"]


def run(trial, prior, output):
    rows,_,_=parse((trial/"actual.log").read_text(encoding="utf-8"))
    ref=archive_inputs(prior/"calls")
    assert len(rows)==len(ref)==62
    indexed = {r["id"]:r for r in rows}
    for r in rows:
        verify(r,ref[r["visit"]])
    # Predeclare: replicate zero covers all requests; four extra replicates cover the named four.
    jobs=[(i,rep,arm) for i in indexed for rep in range(5 if i in FOCUS else 1) for arm in ARMS]
    random.Random(12517).shuffle(jobs)
    output.mkdir(exist_ok=True,parents=True)
    fingerprint=hashlib.sha256()
    for f in (trial/"actual.log",*sorted((prior/"calls").glob("*.jsonl")),Path(__file__),
              Path(__file__).resolve().parents[2] / "src/action_sequence.py"):
        fingerprint.update(f.read_bytes())
    manifest={"input_and_code_sha256":fingerprint.hexdigest(),"model":os.environ["DEEPSEEK_API_MODEL"],
              "focus":list(FOCUS),"pairs":len(jobs)//2,"focus_replicates":5}
    meta=output/"manifest.json"
    if meta.exists() and json.loads(meta.read_text(encoding="utf-8"))!=manifest:
        raise ValueError("output belongs to a different experiment")
    meta.write_text(json.dumps(manifest,indent=2),encoding="utf-8")
    os.environ["LLM_ARCHIVE_DIR"]=str(output/"calls")
    path=output/"paired.jsonl"
    done={(x["id"],x["rep"],x["arm"]) for x in lines(path)} if path.exists() else set()
    def one(job):
        i,rep,arm=job
        row=indexed[i]; t=monotonic()
        reply=generate(row,ref[row["visit"]],arm)
        return dict(id=i,rep=rep,arm=arm,reply=reply,elapsed=monotonic()-t)
    failures=[]
    with ThreadPoolExecutor(max_workers=6) as pool:
        submitted={pool.submit(one,job):job for job in jobs if job not in done}
        for future in as_completed(submitted):
            try:
                record=future.result()
            except Exception as e:
                failures.append((submitted[future],type(e).__name__))
                continue
            append(path,record);done.add(submitted[future])
            if len(done)%20==0: print(f"{len(done)}/{len(jobs)} pipelines",flush=True)
    if failures: raise RuntimeError(failures)
    print(f"{len(done)} complete",flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    for n in ("trial","prior","output"):p.add_argument(n,type=Path)
    a=p.parse_args();run(a.trial,a.prior,a.output)
