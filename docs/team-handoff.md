# QuoteMem-team 团队交接

接手发布的同事想知道“网关改到哪天了，谁来发，凭什么改”。在 DeepSeek Harness 的**共享记忆 → 团队交接 → 最近决策**里点开一条记录，就能看见当前决定、变更原因、分工、历史版本和关联原话。只显示本房间对你可见的内容。

## 先在本机试一遍

需要 Python 3.12 或更高版本。试用包不包含虚拟环境，在解压后的目录运行下面的命令。安装依赖需要能访问包源，或有对应的本机包缓存。已经在独立环境中从仓库执行过 `python -m pip install .` 的用户可直接运行最后一行。

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install ./quotemem_team-*.whl
python -m quotemem_team.handoff_demo
```

在 macOS 上已安装 uv 的用户也可以用下面的命令复用这次测试的依赖版本。

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -c constraints-macos-py312.txt ./quotemem_team-*.whl
.venv/bin/python -m quotemem_team.handoff_demo
```

示例在本机随机端口启动服务，用两个独立的成员凭据、两段模拟对话和临时 HeavenBase 数据库走完以下流程。退出时删除示例数据。无需模型密钥，也不修改 DSH 配置。

1. Alice 提议周四发布网关。提案确认前，Bob 看不到这条团队决定。确认后，发布组只承担公布职责，执行负责人仍然空缺。
2. Alice 导入工程频道小李和测试频道小陈的原话。两人说了什么、谁导入了记录，分别保留。
3. 新的纪要把发布改到周五下午，列明原因与分工，并引用两个频道的原话。Alice 确认后，Bob 从最近决策点进交接，看到小梅负责、小陈复核、小周备份。按原版本的事件序号查询，仍能看到周四的计划。
4. 撤回测试依据后，下一次读取不再提供这条依赖它的决定。旧计划不会自动恢复。已经交付的聊天记录仍可能保留原文。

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
- 交接使用 QuoteMem 的来源绑定和 HeavenBase 的版本记录。发言人是导入标签，责任人来自已确认纪要中的明示字段。普通聊天不会自动分派任务。升级到数据库版本 20 后，新记录的有效期独立于可清理的事件日志。升级前已经清理掉的生效时间无法恢复。正式升级前请备份数据，并让服务端和本机维护命令使用同一版本。
