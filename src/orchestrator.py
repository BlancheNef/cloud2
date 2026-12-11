from src.agents.resources import decide_resources
from src.agents.scene import understand_scene
from src.task_context import summarize_prefix
from src.action_sequence import action_sequence
import os


def run_online(scene_context: dict, resource_state: dict) -> dict:
    """根据一次手机观测，返回场景判断和候选资源动作。"""
    if "observation" in scene_context and os.environ.get("CLOUD2_TASK_CONTEXT") == "1":
        observation = scene_context["observation"]
        scene_context = dict(scene_context, observation={**observation, "recent_task_context": summarize_prefix(observation)})
    if "observation" in scene_context and os.environ.get("CLOUD2_ACTION_SEQUENCE") == "1":
        observation = scene_context["observation"]
        scene_context = dict(scene_context, observation={**observation, "observed_action_sequence": action_sequence(observation)})
    scene = understand_scene(scene_context)

    inputs = dict(resource_state)
    if "observation" in scene_context:
        observation = scene_context["observation"]
        inputs.update(observation=observation, foreground=observation["current"]["bundle"])
    else:
        inputs.update(foreground=scene_context["foreground"], recently_visible=scene_context["recently_visible"])
    decision = decide_resources(scene, **inputs)

    return {
        "scene": scene,
        "intent": scene["task"],
        "action": decision["action"],
        "target": decision["target"],
        "reason": decision["reason"],
        **({"considered_target":decision.get("considered_target", decision["target"])}
           if resource_state.get("feedback_window_ms") else {}),
    }
