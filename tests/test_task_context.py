import unittest
from src.task_context import summarize_prefix


class TaskContextTest(unittest.TestCase):
    def test_repeated_app_gap_and_unknown_current_duration(self):
        def visit(i,b,ms):
            return dict(visit_id=i,bundle=b,observed_duration_ms=ms)
        ctx = summarize_prefix({"trajectory":[visit(2,"cropped",999999),visit(4,"a",7000),
                              visit(5,"b",2000),visit(6,"a",9000),visit(7,"a",3000)],
                              "current":{"visit_id":8,"bundle":"c"}})
        self.assertEqual([r["bundle"] for r in ctx["app_stays"]], ["a","b","a","c"])
        self.assertEqual(ctx["observed_seconds_since_last_exit"], {"a":0, "b":12})
        self.assertEqual(ctx["app_stays"][-1]["observed_ms"],0)
