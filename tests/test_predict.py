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
