from src.invoke_llm import invoke_llm


RESOURCE_PROMPT = """
你负责为手机选择一次资源调度动作。输入中的 scene 是对用户行为的推测。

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
    available_memory_mib: int,
    installed: list[str],
    recently_visible: list[str],
) -> dict[str, object]:

    prewarm_candidates = [app for app in installed if app != foreground]
    retain_candidates = [app for app in recently_visible if app in prewarm_candidates]

    if not prewarm_candidates:
        return {"action": "none", "target": "", "reason": "没有可调度的候选应用"}

    decision = invoke_llm(RESOURCE_PROMPT, {
        "scene": scene,
        "foreground": foreground,
        "available_memory_mib": available_memory_mib,
        "retain_candidates": retain_candidates,
        "prewarm_candidates": prewarm_candidates,
    }, agent="resources")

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
