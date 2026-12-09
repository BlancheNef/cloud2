from src.agents.resources import decide_resources
from src.agents.scene import understand_scene


def run_online(scene_context: dict, resource_state: dict) -> dict:
    """根据一次手机观测，返回场景判断和候选资源动作。"""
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
    }
