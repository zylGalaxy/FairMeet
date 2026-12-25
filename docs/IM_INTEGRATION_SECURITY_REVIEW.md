# FairMeet QQ / 微信接入的 GitHub 复用与安全审查

审查日期：2026-08-24

## 决策

FairMeet 不把通用 Codex CLI、文件工具或 Shell 权限直接暴露给群聊。平台层只负责认证、收消息和最终投递，消息先经过本地默认拒绝的归一化边界，再进入现有 `ConversationContext`、约束提取和确定性规划工具。

- QQ 首选腾讯官方 [qqbot-agent-sdk](https://github.com/tencent-connect/qqbot-agent-sdk)；它是 MIT 许可的 Python SDK，覆盖官方 WebSocket Gateway、OpenAPI、重连、会话恢复和 token 管理。FairMeet 复用其平台无关入站事件这一接口设计，不复制 SDK 的网络实现。
- “微信”安全路径限定为企业微信智能机器人，传输层首选企业微信团队的 [aibot-node-sdk](https://github.com/WecomTeam/aibot-node-sdk)；它是 MIT 许可的官方 Node.js SDK，使用 `wss://openws.work.weixin.qq.com` 长连接并提供认证、重连和回执。
- 个人微信没有找到同等安全、官方、适合群聊收发的开放接入。FairMeet 不采用 Hook、注入、读取微信数据库或代管个人登录态的方案。
- 2026-08-27 用户明确接受用专用 QQ 小号进行 NapCat 风险隔离试验，并先授权
  发送“缺失信息”提示，随后明确授权规划结果直接发送。两条路径分别由
  `--send-clarifications` 与 `--send-drafts` 启用，并检查 OneBot 回执。模型原始
  输出、provider 错误和任意工具结果不直接发送。NapCat 仍是
  仓库外的不可信 transport；此授权不改变许可结论，也不授权复制代码、接收
  登录态或开放其他 OneBot action/send 路径。

## 候选项目审查

| 项目 | 许可/通道 | 结论 | 主要原因 |
| --- | --- | --- | --- |
| [gl813788-byte/codex-qq-bot](https://github.com/gl813788-byte/codex-qq-bot) | GitHub 未识别许可证；QQ/OneBot + Codex App Server | 不复制代码 | 它是本次找到的最直接 Codex-QQ 实现，并展示了不可信通道边界、结构化输出、loopback、allowlist 等好设计；但仓库没有许可证，且通用 Codex 文件/Shell 能力、WebUI、长期记忆和远程管理远超 FairMeet 所需权限。只能参考公开架构思想，不能复用源码。 |
| [tencent-connect/qqbot-agent-sdk](https://github.com/tencent-connect/qqbot-agent-sdk) | MIT；QQ 官方机器人 | 选用其 SDK/契约 | Python、官方通道、平台事件归一化清楚；适合把 transport 留在 FairMeet 核心之外。上线时应固定版本和哈希，不直接跟随 `main`。 |
| [tencent-connect/botpy](https://github.com/tencent-connect/botpy) | MIT；QQ 官方机器人 | 备选 | 官方、成熟，但新 `qqbot-agent-sdk` 的边界更小，更接近本项目的 Agent 接入需求。 |
| [NapNeko/NapCatQQ](https://github.com/NapNeko/NapCatQQ) | 自定义 Limited Redistribution License；NTQQ/OneBot | 不内嵌、不派生 | 不是宽松开源许可，禁止未经授权使用/修改/商业使用；还是个人 QQ 协议侧实现。若官方 QQ 能力无法满足，只能把经单独风险接受的 OneBot 进程视为外部不可信 transport，不能把其登录态、二维码、cookie 或 token 放入 FairMeet。 |
| [langbot-app/LangBot](https://github.com/langbot-app/LangBot) | Apache-2.0；多平台 | 不引入整套框架 | QQ、企业微信和多模型支持完整，但引入 WebUI、插件市场、数据库和大量依赖，扩大供应链与数据面；FairMeet 已有确定性核心，使用薄适配器更合适。 |
| [AstrBotDevs/AstrBot](https://github.com/AstrBotDevs/AstrBot) | AGPL-3.0；多平台 | 不复制代码 | 功能成熟，但 AGPL 与 FairMeet 当前 MIT 分发方式需要额外合规评估；插件、面板和可选指标也增加攻击面。 |
| [WecomTeam/aibot-node-sdk](https://github.com/WecomTeam/aibot-node-sdk) | MIT；企业微信官方智能机器人 | 选用其 SDK/帧契约 | 官方长连接避免自建公网回调入口；凭据只需留在 transport 进程。FairMeet 当前只接受其文本帧，不接收文件、图片或主动推送。 |
| [lich0821/WeChatFerry](https://github.com/lich0821/WeChatFerry) | MIT；个人微信 Hook，仓库已归档 | 拒绝 | 涉及客户端 Hook、数据库查询、文件解密和个人账号控制；账号、客户端版本、隐私和维护风险均不符合本项目安全目标。 |

## 已实现的复用边界

`src/fairmeet/im.py` 采用 clean-room 实现，没有复制无许可证仓库代码。它只复用了官方 MIT SDK 已公开的平台字段契约和“raw event → platform-neutral event”的接口模式：

- QQ：只接受 `GROUP_AT_MESSAGE_CREATE` 和可显式放行的 `C2C_MESSAGE_CREATE` 文本事件。
- 企业微信：只接受 `aibot_msg_callback` 的 `text` 消息；群聊用 `chatid`，单聊用 `from.userid` 作为会话键。
- raw payload、`response_url`、企业标识、附件 URL、AES key、token 和 transport header 不进入领域对象。
- 会话白名单默认为空；私聊默认关闭；群聊最后一条消息必须触发 FairMeet。
- 单条文本默认最多 4096 字符，窗口默认最多 50 条，重复消息 ID 被拒绝。
- 归一化结果进入现有 `ConversationContext`；`QQShadowRuntime` 仍只产生未发送草稿。

## 上线安全门槛

1. **凭据隔离**：QQ `AppSecret`、企业微信 bot secret 只通过 transport 进程环境变量注入；不写入仓库、命令行参数、日志或聊天。
2. **最小权限**：transport 只能调用 FairMeet 的固定规划入口，不能调用任意 Codex 文件、Shell、浏览器或跨会话发送工具。
3. **网络隔离**：FairMeet 核心与 sidecar 只走 loopback 或 stdin/stdout；不开放 WebUI、公网 webhook、LAN 监听或临时隧道。
4. **默认拒绝**：真实 group/chat id 必须由本机环境配置加入白名单；错误信息和日志不得回显这些 id。
5. **数据最小化**：只把本轮必要的有界文本窗口交给提取模型。若使用云模型，需要明确告知群成员；成员标识先做本机稳定假名化，确定性路线与筛选继续留在本地。
6. **不处理附件**：第一版不下载图片、语音、文件、引用 URL 或富媒体。以后每种类型单独做大小、MIME、来源、解密、恶意内容和保留期审查。
7. **已授权发送**：`--send-clarifications` 发送固定缺失字段提示；
   `--send-drafts` 直接发送规划结果。两者都使用当前白名单群并验证平台回执。
   模型原始响应、provider 错误和任意工具结果不进入发送路径。
8. **供应链固定**：只从官方仓库/包源安装，固定发布版本与 lockfile，核对许可证和发布哈希；禁用第三方插件市场和运行时自动更新。
9. **账号隔离**：使用专用机器人账号/应用，不接入开发者个人 QQ、个人微信或主企业管理员账号。
10. **留存限制**：`write_run_record` 当前默认只写不含消息、身份、排名或草稿的
    最小 `audit.json`；只有明确选择 `replayable`/`--replayable-record` 才会保存
    原始消息和约束，且该模式禁止用于真实 transport。

## 风险与下一步

- 官方 QQ SDK 仓库较新，虽位于腾讯组织且为 MIT，生产采用前仍需固定具体 release，审计 token/session 持久化和附件下载默认值。
- 企业微信是“微信生态”的安全替代，不等于个人微信。若产品必须进入个人微信群，应保持人工 shadow 流程，不用 Hook 项目填补能力缺口。
- sidecar、DeepSeek V4 决策、澄清和规划回执路径均已实现；下一步是在现有测试
  群完成一次 `draft_ready` 的真实直接发送。
