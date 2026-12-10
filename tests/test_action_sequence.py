import copy
import os
import unittest
from unittest.mock import patch

from src.action_sequence import action_sequence
from src.orchestrator import run_online


def visit(i, bundle, duration=1000, entry="app_changed"):
    return dict(visit_id=i,bundle=bundle,entered_by=entry,observed_duration_ms=duration,
                activity=dict(list_moved_frames=0,items_changed_frames=0))


class ActionSequenceTest(unittest.TestCase):
    def test_online_agents_share_sequence_only_when_enabled(self):
        obs=dict(trajectory=[visit(1,"a")],current=dict(visit_id=2,bundle="b"),
                 event={"type":"app_changed"})
        for flag in ("0","1"):
            with self.subTest(flag=flag), patch.dict(os.environ,{"CLOUD2_ACTION_SEQUENCE":flag,
                    "CLOUD2_TASK_CONTEXT":"0"}), patch("src.orchestrator.understand_scene",
                    return_value={"task":"unknown"}) as scene, patch("src.orchestrator.decide_resources",
                    return_value=dict(action="none",target="",reason="test")) as resources:
                run_online({"observation":obs},{})
                sent=scene.call_args.args[0]["observation"]
                self.assertEqual(sent,resources.call_args.kwargs["observation"])
                self.assertEqual("observed_action_sequence" in sent,flag=="1")
                self.assertNotIn("observed_action_sequence",obs)

    def test_return_observed_but_purpose_unknown(self):
        last=visit(8,"notes",25364)
        last["page"]={"visible_control_ids":["notes_list","createNote","searchComponent"]}
        obs=dict(trajectory=[visit(7,"calc",77114),last],current=dict(visit_id=9,bundle="calc"),
                 event={"type":"app_changed"})
        before=copy.deepcopy(obs)
        result=action_sequence(obs)
        self.assertEqual(obs,before)
        events=result["按时间顺序的已观测事件"]
        self.assertEqual([s["应用"] for s in events],["calc","notes","calc"])
        self.assertIn("列表",events[1]["可见结构"])
        self.assertNotIn("编辑器",events[1]["可见结构"])
        self.assertNotIn("随后观测时长_ms",events[-1])
        self.assertEqual(result["最近一次已观测往返"]["中途停留_ms"],25364)
        self.assertEqual(result["最近一次已观测往返"]["中途观测到的应用内换页次数"],0)

    def test_no_return_across_missing_visit_or_from_older_selection(self):
        obs=dict(trajectory=[visit(1,"a"),visit(3,"b")],current=dict(visit_id=4,bundle="a"),
                 event={"type":"app_changed"},earlier_visits=[visit(2,"c")])
        result=action_sequence(obs)
        self.assertNotIn("最近一次已观测往返",result)
        self.assertEqual([e["页面编号"] for e in result["按时间顺序的已观测事件"]],[3,4])

    def test_multiple_pages_in_a_run(self):
        obs=dict(trajectory=[visit(1,"older"),visit(2,"a"),visit(3,"b",3000),
                             visit(4,"b",4800,"page_changed")],
                 current=dict(visit_id=5,bundle="a"),event={"type":"app_changed"})
        result=action_sequence(obs)
        self.assertEqual(len(result["按时间顺序的已观测事件"]),4)
        self.assertEqual(result["最近一次已观测往返"]["中途停留_ms"],7800)
        self.assertEqual(result["最近一次已观测往返"]["中途观测到的应用内换页次数"],1)
