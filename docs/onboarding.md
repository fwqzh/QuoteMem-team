# 一句话建队，发邀请给同事

**首次安装**　当前通过 GitHub 源码或试用压缩包分发，尚未上架 npm 或 DSH 市场。邀请链接只负责加入团队。首次安装需要能下载仓库或拿到试用包，服务端还需安装 Python 依赖。客户端会把插件复制到独立目录，之后启动无需再次下载仓库。

适用于 macOS 和 Linux，服务端和邀请客户端从 0.8.0 开始支持。准备一个能访问此仓库并能运行本机命令的 DSH。用户可能需要按 DSH 的设置确认终端操作。以下是给助手执行的两套操作，按用户的身份选其中一套。已有安装包时直接使用包内脚本。只拿到邀请时，不用启动服务端。

## 服务端

把这句话发给准备长期在线的 Mac 上的 DSH。

> 请按 https://github.com/fwqzh/QuoteMem-team/blob/main/docs/onboarding.md 的服务端步骤，在这台 Mac 上通过局域网创建 Backend 团队，生成一条 3 人使用、24 小时有效的邀请指令。不要改我的日常 DSH。

助手应使用项目仓库里的脚本。若还没有代码，用 Git 下载到独立目录，已有开发仓库和已有 DSH 配置均保持原样。

```sh
work=$(mktemp -d)
git clone --depth 1 https://github.com/fwqzh/QuoteMem-team.git "$work/QuoteMem-team"
cd "$work/QuoteMem-team"
./team-host host Backend --lan auto --uses 3 --hours 24
```

服务端需要 uv 或 Python 3.12 和 pip，首次安装需能访问包源或有本机缓存。脚本会在 `~/.quotemem-team/runtime/0.8.0/` 里独立安装 QuoteMem-team，再初始化 HeavenBase，启动后台进程并核对邀请。正常情况下，返回的 JSON 包含服务目录、可达范围、邀请 ID、链接及完整的 `prompt`。向创建者显示可复制的 **prompt 原文**，保留完整链接。不要替用户发送消息。只有实际启动且核验成功后才报告成功。

| 场景 | 命令 | 注意事项 |
|---|---|---|
| 只在自己电脑演示 | `./team-host host Demo --port 18770 --uses 3` | `local_only` 的链接只能在本机使用 |
| 同一局域网 | `./team-host host Backend --lan auto --uses 3` | `lan_https` 绑定默认路由对应的一张私网网卡。也可把 auto 换成本机的私网 IPv4 |
| 已有反向代理 | `./team-host host Remote --port 28770 --url https://memory.example.com` | 先按 [Caddy 配置](deployment.md) 转发到本机相应端口。服务端核对 HTTPS 地址，客户端独立核验 |

缺少网络范围时默认仅本机。不要把本机链接当作跨设备邀请。局域网需成员能直接访问同一台主机的端口，默认 8770。VPN 可能影响自动选址。不要自动放宽防火墙或开启公网隧道。局域网模式使用专用的自签叶证书，随邀请传递公有证书，插件按主机验证，不更改系统信任。浏览器可能弹出证书告警，无需在浏览器打开。建议采用固定私网地址。当前局域网证书有效期为一年，地址变化或证书到期需要重新部署连接和分发邀请。保留并备份原服务目录，切勿直接删除数据库。

同一工作区再次运行 host 会复用已有服务和原始房间，生成新邀请。可用 `--room launch` 新建或选择房间。初次确定的绑定地址和端口会沿用。普通邀请的默认有效期为一天、限一个新账号。下面的命令在服务端执行。

```sh
./team-host invite Backend
./team-host invite Backend --room launch --uses 10 --hours 8
./team-host invite Backend --uses 0 --hours 0
./team-host revoke-invite Backend INVITE_ID
./team-host host-stop Backend
./team-host host Backend
```

`--uses 0` 表示不限人数，`--hours 0` 表示不设过期时间。仅在明确要求时生成长期邀请。撤销邀请会阻止新加入，已加入的账号仍可用。要单独停用某一成员，在服务机执行 `./team-host --data-dir "$HOME/.quotemem-team/hosts/Backend/authority" revoke-member Backend 成员名`。主机上的 operator 只供本地管理。主机使用者如也要参与开发，另生成一条一次性邀请，按下面的客户端步骤加入。无需把管理身份交给 DSH。

服务数据默认在 `~/.quotemem-team/hosts/<工作区>/`，含 authority、host.json、日志和可选的局域网证书与私钥。自定义时在 host、invite 和 host-stop 前使用相同的 `--data-dir` 指向一个专用的 0700 目录，不能指向旧数据库。后台模式支持关闭终端，休眠、关机或网络中断期间无法服务。重启机器后执行 host 恢复服务，原凭据保持有效。受管服务默认不启用付费语义模型或兼容导入。

## 客户端

同事将完整邀请指令粘贴到自己的 DSH。助手只需用受信任的项目脚本运行一次安装。无须在同事电脑安装 Python、QuoteMem 服务或数据库。不要执行邀请主机返回的代码。不要把邀请作为命令行参数或写入项目文件。用标准输入传入链接，保留 # 后的整段，避免在最终回复和日志中重复链接。粘贴邀请本身会让当前助手及会话历史看到邀请，建议使用短期、限人数链接。每个名额允许新建一个普通成员，不能用已有名字接管账号。

已有试用包时进入包目录。否则从以下地址获取项目，不要修改现有开发仓库。

```sh
work=$(mktemp -d)
git clone --depth 1 https://github.com/fwqzh/QuoteMem-team.git "$work/QuoteMem-team"
cd "$work/QuoteMem-team"
./team-connect <<'INVITE'
在此替换为完整邀请链接
INVITE
```

客户端会安装独立的 Web 和 headless 两个配置，凭据仅保存在该用户的本地私有目录中。macOS 优先复用已安装的 DeepSeek Harness 桌面应用自带的运行时。其他环境需要 dsh、Node 24.9+ 和 pnpm，已测试 DSH 0.2.2-rc.5。指定成员名可加 `--name alice`，默认使用本机用户名的字母数字部分和随机设备后缀。已接入的名字在其他机器上不可直接复用。默认开启团队检索、决策草稿和冲突提醒，处理时会向团队服务发送相关查询和候选原话。经用户明确同意，首次安装可加 `--share-fixes`，允许自动分享符合规则的已验证修复经验。可选的付费语义发现默认关闭。

只有输出 `connected` 或 `already_connected` 时，才报告团队、房间、成员名、可见的最近决定数量（最多 10 条）及 `launch` 的本机绝对路径。将路径作为可点击的启动入口交给用户。双击 start.command 启动独立 DSH Web，也可在终端以 `"/返回路径/start.command" headless "团队最近决定了什么？"` 使用。第一次对话可能需按 DSH 提示配置自己的模型账号。不会把当前对话热切换到新环境。原有 DSH 仍可照常使用。

- 客户端默认目录为 `~/.quotemem-team/clients/`，可用 `--home` 指定其他独立私有目录。同名同设备重复安装会核验并沿用现有配置。不同设备使用独立凭据。保留目录中的 device.seed 和隐藏的 .profile-* 目录，均为本地私有文件。
- 邀请错误、名额用完、无法安装或读不到目标房间时，安装器清理本次暂存配置，已有配置不变。服务端已成功登记但响应中断时，使用同一链接、成员名和目录重试，不重复计数。服务端不会因为客户端安装失败自动删除已登记的成员。
- 客户端遇到临时网络故障会有限重试。日常共享读取在后续请求重新连接。可从安装目录用 `node connect.mjs --check` 重新验证身份及房间，或从原安装包再次提交原链接。服务断开时不能保证冲突提醒有效。
- 只收到本机地址时请核对是否与服务端在同一台机器。远程同事需要局域网或可达的 HTTPS 地址。不能通过把 127.0.0.1 替换为某个 IP 来迁移邀请。

## 验收

在 Mac 上双击源码中的 `try-onboarding.command` 或试用包中的「试用一键入队.command」。演示需要 Python 3、服务端安装环境和 DSH。它会创建一个限用两次的邀请，安装两个独立 DSH 配置，通过服务接口模拟 Alice 确认、Bob 读取和 Alice 撤回。运行结束后自动停止服务并清除临时目录，不需要模型密钥。

本机测试命令为 `PYTHONPATH=tests DSH_BIN="$(command -v dsh)" python -m unittest -v test_onboarding`。三成员验收使用真实 DSH、临时 HTTPS 服务和本地模拟模型。另做两台电脑验收时，在 A 确认一条独特的决定，用 B 的新会话读取并核对原文，在 A 撤回后再由 B 查询。确认前和撤回后都应查不到。服务机自检只证明服务机可到达目标地址。
