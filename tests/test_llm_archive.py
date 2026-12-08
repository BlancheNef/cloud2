import base64
import io
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError

from src.invoke_llm import invoke_llm


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.folder = Path(temp) / "archive"
        self.enterContext(patch.dict(os.environ, {
            "LLM_ARCHIVE_DIR": str(self.folder),
            "DEEPSEEK_API_MODEL": "test-model",
            "DEEPSEEK_API_URL": "https://example.invalid",
            "DEEPSEEK_API_KEY": "test-credential",
        }))

    def records(self):
        files = list(self.folder.glob("*.jsonl"))
        self.assertEqual(len(files), 1)
        text = files[0].read_text(encoding="utf-8")
        self.assertNotIn("test-credential", text)
        self.assertNotIn("Authorization", text)
        return [json.loads(line) for line in text.split("\n") if line]

    def test_request_is_archived_before_send_and_reply_before_return(self):
        raw = json.dumps({"choices": [{"finish_reason": "stop",
                                      "message": {"content": '{"ok": true}'}}]}).encode()

        def send(request, timeout):
            recorded, = self.records()
            self.assertEqual(recorded["payload"], json.loads(request.data))
            return io.BytesIO(raw)

        with patch("src.invoke_llm.urlopen", side_effect=send):
            self.assertEqual(invoke_llm("场景", {"页面": "甲\n乙"}, agent="scene"), {"ok": True})
        start, end = self.records()
        self.assertEqual((start["event"], end["event"]), ("request", "result"))
        self.assertEqual(start["call_id"], end["call_id"])
        self.assertEqual(end["agent"], "scene")
        self.assertEqual(end["raw_response"], raw.decode())
        self.assertIsNone(end["error"])

    def test_rejected_body_is_recoverable(self):
        with patch("src.invoke_llm.urlopen", return_value=io.BytesIO(b"\xff")), self.assertRaises(ValueError):
            invoke_llm("p", {})
        _, end = self.records()
        self.assertEqual(end["http_status"], 200)
        self.assertTrue(end["error"])
        self.assertEqual(base64.b64decode(end["raw_response_base64"]), b"\xff")

    def test_http_error_keeps_provider_body(self):
        err = HTTPError("test", 429, "test-credential", {}, io.BytesIO(b"quota exceeded"))
        with patch("src.invoke_llm.urlopen", side_effect=err), self.assertRaises(HTTPError):
            invoke_llm("p", {})
        _, end = self.records()
        self.assertEqual(end["http_status"], 429)
        self.assertEqual(end["raw_response"], "quota exceeded")

    def test_concurrent_timeouts_stay_paired(self):
        def attempt(index):
            with self.assertRaises(TimeoutError):
                invoke_llm("p", {"index": index})

        with patch("src.invoke_llm.urlopen", side_effect=TimeoutError("test-credential")):
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(attempt, range(12)))
        records = self.records()
        starts = {r["call_id"] for r in records if r["event"] == "request"}
        results = [r for r in records if r["event"] == "result"]
        self.assertEqual(len(records), 24)
        self.assertEqual(len(starts), 12)
        self.assertEqual(starts, {r["call_id"] for r in results})
        self.assertTrue(all(r["error"] == "TimeoutError" and r["raw_response"] is None for r in results))

    def test_unset_directory_disables_archival(self):
        del os.environ["LLM_ARCHIVE_DIR"]
        with patch("src.invoke_llm.urlopen", side_effect=TimeoutError), self.assertRaises(TimeoutError):
            invoke_llm("p", {})
        self.assertFalse(self.folder.exists())
