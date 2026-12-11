"""Replay dated real phone requests through Go feedback tracking and local HTTP."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
from threading import Thread
from src.server import PredictHandler, ThreadingHTTPServer
from .evaluate import parse, seconds, SWITCH


def run(log, phone, output):
    raw=log.read_text(encoding="utf-8")
    rows,_,_=parse(raw)
    events=[]
    for line in raw.splitlines():
        if m:=SWITCH.match(line):
            events.append(dict(at=round(seconds(m[1])*1000),bundle=m[3]))
        elif m:=re.match(r"^([\d:.]+) sample_error ",line):
            events.append(dict(at=round(seconds(m[1])*1000),gap=True))
    output=output.resolve()
    output.mkdir(parents=True,exist_ok=False)
    with (output/"inputs.jsonl").open("x",encoding="utf-8") as f:
        cursor=0
        for r in rows:
            at=round(r["at"]*1000)
            end=cursor
            while end<len(events) and events[end]["at"]<=at:
                end+=1
            req=r["payload"].copy()
            for key in ("prediction_feedback","last_decision"):
                req.pop(key,None)
            f.write(json.dumps(dict(id=r["id"],at=at,request=req,events=events[cursor:end]),ensure_ascii=False)+"\n")
            cursor=end
    os.environ.update(CLOUD2_TASK_CONTEXT="1",CLOUD2_ACTION_SEQUENCE="1",LLM_ARCHIVE_DIR=str(output/"calls"))
    with ThreadingHTTPServer(("127.0.0.1",0),PredictHandler) as server:
        worker=Thread(target=server.serve_forever,daemon=True);worker.start()
        try:
            subprocess.run(["go","test","./src","-run","^TestReplayFeedbackHTTP$","-count=1","-timeout","30m"],
                cwd=phone,check=True,env=dict(os.environ,PHONE2_FEEDBACK_REPLAY_DIR=str(output),
                    PHONE2_PREDICT_URL=f"http://127.0.0.1:{server.server_port}/predict"))
        finally:
            server.shutdown();worker.join()


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("log","phone","output"):
        p.add_argument(key,type=Path)
    a=p.parse_args();run(a.log,a.phone,a.output)
