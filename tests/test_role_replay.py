import unittest
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from experiments.playnight.evaluate import outcomes, parse
from experiments.playnight.full_replay import last_available, run
from experiments.playnight.session import PLAN
from experiments.playnight.interruptions import LOOKUPS


class RoleReplayTest(unittest.TestCase):
    def test_kill_return_is_a_risk_not_a_hit(self):
        rows = [dict(id=1, visit=3, at=10, elapsed=2, payload={},
                     reply={"action": "kill", "target": "demo.calc"})]
        for at, end, verdict in ((11, 60, "late"), (57, 60, "kill_return_risk"),
                                 (58, 60, "kill_no_return_observed"), (None, 20, "censored")):
            switches = [(at, "demo.calc")] if at else []
            result, = outcomes(rows, switches, end)
            self.assertEqual(result["verdict"], verdict)
            self.assertFalse(result["next_hit"])

    def test_only_already_returned_latest_visit_can_be_read(self):
        rows = [dict(id=1, visit=2, at=0, elapsed=9), dict(id=2,visit=3,at=2,elapsed=3)]
        completed={i:{"reply":{"action":"retain","target":str(i)}} for i in (1,2)}
        self.assertIsNone(last_available(rows,completed,4))
        for t in (5,10):
            self.assertEqual(last_available(rows,completed,t),
                             dict(for_visit_id=3,action="retain",target="2",execution_status="not_executed"))

    def test_closed_loop_replaces_old_decision_and_can_resume(self):
        old = dict(action="none",target="",scene={})
        new = dict(action="retain",target="demo.calc",scene={})
        last_old = dict(for_visit_id=2,action="none",target="",execution_status="not_executed")
        inputs = [{"current":{"visit_id":2}},{"current":{"visit_id":3},"last_decision":last_old}]
        rows=[dict(id=i+1,visit=i+2,at=10*i,elapsed=2,reply=old,payload=p) for i,p in enumerate(inputs)]
        with TemporaryDirectory() as temp, patch.dict(os.environ,{}):
            d=Path(temp)
            (d/"actual.log").write_text("",encoding="utf8")
            (d/"requests.jsonl").write_text("".join(json.dumps(p)+"\n" for p in inputs),encoding="utf8")
            (d/"earlier.jsonl").write_text("null\nnull\n",encoding="utf8")
            with patch("experiments.playnight.full_replay.parse",return_value=(rows,[],12)), \
                    patch("experiments.playnight.full_replay.handle_predict",return_value=new) as predict, \
                    patch("experiments.playnight.full_replay.compare_scene",
                          side_effect=lambda r,*_:{"id":r["id"],"role":None}) as judge:
                run(d,d,d/"out",0)
                self.assertEqual(predict.call_args_list[1].args[0]["last_decision"]["target"],"demo.calc")
                self.assertNotIn("last_decision",predict.call_args_list[0].args[0])
                run(d,d,d/"out",0)
                self.assertEqual((predict.call_count,judge.call_count),(2,2))

    def test_id_join_handles_out_of_order_and_missing_responses(self):
        raw = '''02:00:00.100 predict_request id=1 visit=2 trigger=app_changed bundle=a
{"schema_version":2,"current":{"visit_id":2,"bundle":"a"}}
02:00:01.100 predict_request id=2 visit=3 trigger=app_changed bundle=b
{"schema_version":2,"current":{"visit_id":3,"bundle":"b"}}
02:00:03.300 predict_result id=2 elapsed_ms=2200 {"action":"retain","target":"a"}
02:00:04.100 app_changed from=b to=a
02:00:05.000 predict_result id=1 elapsed_ms=4900 {"action":"retain","target":"a"}
'''
        rows,switches,end=parse(raw)
        self.assertEqual([r["verdict"] for r in outcomes(rows,switches,end)],["late","target_in_window"])
        rows[1]["reply"]["target"]="absent"
        self.assertEqual(outcomes(rows,switches,end)[1]["verdict"],"censored")
        self.assertEqual(outcomes(rows,switches,end+60)[1]["verdict"],"no_target_in_window")

    def test_wall_clock_span_and_roles(self):
        self.assertTrue(60<=PLAN[-1][0]<=90)
        self.assertGreaterEqual(len({app for _,app,*_ in PLAN[:-1]}),10)
        for minute,source,_,hold,_ in LOOKUPS:
            chapter=next(i for i,p in enumerate(PLAN[:-1]) if p[0]<=minute<PLAN[i+1][0])
            self.assertEqual(PLAN[chapter][1],source)
            self.assertLess(minute+hold/60,PLAN[chapter+1][0])
