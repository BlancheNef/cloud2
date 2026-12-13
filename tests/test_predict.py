import json
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from threading import Thread
from unittest.mock import patch

from src.server import PredictHandler


class PredictTest(unittest.TestCase):
    def setUp(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), PredictHandler)
        self.port = server.server_port
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.scene = self.enterContext(patch("src.agents.scene.invoke_llm", return_value={"task": "阅读"}))
        self.resource = self.enterContext(patch("src.agents.resources.invoke_llm", return_value={
            "action": "retain", "target": "demo.calc", "reason": "计算器近期可见"
        }))

    def post(self, payload, path="/predict"):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("POST", path, json.dumps(payload), {"Content-Type": "application/json"})
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def v2(self):
        return {
            "schema_version": 2,
            "event": {"type": "page_changed", "from_visit_id": 3, "to_visit_id": 4},
            "trajectory": [{"visit_id": 3, "bundle": "demo.reader", "entered_by": "app_changed",
                            "left_by": "page_changed", "observed_duration_ms": 15621,
                            "activity": {"list_moved_frames": 0, "items_changed_frames": 0}}],
            "current": {"visit_id": 4, "bundle": "demo.reader", "page": {"containers": ["/NavBar"]}},
            "recently_visible": ["demo.calc", "demo.reader"],
            "installed": ["demo.reader", "demo.calc", "demo.camera"],
            "memory": {"total_mib": 11438, "available_mib": 1763, "available_pct": 15.4},
        }

    def test_shared_observation_and_candidates(self):
        p = self.v2()
        p["last_decision"] = {"for_visit_id": 3, "action": "retain", "target": "demo.calc",
                              "execution_status": "not_executed"}
        status, result = self.post(p)
        self.assertEqual((status, result["action"], result["target"]), (200, "retain", "demo.calc"))
        obs = {k: p[k] for k in ("event", "trajectory", "current")}
        self.assertEqual(self.scene.call_args.args[1], {"observation": obs})
        self.assertEqual(self.resource.call_args.args[1], {
            "scene": {"task": "阅读"}, "foreground": "demo.reader", "observation": obs,
            "retain_candidates": ["demo.calc"], "prewarm_candidates": ["demo.calc", "demo.camera"],
            "last_decision": p["last_decision"],
        })

    def test_first_decision_optional(self):
        self.assertEqual(self.post(self.v2())[0], 200)
        self.assertNotIn("last_decision", self.resource.call_args.args[1])

    def test_loop_feedback_routes_evidence_without_reversing_target(self):
        p = self.v2()
        p["event"]["type"] = p["trajectory"][-1]["left_by"] = "app_changed"
        p["trajectory"][-1]["bundle"] = "demo.notes"
        p["current"]["bundle"] = "demo.calc"
        p["feedback_window_ms"] = 45000
        p["recently_visible"] = p["installed"] = ["demo.notes","demo.calc"]
        scene = {"task":"核算","alternative":"查阅","check_next":"切回计算器或进入编辑器"}
        p["prediction_feedback"] = dict(for_visit_id=3,scene=scene,resource=dict(
            action="none",considered_target="demo.calc",reason="可能编辑",
            window_ms=45000,elapsed_since_reply_ms=22000,return_offset_ms=21000,outcome="returned_in_window",
            observed_candidate_return={"bundle":"demo.calc","after_reply_ms":21000}))
        self.scene.return_value = scene
        self.resource.return_value = dict(action="none",target="",reason="未观察到再次切回的线索",considered_target="demo.notes")
        status,reply=self.post(p)
        self.assertEqual((status,reply["action"],reply["target"],reply["considered_target"]),(200,"none","","demo.notes"))
        s=self.scene.call_args.args[1]
        self.assertEqual(s["observation"]["prior_scene"]["check_next"],scene["check_next"])
        self.assertNotIn("returned_in_window",json.dumps(s))
        self.assertNotIn("considered_target",json.dumps(s))
        self.assertNotIn("observed_candidate_return",json.dumps(s))
        res=self.resource.call_args.args[1]
        self.assertEqual(res["scene"],scene)
        self.assertEqual(res["prior_resource"]["considered_target"],"demo.calc")
        self.assertEqual(res["prior_resource"]["observed_candidate_return"]["bundle"],"demo.calc")
        self.assertEqual(res["retain_candidates"],["demo.notes"])
        self.assertEqual(res["prior_resource"]["foreground_at_prediction"],"demo.notes")
        for status in ("pending", "executed", "skipped", "failed"):
            p["prediction_feedback"]["resource"]["execution_status"] = status
            p["last_decision"] = dict(for_visit_id=3, action="retain", target="demo.calc", execution_status=status)
            self.assertEqual(self.post(p)[0], 200)
            self.assertEqual(self.resource.call_args.args[1]["prior_resource"]["execution_status"], status)
        del p["last_decision"]
        del p["prediction_feedback"]["resource"]["execution_status"]
        self.resource.return_value["considered_target"]="demo.calc"
        self.assertEqual(self.post(p)[1]["considered_target"],"")

        self.scene.reset_mock()
        r=p["prediction_feedback"]["resource"]
        for fields in (dict(return_offset_ms=99999),dict(outcome="pending"),dict(outcome="no_target"),
                       dict(considered_target="demo.notes"),dict(window_ms=True),dict(extra="unexpected"),
                       dict(observed_candidate_return={"bundle":"demo.notes","after_reply_ms":21000}),
                       dict(observed_candidate_return={"bundle":"demo.calc","after_reply_ms":22001})):
            bad=dict(p,prediction_feedback={**p["prediction_feedback"],"resource":r|fields})
            self.assertEqual(self.post(bad),(400,{"error":"invalid_prediction_feedback"}))
        self.assertEqual(self.post(dict(p,prediction_feedback=p["prediction_feedback"]|{"for_visit_id":4}))[0],400)
        self.scene.assert_not_called()

    def test_loop_rejects_incomplete_forecast_before_resource_call(self):
        p = dict(self.v2(),feedback_window_ms=45000)
        self.assertEqual(self.post(p)[0],502)
        self.resource.assert_not_called()

    def test_selected_earlier_visits(self):
        p = self.v2()
        v = dict(p["trajectory"][0], visit_id=1, ended_ago_ms=80000,
                 page={"structure": {"nodes": 2, "clickable_nodes": 1, "scrollable_nodes": 0,
                                     "type_counts": {"RichEditor": 1, "other": 1}}})
        p["earlier_visits"] = [v]
        self.assertEqual(self.post(p)[0], 200)
        for agent in (self.scene, self.resource):
            self.assertEqual(agent.call_args.args[1]["observation"]["earlier_visits"], [v])
        for invalid in (dict(v, visit_id=3), dict(v, bundle="unrelated.app"), dict(v, ended_ago_ms=-1),
                        dict(v, page={"text": "omitted"}), dict(v, activity=dict(v["activity"], sample_errors=-1))):
            self.assertEqual(self.post(dict(p, earlier_visits=[invalid])),
                             (400, {"error":"invalid_earlier_visits"}))

    def test_reclaim_window_only_reaches_resources(self):
        p = self.v2()
        window = {"window_ms": 9021, "direct_scan_pages": 0, "file_refault_pages": 29}
        p["memory"]["reclaim"] = window
        self.assertEqual(self.post(p)[0], 200)
        self.assertEqual(self.resource.call_args.args[1]["memory"], {"reclaim": window})
        self.assertNotIn("memory", self.scene.call_args.args[1])
        for patch_ in ({"window_ms": 0}, {"direct_scan_pages": -1}, {"file_refault_pages": False}):
            p["memory"]["reclaim"] = window | patch_
            self.assertEqual(self.post(p), (400, {"error": "invalid_memory"}))

    def test_offline_route_and_online_evidence_for_both_agents(self):
        self.assertEqual(self.post({}, "/behavior"), (400, {"error": "invalid_behavior_input"}))
        self.assertEqual(self.post({"sessions": [], "revisit_window_seconds": 45}, "/behavior"), (200, {"rules": []}))
        self.scene.assert_not_called()
        p = self.v2()
        p["current"]["bundle"] = "demo.calc"
        p["trajectory"][-1]["left_by"] = p["event"]["type"] = "app_changed"
        group = {"returns": 3, "no_return_in_window": 0, "incomplete": 0}
        other = dict(group, returns=0, no_return_in_window=3)
        rule = dict(target="demo.reader", switched_to="demo.calc", direction="INCREASE", within_seconds=45,
                    matched=group, comparison=other)
        p["behavior_rules"] = [dict(rule, ignored="irrelevant content")]
        self.assertEqual(self.post(p)[0], 200)
        for agent in (self.scene, self.resource):
            self.assertEqual(agent.call_args.args[1]["observation"]["revisit_evidence"], [rule])

    def test_invalid_transition_and_memory(self):
        for update, error in [({"event": {}}, "invalid_transition"), ({"memory": {}}, "invalid_memory"),
                              ({"schema_version": 3}, "unsupported_schema_version")]:
            with self.subTest(error=error):
                self.assertEqual(self.post(self.v2() | update), (400, {"error": error}))
        self.scene.assert_not_called()

    def test_unversioned_client(self):
        status, result = self.post({"foreground": "demo.reader", "recently_visible": ["demo.calc"],
                                    "available_memory_mib": 2531, "installed": ["demo.calc"]})
        self.assertEqual((status, result["intent"]), (200, "阅读"))
        self.assertNotIn("memory", self.resource.call_args.args[1])
        self.assertNotIn("available_memory_mib", self.resource.call_args.args[1])
        self.assertNotIn("observation", self.resource.call_args.args[1])

    def test_reject_private_fields_before_model_and_archive(self):
        legacy = {"foreground": "demo.calc", "recently_visible": ["demo.calc"],
                  "available_memory_mib": 1000, "installed": ["demo.calc"],
                  "page": {"nodes": [{"originalText": "private"}]}}
        self.assertEqual(self.post(legacy), (400, {"error": "private_control_fields"}))
        p = self.v2()
        p["trajectory"][0]["activity"]["interaction_sequence"] = [
            {"action": "tap", "target": "digit", "count": 1, "x": 20}]
        self.assertEqual(self.post(p), (400, {"error": "invalid_interaction_sequence"}))
        self.scene.assert_not_called()
        self.resource.assert_not_called()

    def test_reply_must_fit_phone_buffer(self):
        self.scene.return_value = {"task": "x" * (128 * 1024)}
        self.assertEqual(self.post(self.v2()), (502, {"error": "reply_too_large"}))
