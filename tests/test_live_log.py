import unittest

from experiments.playnight.evaluate import parse


class LiveLogTest(unittest.TestCase):
    def test_earlier_visits_may_precede_version(self):
        log=('09:00:00.000 predict_request id=1 visit=2 trigger=app_changed bundle=test\n'
             '{"earlier_visits":[],"schema_version":2,"current":{"visit_id":2}}\n'
             '09:00:03.000 predict_result id=1 elapsed_ms=3000 {"action":"none","target":""}\n')
        rows,_,_=parse(log)
        self.assertEqual(rows[0]["payload"]["current"]["visit_id"],2)
        self.assertEqual(rows[0]["elapsed"],3)
