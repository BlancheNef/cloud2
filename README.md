# cloud2 · 手机资源调度实验

`cloud2` 接收手机观测，调用 DeepSeek 推测用户接下来的活动，并给出资源调度建议。例如，用户从相机切到相册检查照片时，服务可能建议短时保留相机。手机负责在执行前核对当前状态。实验最终关注手机上的应用启动时延，意图预测和模型调用耗时用于分析过程。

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

## 发送一次预测请求

在客户端 PowerShell 中运行下面的例子，将 `$predictUrl` 替换为部署者提供的完整预测 URL。本机开发时可填 `http://127.0.0.1:4056/predict`。示例模拟一次没有个人历史的照片检查。手机端应先移除控件的 `text` 和 `hint`，只发送允许的结构线索，不采集截图。

```powershell
$predictUrl = 'http://server.example.com:4056/predict'
$body = @{
    foreground = 'demo.gallery'
    recently_visible = @('demo.camera', 'demo.gallery')
    installed = @('demo.camera', 'demo.gallery')
    available_memory_mib = 1800
    page = @{
        path = 'gallery/photoReview'
        nodes = @(@{ type = 'Image'; id = 'captured_photo_preview' })
    }
} | ConvertTo-Json -Depth 6

$result = Invoke-RestMethod -Method Post -Uri $predictUrl -ContentType 'application/json; charset=utf-8' -Body $body
$result | ConvertTo-Json -Depth 6
```

前四个字段必填。`page`、`database_page`、`touches_since_last_context`、`local_hour`、`personal_episodes` 和 `repeated_transitions` 可选。请求体上限为 128 KiB。

返回值中，`scene.next_activity` 是推测的下一步活动，`intent` 对应 `scene.task`。资源建议由 `action`、`target` 和 `reason` 表示。例如，`retain` 配合 `demo.camera` 表示建议短时保留相机。`prewarm` 表示预热目标应用，`none` 表示跳过本次调度，此时 `target` 为空字符串。

## 三个 Agent 如何协作

| Agent | 触发方式 | 职责 |
| --- | --- | --- |
| 1 · 场景理解 | 每次有效预测 | 根据当前页面、近期应用和可选的个人经历，推测场景、任务、当前活动与下一步活动。[scene.py](src/agents/scene.py) |
| 2 · 资源决策 | Agent 1 返回后 | 结合场景、可用内存和候选应用选择动作，并校验目标。没有可调度应用时直接返回 `none`。[resources.py](src/agents/resources.py) |
| 3 · 行为归纳 | 单独调用 Python 函数 `infer_behavior_patterns` | 从含 `From`、`Page`、`To`、`At`（Unix 秒）的历史切换中统计重访。调用方指定观察窗口 `revisit_window_seconds`；有候选规则时才调用模型，返回所选规律及其证据。[behavior.py](src/agents/behavior.py) |

`POST /predict` 只串联 Agent 1 和 2。阅读这条链路可从 HTTP 入口进入编排函数，再查看各 Agent 共用的 DeepSeek 客户端。[server.py](src/server.py) · [orchestrator.py](src/orchestrator.py) · [invoke_llm.py](src/invoke_llm.py)

## v2 请求与 Agent 输入设计

服务端支持 v2 和原有的未标版本请求。旧客户端可继续使用上面的[兼容请求示例](#发送一次预测请求)。升级顺序为先更新服务端，再更新手机端。缺少必填字段、版本不支持或 v2 停留编号无法对应本次事件时，服务返回 HTTP 400。

新版手机请求用 `schema_version: 2` 标识。服务端从请求顶层原样取出 `event`、`trajectory`、`current`，组装同一份 `observation` 传给两个在线 Agent。`trajectory` 按时间排列，每段已结束的停留包含应用、页面结构、进入和离开原因、观测时长和列表变化帧数。`event.from_visit_id` 指向刚结束的停留，`event.to_visit_id` 对应 `current.visit_id`，当前前台包名取自 `current.bundle`。

| 在线 Agent | 接收的输入 | 在知乎返回首页时如何使用 |
| --- | --- | --- |
| Agent 1 · 场景理解 | `observation` | 读取“知乎正文 → 计算器 → 知乎正文 → 知乎首页”的先后顺序。本次事件是最后一次应用内换页，可据此推测当前任务和下一步活动。 |
| Agent 2 · 资源决策 | 相同的 `observation`、Agent 1 本次输出的 `scene`、`memory`、`retain_candidates`、`prewarm_candidates`，以及可选的 `last_decision` | 核对用户离开计算器后又在知乎停留了 15.621 秒，并已返回首页。结合近期回收活动（如有）和上一条建议的执行状态，判断此时保留计算器是否仍有价值。 |

候选应用继续由服务端构造。从 `installed` 排除当前前台包得到 `prewarm_candidates`，再从 `recently_visible` 中筛出属于该集合的包作为 `retain_candidates`。在这个例子里，唯一可保留的候选是计算器。`last_decision.for_visit_id = 3` 表示上次建议针对切回知乎正文的那一段，`execution_status = "not_executed"` 表示该建议只被记录。首次请求可以省略 `last_decision`。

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

也可以运行 `make test`。接口测试覆盖 v2 双 Agent 输入、旧客户端和无效请求。归档测试使用模拟响应，覆盖请求与结果配对、异常响应体、上游 HTTP 错误、并发超时和关闭归档。上面的 `POST /predict` 示例会实际调用 DeepSeek，可用于验证 HTTP 入口和在线编排。[test_llm_archive.py](tests/test_llm_archive.py)

## 多应用真机实验

v2 支持手机在请求顶层附带 `earlier_visits`。通过校验后，场景和资源 Agent 都在 `observation.earlier_visits` 看到相同的较早页面；这些页面不参与近期连续停留计算，不能用来推断习惯频率。每条记录的 `visit_id` 必须早于最近轨迹，`ended_ago_ms` 表示距该页面结束的时间。当次页面的 `page.structure` 和已结束页面的 `activity.sample_errors` 都是可选字段。旧端缺测时不补零。

[客厅游戏夜](experiments/playnight/README.md) 记录了一段连续的角色使用轨迹。可以对照实际应用切换、逐条意图评分和 45 秒内的重访，查看场景解释与资源建议是否分别成立。实验开关默认关闭。
