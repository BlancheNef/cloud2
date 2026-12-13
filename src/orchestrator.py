"""Build one observation per request. Only the phone supplies cross-request history."""
import os

from src.action_sequence import action_sequence
from src.agents.resources import decide_resources
from src.agents.scene import understand_scene
from src.task_context import summarize_prefix


def enrich_observation(observation, forecast):
    # Live phone2 declares the feedback window. Older replay datasets can
    # still opt in/out of the two derived summaries for controlled comparisons.
    enriched = observation.copy()
    has_gestures = any("interaction_sequence" in v["activity"] for v in observation["trajectory"])
    default = "1" if forecast or has_gestures else "0"
    if os.environ.get("CLOUD2_TASK_CONTEXT", default) == "1":
        enriched["recent_task_context"] = summarize_prefix(observation)
    if os.environ.get("CLOUD2_ACTION_SEQUENCE") == "1":
        enriched["observed_action_sequence"] = action_sequence(observation)
    return enriched


def run_online(scene_context: dict, resource_state: dict) -> dict:
    inputs = resource_state.copy()
    if "observation" in scene_context:
        observation = enrich_observation(scene_context["observation"], scene_context.get("request_forecast"))
        scene_context = dict(scene_context, observation=observation)
        inputs.update(observation=observation, foreground=observation["current"]["bundle"])
    else:
        inputs.update(foreground=scene_context["foreground"], recently_visible=scene_context["recently_visible"])

    scene = understand_scene(scene_context)
    decision = decide_resources(scene, **inputs)
    return {"scene": scene, "intent": scene["task"], **decision}
