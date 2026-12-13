import json
from pathlib import Path
import unittest
from unittest.mock import patch

from src.agents.resources import decide_resources
from src.revisits import learn, matching


class BehaviorWorkflow(unittest.TestCase):
    def setUp(self):
        self.train = json.loads(Path(__file__).with_name("sessions.json").read_text(encoding="utf8"))
        with patch("src.revisits.select_rules", side_effect=lambda candidates: candidates):
            self.rules = learn(self.train, 45)

    def observation(self, page):
        return {"event": {"type": "app_changed"}, "trajectory": [{"bundle": "demo.calc"}],
                "current": {"bundle": "demo.notes", "page": {"path": page}}}

    def test_same_app_different_destination_pages(self):
        listing, = matching(self.rules, self.observation("NotesList"))
        editor, = matching(self.rules, self.observation("Editor"))
        self.assertEqual(listing["direction"], "INCREASE")
        self.assertEqual(editor["direction"], "DECREASE")
        self.assertEqual(listing["matched"], {"returns": 2, "no_return_in_window": 0, "incomplete": 0})
        self.assertEqual(editor["matched"]["no_return_in_window"], 2)
        p = self.observation("Editor")
        p["current"].pop("page")
        self.assertFalse(any("to_page" in r for r in matching(self.rules, p)))
        p["event"]["type"] = "page_changed"
        self.assertEqual(matching(self.rules, p), [])

    def test_no_cross_gap_or_nonchronological_sessions(self):
        with patch("src.revisits.select_rules", side_effect=lambda c: c):
            self.assertEqual(learn([[event] for day in self.train for event in day], 45), [])
        with self.assertRaises(ValueError):
            learn(list(reversed(self.train)), 45)

    def test_veto_limited_to_requested_target_and_complete_negative_history(self):
        rule, = matching(self.rules, self.observation("Editor"))
        target = rule["target"]
        kwargs = dict(foreground="demo.other", installed=[target], recently_visible=[target])
        with patch("src.agents.resources.invoke_llm", return_value={"action": "retain", "target": target, "reason": "test"}):
            def action(r):
                return decide_resources({}, observation={"revisit_evidence": [r]}, **kwargs)["action"]
            self.assertEqual(action(rule), "none")
            self.assertEqual(action(rule | {"matched": rule["matched"] | {"incomplete": 1}}), "retain")
            self.assertEqual(action(rule | {"target": "demo.unrelated"}), "retain")
