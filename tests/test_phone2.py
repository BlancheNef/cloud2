"""Contract tests. Only model responses are simulated, including in the Go round trip."""
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from http.server import ThreadingHTTPServer

from experiments.intent_replay import corpus, episodes, payload
from src.server import InvalidRequest, PredictHandler, handle_predict

PHONE = Path(__file__).resolve().parents[2] / "phone2"
SCENE = {"task": "可能在核对先前计算", "alternative": "开始独立任务", "check_next": "是否回到历史页"}
NONE = {"action": "none", "target": "", "considered_target": "demo.calc", "reason": "暂未看到回切线索"}


def example():
    return json.loads(Path(__file__).with_name("phone2.json").read_text(encoding="utf8"))


class MockModels(unittest.TestCase):
    def setUp(self):
        self.scene = self.enterContext(patch("src.agents.scene.invoke_llm", return_value=SCENE))
        self.resource = self.enterContext(patch("src.agents.resources.invoke_llm", return_value=NONE))
        self.enterContext(patch.dict(os.environ))
        for k in ("CLOUD2_TASK_CONTEXT", "CLOUD2_ACTION_SEQUENCE"):
            os.environ.pop(k, None)


class Phone2Test(MockModels):
    def test_interactions_belong_to_their_original_visits(self):
        p = example()
        self.scene.return_value = SCENE | {"action": "kill", "target": "demo.notes"}
        reply = handle_predict(p)
        self.assertEqual(reply, {"scene": SCENE, "intent": SCENE["task"], **NONE})
        prompt, first = self.scene.call_args.args
        second = self.resource.call_args.args[1]
        self.assertIn("interaction_sequence", prompt)
        self.assertIn("interaction_sequence", self.resource.call_args.args[0])
        self.assertEqual(first["observation"], second["observation"])
        self.assertEqual(first["observation"]["trajectory"], example()["trajectory"])
        self.assertNotIn("activity", first["observation"]["current"])
        self.assertEqual(first["observation"]["recent_task_context"]["app_stays"][0]["observed_ms"], 12000)
        self.assertNotIn("demo.clock", json.dumps(first))
        self.assertNotIn("memory", first)
        self.assertEqual(second["memory"], {"reclaim": p["memory"]["reclaim"]})
        self.assertEqual(second["retain_candidates"], ["demo.calc"])
        self.assertEqual(second["prewarm_candidates"], ["demo.calc", "demo.clock"])

    def test_sequence_validation_before_inference(self):
        tap = dict(action="tap", target="digit", count=1)
        for seq in (None, [], [tap] * 25, [1], [tap | {"count": True}], [tap | {"count": 0}],
                    [tap | {"target": "keyCode_2"}], [tap | {"target": "system_edge"}],
                    [tap | {"action": "side_swipe"}], [tap | {"action": "unknown"}],
                    [tap | {"action": []}], [tap | {"x": 1}], [tap | {"text": "private"}]):
            with self.subTest(seq=seq):
                p = example()
                p["trajectory"][0]["activity"]["interaction_sequence"] = seq
                with self.assertRaisesRegex(InvalidRequest, "invalid_interaction_sequence"):
                    handle_predict(p)
        self.scene.assert_not_called()
        self.resource.assert_not_called()

    def test_missing_or_truncated_sequences(self):
        p = example()
        for v in p["trajectory"]:
            del v["activity"]["interaction_sequence"]
        handle_predict(p)
        self.assertNotIn("interaction_sequence", self.scene.call_args.args[0])
        seq = [dict(action="unknown", target="unknown", count=1),
               dict(action="side_swipe", target="system_edge", count=1)] * 12
        p["trajectory"][1]["activity"]["interaction_sequence"] = seq
        handle_predict(p)
        self.assertEqual(self.scene.call_args.args[1]["observation"]["trajectory"][1]["activity"]["interaction_sequence"], seq)

    def test_no_private_or_future_fields(self):
        for update in ({"text": "x"}, {"hint": "x"}, {"originalText": "x"},
                       {"visible_control_ids": ["https://example.invalid/image"]},
                       {"structure": {"nodes": [], "clickable_nodes": 1, "scrollable_nodes": 1, "type_counts": {}}}):
            for page in ("current", "past"):
                p = example()
                (p["current"] if page == "current" else p["trajectory"][0])["page"].update(update)
                with self.assertRaises(InvalidRequest):
                    handle_predict(p)
        p = example()
        p["current"]["activity"] = p["trajectory"][0]["activity"]
        with self.assertRaises(InvalidRequest):
            handle_predict(p)
        self.scene.assert_not_called()

    def test_phone_action_contract(self):
        for action, target, valid in (("kill", "demo.calc", False), ("retain", "demo.clock", False),
                                      ("retain", "demo.notes", False), ("prewarm", "demo.notes", False),
                                      ("prewarm", "demo.clock", True), ("retain", "demo.calc", True)):
            with self.subTest(action=action, target=target):
                self.resource.return_value = dict(action=action, target=target, reason="test",
                                                  considered_target="demo.notes")
                reply = handle_predict(example())
                self.assertEqual(reply["action"], action if valid else "none")
                self.assertEqual(reply["target"], target if valid else "")
                self.assertEqual(reply["considered_target"], reply["target"])
        self.resource.reset_mock()
        reply = handle_predict(example() | {"installed": ["demo.notes"]})
        self.assertEqual((reply["action"], reply["target"], reply["considered_target"]), ("none", "", ""))
        self.resource.assert_not_called()

    def test_kill_needs_explicit_recent_candidate_and_direct_reclaim(self):
        p = example()
        self.resource.return_value = dict(action="kill", target="demo.calc", reason="test")
        p["kill_candidates"] = ["demo.calc", "demo.clock", "demo.notes", "demo.removed"]
        p["recently_visible"].append("demo.removed")
        for key in ("installed", "recently_visible", "kill_candidates"):
            p[key].append("com.ohos.sceneboard")
        for memory in (p["memory"], {k: v for k, v in p["memory"].items() if k != "reclaim"}):
            self.assertEqual(handle_predict(p | {"memory": memory})["action"], "none")
            self.assertNotIn("kill_candidates", self.resource.call_args.args[1])
        p["memory"]["reclaim"]["direct_scan_pages"] = 10
        for candidates in ([], ["demo.clock"], ["demo.notes"]):
            self.assertEqual(handle_predict(p | {"kill_candidates": candidates})["action"], "none")
        old = {k: v for k, v in p.items() if k != "kill_candidates"}
        self.assertEqual(handle_predict(old)["action"], "none")
        reply = handle_predict(p)
        self.assertEqual((reply["action"], reply["target"], reply["considered_target"]),
                         ("kill", "demo.calc", "demo.calc"))
        self.assertNotIn("kill_candidates", self.scene.call_args.args[1])
        self.assertEqual(self.resource.call_args.args[1]["kill_candidates"], ["demo.calc"])
        for target in ("demo.clock", "demo.notes", "demo.removed", ""):
            self.resource.return_value = dict(action="kill", target=target, reason="test")
            self.assertEqual(handle_predict(p)["action"], "none")
        for bad in ("demo.calc", [None], ["demo.calc"] * 13):
            with self.assertRaisesRegex(InvalidRequest, "invalid_kill_candidates"):
                handle_predict(p | {"kill_candidates": bad})


@unittest.skipUnless((PHONE / "src/feedback_replay_test.go").exists() and shutil.which("go"),
                     "requires sibling phone2 checkout and Go")
class GoRoundTrip(MockModels):
    def setUp(self):
        super().setUp()
        self.dir = Path(self.enterContext(TemporaryDirectory()))
        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), PredictHandler))
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        self.env = dict(os.environ, PHONE2_PREDICT_URL=f"http://127.0.0.1:{server.server_port}/predict",
                        PHONE2_FEEDBACK_REPLAY_DIR=str(self.dir), PHONE2_BEHAVIOR_DIR=str(self.dir))

    def go(self, *args):
        r = subprocess.run(["go", *args], cwd=PHONE, env=self.env, capture_output=True, timeout=90)
        self.assertEqual(r.returncode, 0, (r.stdout + r.stderr).decode(errors="replace"))
        return r.stdout

    def test_go_sender_replays_missed_return(self):
        self._check_return(example(), "none")

    def test_go_sender_replays_risky_kill(self):
        p = example()
        p["kill_candidates"] = ["demo.calc"]
        p["memory"]["reclaim"]["direct_scan_pages"] = 10
        self.resource.side_effect = [dict(action="kill", target="demo.calc", reason="test"), NONE]
        self._check_return(p, "kill")

    def _check_return(self, p, action):
        q = example()
        q["trajectory"].append(q["current"] | {
            "entered_by": "app_changed", "left_by": "app_changed", "observed_duration_ms": 15000,
            "activity": {"list_moved_frames": 0, "items_changed_frames": 0}})
        q["event"] = dict(type="app_changed", from_visit_id=3, to_visit_id=4)
        q["current"] = dict(visit_id=4, bundle="demo.calc")
        q["recently_visible"] = ["demo.notes", "demo.calc"]
        rows = [dict(id=1, at=12000, request=p),
                dict(id=2, at=27000, request=q, events=[dict(at=26900, bundle="demo.calc")])]
        (self.dir / "inputs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf8")
        self.go("test", "./src", "-run", "^TestReplayFeedbackHTTP$", "-count=1")
        first, second = [json.loads(line) for line in (self.dir / "results.jsonl").read_text(
            encoding="utf8").splitlines()]
        self.assertEqual(first["reply"]["considered_target"], "demo.calc")
        self.assertEqual(first["reply"]["action"], action)
        self.assertEqual(second["feedback"]["resource"]["action"], action)
        self.assertEqual(second["feedback"]["resource"]["outcome"], "returned_in_window")
        self.assertEqual(second["reply"]["considered_target"], "")
        obs = self.scene.call_args.args[1]["observation"]
        self.assertEqual(obs["trajectory"][:2], p["trajectory"])
        self.assertEqual(obs["prior_scene"]["check_next"], SCENE["check_next"])
        self.assertNotIn("prior_resource", obs)
        inputs = self.resource.call_args.args[1]
        self.assertEqual(inputs["prior_resource"]["observed_candidate_return"]["bundle"], "demo.calc")
        self.assertEqual(inputs["last_decision"]["execution_status"], "not_executed")
        self.assertEqual(inputs["last_decision"]["action"], action)
        self.assertEqual(inputs["prior_resource"]["action"], action)
        self.assertEqual(inputs["retain_candidates"], ["demo.notes"])

    def test_go_refresh_and_retrieve(self):
        days, rows = corpus()
        (self.dir / "sessions.json").write_text(json.dumps([episodes(d) for d in days]), encoding="utf8")

        def select(prompt, context, **kw):
            return {"rules": [{"rule_id": c["rule_id"], "hypothesis": "test"} for c in context["candidates"]]}

        with patch("src.agents.behavior.invoke_llm", side_effect=select) as agent:
            self.go("run", "./src", "behavior", "refresh")
            agent.assert_called_once()
        self.assertTrue(json.loads((self.dir / "rules.json").read_text(encoding="utf8")))
        request = self.dir / "request.json"
        request.write_text(json.dumps(payload(rows, 3) | {"feedback_window_ms": 45000}), encoding="utf8")
        reply = json.loads(self.go("run", "./src", "predict", "replay", str(request)))
        self.assertEqual(reply["scene"], SCENE)
        for agent in (self.scene, self.resource):
            evidence = agent.call_args.args[1]["observation"]["revisit_evidence"]
            self.assertEqual(evidence[0]["matched"]["returns"], 6)
