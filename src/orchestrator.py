from src.agents.resources import decide_resources
from src.agents.scene import understand_scene


def run_online(scene_context: dict, resource_state: dict) -> dict:
    """根据一次手机观测，返回场景判断和候选资源动作。"""
    scene = understand_scene(scene_context)

    decision = decide_resources(
        scene,
        foreground=scene_context["foreground"],
        available_memory_mib=resource_state["available_memory_mib"],
        installed=resource_state["installed"],
        recently_visible=scene_context["recently_visible"],
    )

    return {
        "scene": scene,
        "intent": scene["task"],
        "action": decision["action"],
        "target": decision["target"],
        "reason": decision["reason"],
    }