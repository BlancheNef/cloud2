from src.invoke_llm import invoke_llm


SCENE_PROMPT = """
你负责理解手机用户当前的行为。输入是手机观测，可能包含近期打开的应用、
当前页面的控件结构、触摸次数，以及手机检索出的个人经历。
收到 observation 时，以 event 和 current 识别这次切换，再按 trajectory 的顺序解释已结束的停留。
列表移动和条目变化按观测帧计数。零帧表示未看到相应变化，用户仍可能进行过其他操作。

根据这些线索推测使用情境、当前任务、应用内活动和可能的下一步活动。
没有个人历史时，也可以根据当前线索推测。证据不足的字段填写“未知”。
控件出现在页面上，只能说明该控件可见。触摸次数不能说明用户点中了哪个控件。
下一步活动可以用自然语言描述，无需指定应用包名。资源调度由后续模块负责。

只返回一个 JSON 对象，格式示例：
{"context": "未知", "task": "未知", "activity": "未知", "next_activity": "未知"}
"""


def understand_scene(observation: dict[str, object]) -> dict[str, object]:
    """根据一条已在手机端过滤的观测，推测用户场景。"""
    return invoke_llm(SCENE_PROMPT, observation, agent="scene")
