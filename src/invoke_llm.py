import json
import os
from urllib.request import Request, urlopen
from src.llm_archive import ArchivedCall


def invoke_llm(
    system_prompt: str,
    context: dict[str, object],
    *,
    agent: str = "direct",
) -> dict[str, object]:
    """向 DeepSeek 提交任务说明和上下文，返回解析后的 JSON 对象。"""
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
    ]

    payload = {
        "model": os.environ["DEEPSEEK_API_MODEL"],
        "messages": messages,
        "thinking": {"type": "disabled"},
        "response_format": {"type": "json_object"},
    }

    base_url = os.environ["DEEPSEEK_API_URL"].rstrip("/")
    request = Request(
        url=f"{base_url}/chat/completions",
        method="POST",
        headers={
            "Authorization": f"Bearer {os.environ['DEEPSEEK_API_KEY']}",
            "Content-Type": "application/json",
        },
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
    )

    with ArchivedCall(agent, payload) as call:
        raw = call.fetch(urlopen, request, timeout=30)
        return parse_reply(json.loads(raw), agent=agent)


def parse_reply(body: dict, *, agent: str = "direct") -> dict[str, object]:
    choice = body["choices"][0]
    if choice["finish_reason"] != "stop":
        raise ValueError(f"模型回复未正常结束：{choice['finish_reason']}")

    content = choice["message"]["content"]
    if not isinstance(content, str) or not content.strip():
        raise ValueError("DeepSeek 返回了空内容")

    try:
        result = json.loads(content)
    except json.JSONDecodeError:
        # Some responses append a formatting echo after the complete object.
        # Never pick between conflicting resource decisions.
        decoder = json.JSONDecoder()
        text = content.strip()
        result, end = decoder.raw_decode(text)
        while tail := text[end:].strip().removeprefix("</br>").strip():
            text = tail
            extra, end = decoder.raw_decode(text)
            if extra == {"type": "json_object"} or extra == result:
                continue
            if agent == "scene" and isinstance(extra, dict) and set(extra) == {"check_next"} and isinstance(result, dict):
                result.setdefault("check_next", extra["check_next"])
                continue
            raise
    if not isinstance(result, dict):
        raise ValueError("模型回复的 JSON 顶层应为对象")

    return result
