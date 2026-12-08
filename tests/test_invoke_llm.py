import io
import json
import os
import unittest
from unittest.mock import patch

from src.invoke_llm import invoke_llm


class InvokeLlmTests(unittest.TestCase):
    def test_returns_model_json_object(self):
        expected = {"task": "查看照片"}
        body = {
            "choices": [{
                "finish_reason": "stop",
                "message": {"content": json.dumps(expected, ensure_ascii=False)},
            }]
        }
        fake_response = io.BytesIO(json.dumps(body).encode("utf-8"))

        test_env = {
            "DEEPSEEK_API_MODEL": "test-model",
            "DEEPSEEK_API_URL": "https://example.invalid",
            "DEEPSEEK_API_KEY": "test-key",
        }
        with patch.dict(os.environ, test_env), \
             patch("src.invoke_llm.urlopen", return_value=fake_response):
            actual = invoke_llm("请返回 JSON 对象。", {"foreground": "gallery"})

        self.assertEqual(actual, expected)