import json
import unittest
from src.invoke_llm import parse_reply


class FormatEchoTest(unittest.TestCase):
    def test_scene_echo_or_split_check(self):
        for tail in ('</br>{"type":"json_object"}</br>', '</br>{"check_next":"alt"}', '\n\n{"check_next":"alt"}'):
            text = '{"task":"compare","check_next":"back"}' + tail
            result = parse_reply({"choices":[{"finish_reason":"stop","message":{"content":text}}]},agent="scene")
            self.assertEqual(result, {"task":"compare","check_next":"back"})

    def test_conflicting_actions_are_never_merged(self):
        text = '{"action":"retain"}</br>{"action":"kill"}'
        with self.assertRaises(json.JSONDecodeError):
            parse_reply({"choices":[{"finish_reason":"stop","message":{"content":text}}]},agent="resources")
