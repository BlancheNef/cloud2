"""Encode the last three observed foreground runs using only the request prefix."""
import re


# Generic UI landmarks only; a visible control does not establish that it was used.
LANDMARKS = (
    ("列表", r"notes?_list|notelist|listitem|list_item"),
    ("编辑器", r"editorcover|content_area_.*editor|richeditor"),
    ("播放器", r"playvideo|videoplayer|playingarea"),
    ("详情区", r"detailwrapper|detailmainscroll|detail_bottom_bar"),
    ("搜索区", r"searchfield|searchcomponent|search[_\.]bar"),
    ("键盘", r"keycode_|keypad"),
    ("权限提示", r"privacydeclare|permission_privacy"),
)


def action_sequence(observation):
    current = observation["current"]
    visits = [current]
    for visit in reversed(observation["trajectory"]):
        if visit["visit_id"] + 1 != visits[-1]["visit_id"]:
            break
        visits.append(visit)
    groups = []
    for v in reversed(visits):
        if not groups or groups[-1][0]["bundle"] != v["bundle"]:
            groups.append([])
        groups[-1].append(v)
    steps = []
    for group in groups[-3:]:
        for v in group:
            now = v is current
            p = v.get("page") or {}
            ids = " ".join(p.get("visible_control_ids", []))
            marks = [label for label, pattern in LANDMARKS if re.search(pattern, ids, re.I)]
            boundary = observation["event"]["type"] if now else v["entered_by"]
            kind = {"app_changed":"切入应用", "page_changed":"应用内换页",
                    "observation_started":"开始观测"}.get(boundary,"观测页面")
            step = {"观测":kind, "应用":v["bundle"], "页面编号":v["visit_id"]}
            if marks:
                step["可见结构"] = marks
            if not p:
                step["页面结构"] = "未获取"
            if not now:
                step["随后观测时长_ms"] = v["observed_duration_ms"]
                for key, label in (("list_moved_frames","列表移动帧"),("items_changed_frames","条目变化帧")):
                    if v["activity"].get(key,0):
                        step[label] = v["activity"][key]
            steps.append(step)
    result = {"按时间顺序的已观测事件":steps}
    if len(groups)>=3 and groups[-1][0]["bundle"] == groups[-3][0]["bundle"]:
        middle = groups[-2]
        result["最近一次已观测往返"] = {
            "离开后已返回的应用":current["bundle"],
            "中途应用":middle[0]["bundle"],
            "中途停留_ms":sum(v["observed_duration_ms"] for v in middle),
            "中途观测到的应用内换页次数":sum(v["entered_by"]=="page_changed" for v in middle),
        }
    return result
