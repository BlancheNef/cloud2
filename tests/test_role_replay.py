import unittest
from experiments.playnight.evaluate import outcomes, parse
from experiments.playnight.session import PLAN
from experiments.playnight.interruptions import LOOKUPS


class RoleReplayTest(unittest.TestCase):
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
