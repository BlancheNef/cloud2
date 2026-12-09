from src.invoke_llm import invoke_llm


RESOURCE_PROMPT = """
你负责为手机选择一次资源调度动作。输入中的 scene 是对用户行为的推测。
有 observation 时，以 event 确定本次触发点，结合 trajectory 和 current 判断先前的任务是否仍相关。
memory 描述整机内存余量。候选应用的驻留状态和内存成本需要独立证据。
last_decision 中 not_executed 表示上次只给出了建议。候选列表只限定目标，可选择 none。

可以选择以下动作：
- retain：短时保留一个近期离开的应用，目标从 retain_candidates 中选。
- prewarm：提前预读一个已安装应用的文件，目标从 prewarm_candidates 中选。
- none：证据不足，或提前准备资源没有明显价值时，跳过这次调度。

只返回 JSON 对象，包含 action、target、reason 三个字段。
target 填候选列表里的完整包名；选择 none 时填空字符串。
格式示例：{"action": "none", "target": "", "reason": "尚不清楚用户会打开哪个应用"}
"""

def decide_resources(
    scene: dict[str, object],
    *,
    foreground: str,
    available_memory_mib: int | None = None,
    installed: list[str],
    recently_visible: list[str],
    observation: dict | None = None,
    memory: dict | None = None,
    last_decision: dict | None = None,
) -> dict[str, object]:

    prewarm_candidates = [app for app in installed if app != foreground]
    retain_candidates = [app for app in recently_visible if app in prewarm_candidates]

    if not prewarm_candidates:
        return {"action": "none", "target": "", "reason": "没有可调度的候选应用"}

    inputs = {
        "scene": scene,
        "foreground": foreground,
        "retain_candidates": retain_candidates,
        "prewarm_candidates": prewarm_candidates,
    }
    if observation is None:
        inputs["available_memory_mib"] = available_memory_mib
    else:
        inputs.update(observation=observation, memory=memory)
        if last_decision is not None:
            inputs["last_decision"] = last_decision
    decision = invoke_llm(RESOURCE_PROMPT, inputs, agent="resources")

    action = decision.get("action")
    target = decision.get("target")
    reason = decision.get("reason")
    if isinstance(reason, str) and reason.strip():
        if action == "none":
            return {"action": "none", "target": "", "reason": reason}
        if action == "retain" and target in retain_candidates:
            return {"action": action, "target": target, "reason": reason}
        if action == "prewarm" and target in prewarm_candidates:
            return {"action": action, "target": target, "reason": reason}

    return {"action": "none", "target": "", "reason": "模型返回的动作或目标无效"}
