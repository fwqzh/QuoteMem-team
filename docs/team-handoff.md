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

## 自动积累修复经验

### 在输入框上方核对记忆

0.6.0 的原生 DSH 图形插件会在对话输入框上方主动显示卡片，不抢输入焦点。先按下文配置独立房间并打开自动积累开关。Mac 试用包中的「记忆提醒演示.html」也可以离线打开，预览六种场景。演示复用真实卡片界面，成员操作和查询结果为模拟，不写文件或发送请求。

- 测试通过并已共享时，可点「撤回」。点「关闭」只收起通知。
- 需要确认时，点「核对内容」。有旧版时会同时显示新旧内容。可以确认、忽略、稍后处理或仅存本机。修复经验可编辑后预览，问题主题必须保持不变。决策原话不能在这里改写。遇到其他成员的修法时，仅原作者或管理员可替换。过期草稿会被拒绝。
- 摘要不完整但有修复迹象时，先显示本地提醒。命中敏感词时清空整行可疑内容。用户提问本身命中时，三行都留空。点击「提交个人草稿」前，卡片里的摘要不会提交给 Team。提交后仍要确认才能共享。明确说“不要分享”时不提醒。
- 「仅存本机」会把你核对过的文字写到运行 DSH 的主机，目录为 `$DSH_HOME/quotemem-private/`，未设置时使用 `~/.dsh/quotemem-private/`。文件为明文，创建权限 0600，不自动加入模型检索。若此前已有服务端个人草稿，会尝试忽略该草稿，失败会保留提示。这个动作无法收回已经发送的内容。
- 「稍后」把卡片折叠到本次会话的「记忆提醒」按钮。插件最多保留最近 10 张提醒。未确认的服务端草稿也可在原有面板查看。自动提醒仅针对当前 DSH 会话，其他设备和批量导入的草稿仍需打开面板。命令行没有图形卡片。

卡片的会话事件只含类型、房间和标识。临时预填内容仅在进程内保留，重启后可能需要重新填写。DSH 本身仍按其配置把用户提问发送给答题模型，并可能保存原对话和手动预览的命令结果。若在模型回答中才检测到敏感信息，之前的普通检索请求已经完成。规则无法识别所有隐私，请勿把原始凭据写入摘要。

### 本机服务演示

在独立环境执行 `python -m quotemem_team.handoff_demo --lessons --interactive`。Mac 试用包也可以双击「试用自动记忆.command」。演示用模拟的 DSH 摘要调用本机团队服务。你来选择是否接受第二种修法，观察 Bob 的查询结果如何变化。退出后自动删除临时库，无需模型密钥。

真实开发中，Alice 让 DSH 修复缓存问题。DSH 通过编辑工具修改代码，再运行测试。插件会提示当前模型用三行普通文本结束回答，用户不用另写总结或说“记住这个”。例如

```text
问题：网关缓存重复命中
修复：查询前去掉键两端的空格
验证：回归测试通过
```

插件只在本轮有成功的文件编辑、随后有识别出的前台测试通过、回答正常结束且摘要符合要求时尝试自动共享。Bob 下一次在同一房间问相关问题时，DSH 可在回答前召回这条经验。它作为一条带适用条件的观察记录保存，不进入正式决策列表。可以从「共享记忆」撤回，查看回执。撤回无法收回已经交给模型的上下文。

| 开发中遇到的情况 | 插件怎么处理 |
| --- | --- |
| 首次出现的普通修复，摘要和测试结果一致 | 写入当前房间，保留作者和三行摘要。 |
| 同一问题、同一修法再次上报 | 保留原版本。撤回后，同一问题不会自动重新发布。 |
| 同一问题出现不同修法 | 旧版保持有效。新修法只进入上报者的草稿。原作者或管理员才能确认替换，其他成员需要联系原作者。 |
| 有编辑和摘要，但测试情况不明确、涉及上线或权限等 | 先进入个人草稿。查看上下文后再确认或忽略。 |
| 用户明确说“最终决定……” | 单独提取为个人决策草稿。发布前需要人确认。 |
| 未识别出摘要、任务被打断、回答截断、疑似密钥或用户说“不要分享” | 跳过本轮自动修复记录。 |

**开启方式**　按下文完成独立 DSH 配置，使用 0.6.0 或更新的服务和原生插件。在测试配置里设置 `TEAM_ROOM_ID=launch` 和 `TEAM_AUTO_LESSONS=1` 后启动 DSH。每个项目使用对应的配置和房间。两项都要设置，普通房间才支持自动共享。已经配置专门审核流程的房间继续走原有流程。将 `TEAM_AUTO_LESSONS` 取消或设为 `0` 并重启即可关闭。若只需要提取用户决策草稿，单独打开 `TEAM_HANDOFF_CAPTURE=1`。

**查看结果**　输入 `/team-auto-status` 查看当前会话最近一次上报结果。常见状态有 `shared`（已共享）、`pending`（待确认）、`duplicate`（已存在）、`withdrawn`（已撤回）、`idle`（尚未上报）、`disabled`（未启用）、`unavailable`（未能确认服务写入）。网络故障不会中断开发，也不会在本机缓存正文重发。用 `/team-drafts` 或「共享记忆 → 待确认的决策和修复经验」查看个人草稿。命令行也可以用 `/team-accept-draft <id>` 或 `/team-dismiss-draft <id>`。

**数据范围**　新增的 `POST /v1/workspaces/{workspace}/lessons/capture` 只接收房间、三行摘要、测试工具类别和可选的审阅标记。原始 diff、推理和测试日志不随此请求发送。开启此功能同时开启短决策草稿采集，命中的用户原话会发给团队服务。普通查询仍会发送给团队服务。开启上述任一采集开关后，若用户本轮消息命中敏感或拒绝共享规则，插件会跳过本轮的自动检索和采集。敏感词过滤可能漏判，请只在适合共享的独立项目里启用。插件没有增加单独的模型请求，提示和摘要仍会占用当前模型的 token。

**识别范围**　DSH 的 `edit`、`write` 和 `str_replace_editor` 编辑可触发提示。支持识别部分直接运行的 pytest、unittest、node --test、npm test、go test 和 cargo test 命令。并行修改、复杂脚本、日志截断或测试后再调用其他工具，都可能转为人工确认。没有三行摘要时不会自动补写。服务信任已授权客户端报告的测试类别，不独立重跑测试，也无法判定用例是否覆盖了该问题。去重按房间和规范化后的问题文字匹配，同义改写可能被当作另一个问题。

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
