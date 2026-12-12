# QuoteMem-team 团队交接

接手发布的同事想知道“网关改到哪天了，谁来发，凭什么改”。在 DeepSeek Harness 的**共享记忆 → 团队交接 → 最近决策**里点开一条记录，就能看见当前决定、变更原因、分工、历史版本和关联原话。只显示本房间对你可见的内容。

## 先在本机试一遍

需要 Python 3.12 或更高版本。试用包不包含虚拟环境，在解压后的目录运行下面的命令。安装依赖需要能访问包源，或有对应的本机包缓存。已经在独立环境中从仓库执行过 `python -m pip install .` 的用户可直接运行最后一行。

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install ./quotemem_team-*.whl
python -m quotemem_team.handoff_demo --interactive
```

在 macOS 上已安装 uv 的用户也可以用下面的命令复用这次测试的依赖版本。

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -c constraints-macos-py312.txt ./quotemem_team-*.whl
.venv/bin/python -m quotemem_team.handoff_demo --interactive
```

示例在本机随机端口启动服务，用两个独立的成员凭据、两段模拟对话和临时 HeavenBase 数据库走完以下流程。退出时删除示例数据。无需模型密钥，也不修改 DSH 配置。

1. Alice 提议周四发布网关。提案确认前，Bob 看不到这条团队决定。确认后，发布组只承担公布职责，执行负责人仍然空缺。
2. Alice 导入发布群四个人的消息。小李提议周六发，小林明确决定周五下午发，小陈说明延期原因，小梅补充分工。系统从后三条原话整理出一份仅 Alice 可见的交接草稿。
3. 按回车忽略草稿，周四的决定继续有效。输入 `y` 确认后，Bob 从最近决策点进交接，看到小梅负责、小陈复核、小周备份。按原版本的事件序号查询，仍能看到周四的计划。
4. 撤回测试依据后，下一次读取不再提供这条依赖它的决定。旧计划不会自动恢复。已经交付的聊天记录仍可能保留原文。

用 `--discover` 可以自动走完模拟确认分支。不带参数时运行手工关联两个频道的原版演示。

## 让 DeepSeek 从讨论中找出决定

要看多人意见怎样演变，在配置好下文的服务端密钥后，可先运行 `python -m quotemem_team.handoff_demo --changes --interactive`。它用五条模拟消息演示原计划、反对意见、改期和撤回。在 DSH 点**追踪变更**或输入 `/team-changes`。见[变更追踪的使用方法和评测](decision-changes.md)。

默认只运行本地规则。要体验语义发现，在隔离环境中设置 `TEAM_DECISION_MODEL_KEY`，再运行下面的命令。它会向百炼的 DeepSeek V4 Flash 发送两条模拟发言，可能产生费用。不要把密钥写进共享配置。

```sh
python -m quotemem_team.handoff_demo --semantic --interactive
```

在下方独立 DSH 试用流程中，给服务启动命令追加 `--decision-room launch`，并只在服务端设置密钥。用同一账号导入聊天后，在**共享记忆 → 待确认的决策**里点击**查找决策**，也可以输入 `/team-discover`。每次只扫描一批，成员确认前只有导入者能看到草稿。原始导入消息仍按房间权限共享。

详见 [语义发现的使用条件、数据范围和实测](semantic-decisions.md)。

## 把讨论整理成交接草稿

普通房间的导入人可以在 **共享记忆 → 待确认的决策** 查看目标房间、当前计划、新草稿和原话。核对后点**确认并共享**或**忽略**。发布后在**最近决策**查看。若对话已撤回、权限或版本发生变化，服务会在确认时再检查，过期草稿不会覆盖新决定。

| 输入 | 谁能看到 | 如何触发 |
| --- | --- | --- |
| 房间聊天 | 导入的原话已按房间权限共享。待确认草稿只给导入人看。 | 启用兼容接口后，新导入的 `/add` 消息自动检查。不会扫描历史库。 |
| DSH 用户消息 | 命中条件的原文会送到 Team 服务，候选在个人队列保留至处理。确认后原文和整理结果一起共享。 | 默认关闭。设置 `TEAM_HANDOFF_CAPTURE=1` 和 `TEAM_ROOM_ID` 后，在新的用户消息中识别短决策。 |
| 手动提交 | 提交者能在同一账号的其他客户端审核。 | 在 DSH、MCP 或 Pi 中明确要求调用 `memory_handoff_capture`，传入 `text` 和相应房间。 |

例如一个房间、一个会话、一次导入中的三条连续发言可以是

```text
【gateway-release】我们决定网关周五下午发布。
因为回归测试周五上午才能完成。
由小梅负责，小陈复核，小周备份。
```

- 中括号里的主题用于关联前后版本。没有主题时使用决定原文作为标识，改写后的消息可能产生另一条决定。需要跨频道或跨批次补证时使用下文的 `depends_on`。
- 本地规则识别中英文明确结论、原因和分工。导入时最多接续五条有明确字段的用户发言，遇到不相关的消息或助手发言即停止。没有明确负责人时不推断身份。多义表达可能漏检或误选，请先看原话。无需调用模型。
- 个人捕获仅处理单段、最多 1000 字符的用户消息。敏感词过滤无法识别所有私密数据，请只在允许发送给 Team 服务的对话中开启。开关仅控制新增的草稿流程，原有自动检索仍使用用户查询。关闭开关不会清除已有草稿。
- 同一成员的凭据可以处理自己的草稿。没有提供给模型直接确认草稿的工具。该流程依赖成员凭据，不能证明在点击时一定由人操作。受管理房间仍使用原有审核流程。

也可以用 `/team-drafts` 在 DSH 查看最近十条待处理草稿，或运行 `quotemem-team review-handoffs demo launch --url http://127.0.0.1:18770` 在终端输入对应成员凭据。输入 `confirm` 共享，`dismiss` 忽略，回车保留。处理后刷新即可查看更早的草稿。

## 在独立的 DSH 配置中试用

使用一个新目录和空闲端口。以下命令创建普通房间。已配置分享策略的房间继续走 `memory_room_intake`，直接提交交接会返回 `room_intake_required`，策略流程不会自动把聊天升级成决策。

```sh
trial_dir=$(mktemp -d)
data_dir="$trial_dir/team"
quotemem-team --data-dir "$data_dir" join demo --members alice:admin bob:member --url http://127.0.0.1:18770
quotemem-team --data-dir "$data_dir" room-create demo alice launch
quotemem-team --data-dir "$data_dir" room-add demo alice launch bob
quotemem-team --data-dir "$data_dir" serve --port 18770 --compat-workspace demo
```

`join` 输出每人的连接配置，每个成员只使用自己那一行。不要把凭据放进团队消息或插件包。服务只监听本机，跨机器部署需单独配置 HTTPS。仅使用交接工具时可省去 `--compat-workspace demo`，它用于启用 QuoteMem 兼容的 `/add` 和 `/search`。

在另一终端激活同一虚拟环境，使用隔离的 DSH 配置。每名成员各建一份。安装时和使用时都保留这些环境变量。下面的 CLI 流程使用 DSH 0.2.2-rc.5、Node 24 和 pnpm。

```sh
source .venv/bin/activate
profile_dir=$(mktemp -d)
export DSH_HOME="$profile_dir/dsh" DSH_AGENTS_HOME="$profile_dir/agents"
export TEAM_URL=http://127.0.0.1:18770 TEAM_WORKSPACE=demo TEAM_ROOM_ID=launch
# 在本机用对应成员的 token 设置 TEAM_TOKEN，再安装
dsh plugin --profile headless add --offline "$(quotemem-team dsh-bundle --native)"
```

在独立的桌面测试配置中，也可以通过 **Plugins → Add plugin** 选择解压目录下的 `dsh_native`，填入相同的四项连接配置。使用 DSH 的模型对话仍按自己的模型配置计费。Room 交接读写与最近决策列表不需要向量索引。

## 从一次真实交接开始

**记录人**可以把以下模拟纪要交给 DSH，明确允许按自报来源共享。

> 在 launch 房间用 memory_handoff_propose 创建 gateway-release 提案。来源为本周发布会纪要，允许本次使用自报来源。请逐字采用以下三行，等我在共享记忆面板确认。
>
> 决定：网关周四发布
>
> 原因：发布窗口已预留
>
> 公布人：发布组

在**共享记忆**检查原文、目标房间与版本，再点**确认**。直接提供的纪要属于自报来源。这里的确认表示成员认可该版本，无法证明被指派的人已接受工作。

**接手人**打开**最近决策**选择对应主题，也可以运行 `/team-handoff` 查看最近十条有效决定，或输入 `/team-handoff gateway-release`。如果没有写负责人，面板显示“尚未明确”。需要更新时，先取当前版本，再用同一标识和新的操作 ID 提交修订。出现版本冲突时重新查看当前决定。

**关联依据**需要把聊天导入同一房间。通过 `memory_state` 的 `speaker`、`session_id` 找到对应记录，将其 `revision_id` 传给提案的 `depends_on`。只有显式关联的原话才进入交接。这里的频道对应导入时给出的会话标识。没有自动连接企业聊天平台。

## 工具与 HTTP 接口

DSH、Pi 和 MCP 复用同一服务。Pi 需要配置 Room，MCP 需要显式提供 `room_id`。以下路径均相对 `/v1/workspaces/{workspace}`，使用 POST、Bearer 成员凭据和 JSON 请求体。

| 工具 | 路径 | 用途 |
| --- | --- | --- |
| `memory_handoff_capture` | `/handoffs/capture` | 提交 `room_id` 和单条 `text`。无候选时 `draft_id` 为空。 |
| 私人队列 | `/handoffs/drafts/list` | 传入 `room_id`，查看本人最新十条草稿。 |
| 确认或忽略 | `/handoffs/drafts/{draft_id}/confirm` 或 `/dismiss` | 请求体只能包含 `room_id`。服务重查原话和版本，以事务完成确认，重复点击返回同一结果。 |
| `memory_handoff` | `/handoffs/read` | 省略 `key` 列出最近十条有效决策的摘要。指定 `key` 返回当前决定、历史版本和最多十条直接关联的同房间原话。 |
| `memory_handoff_propose` | `/handoffs/propose` | 提交可核对的原文草稿。工具的 `operation_id` 对应 HTTP 的 `Idempotency-Key` 请求头，重试同一次提交时保持不变。 |
| `memory_state` | `/states` | 用 `principal` 查成员本人记录，或用 `speaker` 和 `session_id` 查导入的聊天，二者不混用。 |
| 面板确认 | `/memories/{revision_id}/confirm` | 原有确认机制。空 JSON 对象即可。 |

创建提案的请求体示例

```json
{
  "room_id": "launch",
  "key": "gateway-release",
  "source": "本周发布会纪要",
  "allow_declared": true,
  "record": "决定：网关周五下午发布\n原因：等待回归测试完成\n负责人：小梅\n复核人：小陈\n备份：小周"
}
```

- 每行一个字段。必填“决定”，可选“原因、负责人、复核人、备份、公布人”。也接受 Decision、Reason、Owner、Reviewer、Backup、Announcer。未知项留空时请省略整行。字段重复或格式无效会被拒绝。
- 已有原文证据可传 `evidence_id` 代替 `record` 与 `source`。只有明确同意使用自报来源时才传 `allow_declared: true`。更新时传 `expected_revision_id` 对应当前版本。
- 读取可传 `at_seq` 按事件序号回看。撤回与当前访问权限始终优先。指定标识时，`history_limit` 默认为 3，可设为 0 至 10。没有有效决定时 `current` 为 `null`。关联来源超过十条时 `support_truncated` 为真。
- 交接使用 QuoteMem 的来源绑定和 HeavenBase 的版本记录。发言人是导入标签，责任人来自已确认纪要中的明示字段。普通聊天不会自动分派任务。数据库版本 21 添加个人草稿队列。自版本 20 起，新记录的有效期独立于可清理的事件日志。升级前已经清理掉的生效时间无法恢复。正式升级前请备份数据，并让服务端和本机维护命令使用同一版本。

## 本地验证范围

这次在 GroupMemBench 数据版本 `461f00c` 上按每条消息独立检查，四个领域各 30,000 条。共触发 18 条候选，其中金融 9 条、医疗 4 条、制造 3 条、科技 2 条。复现命令为 `python -m examples.audit_decision_discovery /path/to/GroupMemBench`。脚本只读取原始对话，不读题目及答案，也不调用模型。

这是规则触发次数。缺少决策标注，无法由此推算准确率、漏检率或 715 题问答成绩。规则适合明确拍板的短语，隐含共识、跨天讨论、跨批次指代仍依赖人工整理。
