# cloud2 · 手机资源调度实验

`cloud2` 接收 `phone2` 的 v2 观测，调用 DeepSeek 推测用户意图和下一步活动，返回一次资源建议。当前手机的 `watch` 只记录建议和后续结果，不执行调度。意图判断和回切命中可用于分析，实际启动时延仍需单独测量。

## 从手机到三个 Agent

| 入口 | 数据流 |
| --- | --- |
| `POST /predict` | [HTTP 入口](src/server.py) → [phone2 协议校验与拆分](src/phone2.py) → [在线编排](src/orchestrator.py) → [场景理解](src/agents/scene.py) → [资源决策](src/agents/resources.py) |
| `POST /behavior` | [切换记录与规则匹配](src/revisits.py) → [行为归纳](src/agents/behavior.py) → 手机保存规则 |

三个 Agent 共用 [DeepSeek 客户端](src/invoke_llm.py)。手机负责选择近期轨迹、读取历史规则并核对先前预测。云端每次只使用请求携带的数据。

## Agent 3 和在线预测

[意图回放实验](experiments/README.md) 包含合成序列、未参与归纳的测试段、真实模型输出及评分命令。

在线 `POST /predict` 的 v2 请求可选带 `behavior_rules`。服务按刚离开的应用、刚进入的应用及已知页面检索匹配证据，再交给场景和资源 Agent。离线 `POST /behavior` 接收 `sessions` 和 `revisit_window_seconds`，每个会话是按 Unix 秒排序的切换记录数组，字段为 `From`、`Page`、`To`、`ToPage`、`At`。没有重复对照时返回 `{"rules":[]}`，无需调用模型。规则返回给手机保存，服务不建立个人记忆数据库。已启用的调试归档仍会保存发给模型的上下文与回复。两个接口均未实现身份认证，部署时应按实验访问范围配置入口权限。

## 在线预测如何利用上一轮结果

支持反馈的 v2 手机随请求发送 `feedback_window_ms=45000`。场景回复新增 `scene.check_next`，说明哪些后续观测有助于区分 `task` 和 `alternative`。资源回复新增 `considered_target`。对于 `none`，动作的 `target` 仍为空，但可以单独记录实际考虑过的保留候选；没有明确对象时两个字段都为空。旧客户端不声明此能力时沿用原接口。

后续请求可带 `prediction_feedback`。服务向场景 Agent 提供 `observation.prior_scene`，用原假设及来源页面对照后续轨迹；资源 Agent 另收到 `prior_resource`，包括旧动作、考虑对象、理由、窗口结果及相对回包时间。两个 Agent 都不会自动读取旧的云端调用归档。手机若跳过保留 A，后来 A 返回，这只说明错过了针对 A 的一次机会。当前是否保留 B 需要新的证据。Agent 3 的习惯归纳保持独立。

## 本地启动

在 `cloud2` 目录下运行。项目使用 uv 和 Python 3.12。在该目录的 `.env` 中配置三个变量，每行一个。

| 变量 | 用途 |
| --- | --- |
| `DEEPSEEK_API_URL` | API 基础地址。客户端会追加 `/chat/completions`。 |
| `DEEPSEEK_API_MODEL` | 本次实验使用的模型名。 |
| `DEEPSEEK_API_KEY` | DeepSeek API 密钥。 |

在 PowerShell 中启动服务并开启本地归档：

```powershell
$env:LLM_ARCHIVE_DIR = Join-Path $PWD 'llm-archive'
uv run --locked --env-file .env python -m src.server
```

装有 GNU Make 时，也可以运行 `make serve`。服务监听 `http://127.0.0.1:4056`，按 `Ctrl+C` 停止。

## 在 Linux 服务器上部署

服务器需要 Git、GNU Make、uv 和 tmux，并能访问配置的 DeepSeek API。uv 根据项目的 `.python-version` 和 `uv.lock` 准备运行环境。

### 1. 获取源码并配置环境

登录服务器，克隆仓库并创建配置文件。

```sh
git clone https://github.com/BlancheNef/cloud2.git ~/cloud2
cd ~/cloud2
touch .env && chmod 600 .env
```

用编辑器在项目根目录的 `.env` 中填写前表列出的三个变量，每行一个 `名称=值`。启动时由 uv 读取。

### 2. 用 Make 部署

在项目根目录运行：

```sh
make deploy
```

`make deploy` 先运行 `make test`，测试通过后创建名为 `cloud2` 的 tmux 后台会话，在其中运行 `make serve`。模型调用默认归档到项目的 `llm-archive/`。

用 `tmux attach -t cloud2` 查看服务输出。按 `Ctrl+B`，松开后按 `D` 可离开会话，服务会继续运行。在会话中按 `Ctrl+C` 可停止服务。更新代码或修改 `.env` 后，先停止服务，再运行 `make deploy`；服务器重启后也需重新运行。

### 3. 验证云端接口

`make deploy` 启动的服务监听 `0.0.0.0:4056`，接受所有 IPv4 网络接口上的连接。部署者可先在服务器上发一个空请求。收到 HTTP 400 和 `missing_fields` 表示预测入口已响应，此检查不调用模型。

```sh
curl -i -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:4056/predict
```

客户端使用服务器可达的 IP 或域名，例如 `http://server.example.com:4056/predict`。直连需要服务器防火墙和云安全组允许客户端访问 TCP 4056。部署者配置了 HTTPS 反向代理时，客户端使用代理提供的 HTTPS 地址。

## 用 phone2 的 v2 请求联调

[可直接发送的请求](tests/phone2.json) 使用合成数据。第 1 页记录了计算器按键和点击历史入口，第 2 页记录了上滑列表和底部上滑，第 3 页刚进入备忘录。触摸数字键只记录 `digit` 和次数。示例没有输入值、控件原文或截图。

在仓库根目录运行下列命令会实际调用模型。可以把 URL 替换为服务器地址。

```powershell
$predictUrl = 'http://127.0.0.1:4056/predict'
Invoke-RestMethod -Method Post -Uri $predictUrl -ContentType 'application/json; charset=utf-8' -InFile ./tests/phone2.json |
    ConvertTo-Json -Depth 8
```

在手机上将 `PHONE2_PREDICT_URL` 指向完整的 `/predict` 地址。`watch` 在应用切换或页面变化时异步请求。手机仅在显式配置 `PHONE2_INTERACTION_APPS` 的应用中尝试关联触摸与控件。没有该配置也可以预测。若要使用离线归纳，在手机上另设 `PHONE2_BEHAVIOR_DIR`。手机会用相同主机的 `/behavior` 刷新规则。

### 输入与证据边界

- `schema_version=2` 必填字段包括 `event`、`trajectory`、`current`、`recently_visible`、`installed` 和 `memory`。手机的 `watch` 还发送 `feedback_window_ms=45000`。未标版本的旧客户端仍走兼容入口。
- `trajectory` 最多 12 个已结束的页面。每段带 `visit_id`、包名、进入和离开原因、观测时长及 `activity`。页面可能缺测。`event.from_visit_id` 对应最后一段，`event.to_visit_id` 对应 `current.visit_id`。当前页不含未来的操作或停留时长。
- `activity.interaction_sequence` 可选，按时间顺序保留最后 24 组。每组只有手势 `action`、命中的类别 `target` 和连续次数 `count`。例如 `{"action":"tap","target":"history_entry","count":1}`。类别来自按下时的缓存布局，不能保证系统已执行操作。边缘手势需结合后续页面判断，序列缺失也不代表没有操作。序列只出现在近期已结束的页面。
- 手机和服务均限制请求和回复为 128 KiB。非法交互、页面原文字段、错误的事件关联会在模型调用前返回 HTTP 400。请求过大返回 413。模型调用失败、必要的场景字段缺失或回复过大返回 502。

| 在线 Agent | 实际输入 |
| --- | --- |
| 1 · 场景理解 | `observation` 包含事件、当前页、近期轨迹和可用的旧页面、归纳证据、旧场景假设。新版手机默认附加 `recent_task_context`，汇总连续应用停留和距上次离开的观测时长。 |
| 2 · 资源决策 | 相同的 `observation`、本次 `scene`、前台、候选列表及可用的回收窗口、上次建议和反馈。场景 Agent 看不到安装列表、内存和旧资源建议。 |

### 手机如何接收结果

`scene.task` 与顶层 `intent` 表示同一个目的假设。支持反馈时还包含 `scene.alternative`、`scene.check_next` 和顶层 `considered_target`。`action` 允许 `retain`、`prewarm`、`kill` 和 `none`。`none` 的 `target` 为空。若模型建议越界目标或当前前台，服务会返回 `none`。

`kill` 表示建议停止应用。v2 手机需显式提供 `kill_candidates`，且 `memory.reclaim.direct_scan_pages` 必须大于零。服务只向资源 Agent 提供其中已安装、近期可见、非当前前台且未被保护规则排除的包名。名单缺失时，旧客户端不会收到此建议。直接回收仅用于开放候选，Agent 还需判断任务是否结束以及中断风险。可在上面的合成请求中加入 `"kill_candidates":["demo.calc"]` 并将直接扫描页数改为正数测试。模型仍可选择 `none`。

手机只记录建议。对于 `kill`，`considered_target` 与 `target` 相同。若目标在回包后 45 秒内返回，下一轮反馈仍为 `returned_in_window`，回放报告单列为 `kill_return_risk`。完整窗口内未观察到返回记为 `kill_no_return_observed`，无法据此证明安全性或内存收益。

候选应用继续由服务端构造。从 `installed` 排除当前前台包得到 `prewarm_candidates`，再从 `recently_visible` 中筛出属于该集合的包作为 `retain_candidates`。在这个例子里，唯一可保留的候选是计算器。可选的 `last_decision.for_visit_id` 标明上次建议对应的停留，`execution_status = "not_executed"` 表示该建议只被记录。首次请求可以省略 `last_decision`。

v2 请求仍带有旧容量字段以兼容已部署的服务。这些字段以及 v1 的 `available_memory_mib` 均不会传给新版模型。Agent 2 收到的是 `memory.reclaim`，含实测时间窗 `window_ms`、直接回收扫描的页数 `direct_scan_pages` 和被淘汰后再次访问的文件页数 `file_refault_pages`。旧请求或采样失败时，省略模型输入中的整个 `memory`，仅依据行为及其他已有证据决策。这些都是整机信息，目标进程是否存活、其驻留成本和实际启动收益仍需独立观测。Agent 1 不接收这些数据。

## 查看模型调用归档

按上述方式启动后，打开本地 `cloud2/llm-archive/YYYY-MM-DD.jsonl`（UTC 日期）。用 `agent` 区分三个 Agent，用 `call_id` 配对同一次调用：

- `request` 在发送前写入。`payload.messages` 含实际系统提示词和发给模型的上下文。
- `result` 记录 `raw_response`、`http_status`、`elapsed_ms` 和 `error`。即使模型回复解析失败，仍可检查原始响应。

个人长期记忆由手机维护。开发阶段的归档会保存本次调用携带的个人上下文。归档写入进程的 `LLM_ARCHIVE_DIR` 所指目录；未设置时关闭。归档和 `.env` 已加入 Git 忽略规则。[llm_archive.py](src/llm_archive.py)

## 运行测试

```powershell
uv run --locked python -m unittest discover -s tests -v
```

也可以运行 `make test`。测试使用模拟模型回复，不消耗 API 额度。若相邻目录有 `phone2` 源码且已安装 Go，[跨端测试](tests/test_phone2.py) 会通过本机 HTTP 服务运行 Go 客户端，验证回切反馈、离线刷新和在线检索。缺少这些条件时仅跳过跨端测试。接口测试覆盖 v2 双 Agent 输入、旧客户端和无效请求。归档测试使用模拟响应，覆盖请求与结果配对、异常响应体、上游 HTTP 错误、并发超时和关闭归档。上面的 `POST /predict` 示例会实际调用 DeepSeek，可用于验证 HTTP 入口和在线编排。[test_llm_archive.py](tests/test_llm_archive.py)

## 多应用真机实验

v2 支持手机在请求顶层附带 `earlier_visits`。通过校验后，场景和资源 Agent 都在 `observation.earlier_visits` 看到相同的较早页面；这些页面不参与近期连续停留计算，不能用来推断习惯频率。每条记录的 `visit_id` 必须早于最近轨迹，`ended_ago_ms` 表示距该页面结束的时间。当次页面的 `page.structure` 和已结束页面的 `activity.sample_errors` 都是可选字段。旧端缺测时不补零。

[客厅游戏夜](experiments/playnight/README.md) 记录了一段连续的角色使用轨迹。可以对照实际应用切换、逐条意图评分和 45 秒内的重访，查看场景解释与资源建议是否分别成立。新版 `watch` 请求默认启用连续停留摘要，可用 `CLOUD2_TASK_CONTEXT=0` 关闭。`CLOUD2_ACTION_SEQUENCE=1` 额外启用旧实验的页面事件摘要。两个开关都不会移除手机实测的 `interaction_sequence`。
