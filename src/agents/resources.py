from src.invoke_llm import invoke_llm
from src.agents.behavior import MIN_REPEATED_OUTCOMES


RESOURCE_PROMPT = """
你负责为手机选择一次资源调度动作。输入中的 scene 是对用户行为的推测。
有 observation 时，以 event 确定本次触发点，结合 trajectory 和 current 判断先前的任务是否仍相关。
last_decision 中 not_executed 表示上次只给出了建议。候选列表只限定目标，可选择 none。
即使候选刚离开或曾长时间停留，也要说明它和当前任务的具体关联。应用内换页本身没有跨应用返回的含义。
若有 revisit_evidence，可比较相同切换与对照的短时返回次数；条件更具体的页面证据优先。
历史规律与当前线索冲突时可选择 none。不要声称已证实目标进程驻留或一定能节省启动时延。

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
    # Old clients and archived requests have capacity estimates only.
    # Keep those wire fields readable without treating them as evidence of pressure.
    if observation is not None:
        inputs.update(observation=observation)
        if last_decision is not None:
            inputs["last_decision"] = last_decision
    prompt = RESOURCE_PROMPT
    if observation and observation.get("earlier_visits"):
        prompt += "\nearlier_visits 只挑选较早的相关页面，不代表完整频率；过去访问过同类页面不能证明本次会在短时间内回切。\n"
    if memory and "reclaim" in memory:
        inputs["memory"] = {"reclaim": memory["reclaim"]}
        prompt += """
memory.reclaim 若存在，描述全系统在 window_ms 内因直接回收而扫描的页数 direct_scan_pages，以及淘汰后再次访问的文件页数 file_refault_pages。
用实际窗口长度解读计数。它们只能佐证回收活动，不能量化阻塞、认定抖动、确定某 App 在内存中或估算其保留成本。
窗口内两个零只表示未观察到这两类事件。
"""
    if observation and "recent_task_context" in observation:
        prompt += """
本机短时保留的租期是45秒。只有存在接下来这个窗口内回到目标的线索时才建议 retain。
同一件事可能用时数分钟并经过多个应用。任务上的关联不能单独支持短时回切。
观察已离开多久、当前应用内是否继续深入，并结合已完成的快速往返或匹配的历史规则。
observed_seconds_since_last_exit 只统计已结束页面，计时短也不能证明马上会返回。
不要用 prewarm 代替缺少证据的 retain。若证据只支持最终可能回来，可以选择 none。
"""
    decision = invoke_llm(prompt, inputs, agent="resources")

    action = decision.get("action")
    target = decision.get("target")
    reason = decision.get("reason")
    if isinstance(reason, str) and reason.strip():
        if action == "none":
            return {"action": "none", "target": "", "reason": reason}
        # A relative decrease alone does not imply no chance of return. Veto a
        # proposed target only when every matched outcome was observed and missed.
        if action in ("retain", "prewarm") and any(
            r["target"] == target and r["direction"] == "DECREASE" and
            r["matched"]["returns"] == r["matched"]["incomplete"] == 0 and
            r["matched"]["no_return_in_window"] >= MIN_REPEATED_OUTCOMES
            for r in (observation or {}).get("revisit_evidence", [])
        ):
            return {"action": "none", "target": "", "reason": "匹配的历史条件下重复观测到短时未返回，本轮跳过对该目标的调度"}
        if action == "retain" and target in retain_candidates:
            return {"action": action, "target": target, "reason": reason}
        if action == "prewarm" and target in prewarm_candidates:
            return {"action": action, "target": target, "reason": reason}

    return {"action": "none", "target": "", "reason": "模型返回的动作或目标无效"}
