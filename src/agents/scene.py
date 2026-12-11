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
区分界面允许的操作与确实观察到的行为。先解释最近一次转移，再考虑较早经历。
如果离开的任务可能未结束，给出有证据的延续或返回假设；也考虑这次是独立的新任务。
若 observation 含 revisit_evidence，计数只描述过去相似切换后的返回，不能据此断言用户目的。
补充 evidence（最相关的一项可观察线索）和 alternative（一种不同解释，证据不足可填未知）。
在 task 中也区分已知与推测。出现编辑器或拍摄界面不能证明已输入、保存或拍摄。
历史的 within_seconds 是每次离开后的观察窗口，matched.returns 是多次独立经历中返回的次数。

只返回一个 JSON 对象，格式示例：
{"context": "未知", "task": "未知", "activity": "未知", "next_activity": "未知", "evidence":"未知", "alternative":"未知"}
"""


def understand_scene(observation: dict[str, object]) -> dict[str, object]:
    """根据一条已在手机端过滤的观测，推测用户场景。"""
    prompt = SCENE_PROMPT
    obs = observation.get("observation", {})
    if (obs.get("current", {}).get("page", {}).get("structure") or
            any("sample_errors" in v.get("activity", {}) for v in obs.get("trajectory", []))):
        prompt += "\npage.structure 统计可见控件及可点击、可滚动节点数，控件出现不代表实际操作。sample_errors 是观测区间内失败的采样次数，不可把受遮挡的时长理解为连续操作。\n"
    if observation.get("observation", {}).get("earlier_visits"):
        prompt += """
earlier_visits 是这次观测会话中按应用挑出的较早页面，ended_ago_ms 表示它结束距今多久，各条之间可以有许多被省略的事件。
它们可以提示用户回来查证、继续工作或另开任务。不要据此推断用户一定写过或读过某段内容。
前一应用是当时观测的前台。页面结构与控件数量表示可用操作，不能证明点击、输入或保存。
"""
    if "recent_task_context" in observation.get("observation", {}):
        prompt += """
把 activity 用于可观察的当前操作，把 task 用于解释这串操作可能想办成的事情。
当不同应用中的页面操作能服务于同一件事时，提出一个具体到活动层面的关联假设；
当证据仅是两个应用先后出现时，把独立任务或走神保留为同样可能的解释。
同一应用前后两次打开也可能目的不同。无法看到搜索词、内容或输入数值，不要补造主题。
recent_task_context 只对连续可见的轨迹做聚合，当前页的最终时长仍未知。
不要用应用切换清单代替目的。如果用户从某个具体操作进入另一种工具，可用一句条件假设
解释这个工具能补上原任务的哪一步，并说明什么后续行为会削弱这个解释。若新页面只有
启动外壳，或系统浮层挡住操作，请直说当前证据无法区分。next_activity 优先写一个
可核对的近期活动，不要罗列页面上所有可点的控件。
"""
    if observation.get("request_forecast"):
        prompt += """
除原字段外，增加字符串 check_next。用可实际观测的换页、可见结构或前台切换，说明什么后续现象更支持 task、什么更支持 alternative。无法区分时写“未知”。
核对点须能用脱敏的控件结构或应用切换验证。不要要求读输入内容、算式、笔记或证明保存成功。
prior_scene 若存在，是手机保存的旧假设。只比较其 for_visit_id 之后已观测到的轨迹，在 task 或 evidence 中说明哪些解释得到支持、被削弱或仍无法区分。不可将旧预测当作事实。条件句描述的是检验方法，不能证明该事件将会发生。
"""
    scene = invoke_llm(prompt, observation, agent="scene")
    if observation.get("request_forecast"):
        for key in ("task","alternative","check_next"):
            if not isinstance(scene.get(key),str) or not scene[key].strip():
                raise ValueError("missing scene forecast field: " + key)
    return scene
