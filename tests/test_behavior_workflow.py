import unittest
from unittest.mock import patch

from experiments.intent_replay import corpus, episodes, payload, challenge
from experiments.device_trial import prepare
from src.agents.resources import decide_resources
from src.revisits import learn, matching
from src.server import validate_observation


class BehaviorWorkflow(unittest.TestCase):
    def setUp(self):
        days, self.rows = corpus()
        self.train = [episodes(d) for d in days]
        choose = lambda candidates: candidates
        with patch("src.revisits.select_rules", side_effect=choose):
            self.rules = learn(self.train, 45)

    def evidence(self, i):
        p = payload(self.rows, i)
        return matching(self.rules, p)

    def test_same_app_different_destination_pages(self):
        single, album = self.evidence(3), self.evidence(15)
        self.assertEqual([r["direction"] for r in single], ["INCREASE"])
        self.assertEqual([r["direction"] for r in album], ["DECREASE"])
        self.assertEqual(single[0]["matched"], {"returns": 6, "no_return_in_window": 0, "incomplete": 0})
        self.assertEqual(album[0]["matched"]["no_return_in_window"], 6)
        self.assertEqual(self.evidence(10), [])  # app-internal navigation
        p = payload(self.rows, 15)
        p["current"].pop("page")
        self.assertFalse(any("to_page" in r for r in matching(self.rules, p)))

    def test_no_cross_gap_or_future_outcomes(self):
        with patch("src.revisits.select_rules", side_effect=lambda c: c):
            self.assertEqual(learn([[event] for day in self.train for event in day], 45), [])
        for rows in (self.rows, challenge()[0]):
            for i in range(1, len(rows)):
                p = payload(rows, i)
                validate_observation(p)
                self.assertTrue(all(v["visit_id"] < p["current"]["visit_id"] for v in p["trajectory"]))
                self.assertNotIn("observed_duration_ms", p["current"])
                self.assertEqual(p, payload(rows[:i+1], i))
        with self.assertRaises(ValueError):
            learn(list(reversed(self.train)), 45)

    def test_veto_limited_to_requested_target_and_complete_negative_history(self):
        rule, = self.evidence(15)
        target = rule["target"]
        kwargs = dict(foreground="demo.other", installed=[target], recently_visible=[target])
        with patch("src.agents.resources.invoke_llm", return_value={"action": "retain", "target": target, "reason": "test"}):
            def action(r):
                return decide_resources({}, observation={"revisit_evidence": [r]}, **kwargs)["action"]
            self.assertEqual(action(rule), "none")
            self.assertEqual(action(rule | {"matched": rule["matched"] | {"incomplete": 1}}), "retain")
            self.assertEqual(action(rule | {"target": "demo.unrelated"}), "retain")

    def test_device_fixture_allows_in_app_pages_and_excludes_unplanned_apps(self):
        # The phone saw both feed and article during a single scripted app stay.
        ids = [5, 6, 8, 9, 11, 12]
        observed = [payload(self.rows, i) for i in ids]
        plan = [{"at": self.rows[i][0], "bundle": self.rows[i][2]} for i in ids]
        fixture = prepare(plan, observed, 3)
        self.assertEqual(len(fixture["cases"]), 2)
        self.assertEqual(fixture["sessions"][0][-1]["Page"], self.rows[7][3]["path"])
        self.assertEqual(set(fixture["cases"][0]["payload"]["installed"]), {s["bundle"] for s in plan})
        with self.assertRaises(ValueError):
            prepare(plan[:2]+plan[3:], observed[:2]+observed[3:], 2)
