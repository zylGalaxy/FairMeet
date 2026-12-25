# QQ 群聊 bot 与 FairMeet 接入调研

调研日期：2026-10-26，Asia/Shanghai。

范围：读取 GitHub 项目、作者文档和当前工作树，给出接入设计。没有安装第三方框架、
启动 QQ 服务、调用 DeepSeek/高德，或执行真实群聊验收。本次仅修改文档，不关闭审计问题。
本地 HEAD 为 `f81c3ef`，有大量既存修改与未跟踪实现；下文描述的是工作树，不是已提交版本。

后续实现更新：用户确认后已增加[可选时间的轻量约饭与近期预报](FLEXIBLE_MEAL_PLANNING_2026-10-26.md)。
下文代码对照表保留调研时快照；当前实现与测试范围以该报告和 AGENTS.md 为准。

## 结论

建议产品形态为“日常群聊 bot + FairMeet 约饭工具”。优先考察 AstrBot 作为聊天宿主，
保留 FairMeet 的规划核心和状态授权；如果核心诉求转为主动融入群聊、模仿群友交互，
再优先考虑 MaiBot。选型是依据接口与现有代码作出的判断，尚无本地集成运行证据。

当前 FairMeet 已有普通聊天能力，不能将工作描述为从零添加闲聊。真正需要补上的是
成熟的群聊交互、规划的两轮应用连接，以及框架与本地授权边界之间的适配。
换聊天框架不会自动解决路线、天气、餐厅约束和状态正确性问题。

## GitHub 上的几种实现

| 类型 / 代表 | 已核实的实现方式 | 对本项目的价值 |
|---|---|---|
| 轻量脚本：CikeSeven/deepseek-qqbot | FastAPI 接 OneBot 上报；按群保存对话；非 @ 消息记入上下文，@ 后用兼容 OpenAI 的客户端调用 DeepSeek，再发群消息 | 说明最基本收发与上下文链路很短；适合学习，不作为迁移目标 |
| 通用聊天与 Agent 平台：AstrBot | IM 适配器、模型 Provider、人格、上下文、插件；插件可注册 LLM 工具，并参与消息和模型生命周期 | 与“平时聊天，必要时调用约饭能力”的目标最贴近，优先候选 |
| 群友交互：MaiBot | 消息防抖、Planner 判断是否回应、发言频率控制；插件 Tool 和 MCP 可扩展外部能力 | 更贴近主动接话和群聊氛围，作为另一种产品取向 |
| 开发框架：NoneBot2 | Python 异步机器人框架，以适配器和插件组织消息处理 | 适合自主控制开发，但聊天人格、模型会话、记忆等仍需自己组装 |

依据：[轻量脚本入口](https://github.com/CikeSeven/deepseek-qqbot/blob/d854f54026144b80843714dda3fc53996c5def0b/app/bot.py)、
[聊天实现](https://github.com/CikeSeven/deepseek-qqbot/blob/d854f54026144b80843714dda3fc53996c5def0b/app/services/chat_service.py)、
[AstrBot 仓库](https://github.com/AstrBotDevs/AstrBot/tree/832fc6d98ac25facd54b07424c16067435c118e6)、
[工具开发](https://docs.astrbot.app/dev/star/guides/ai.html)、
[MaiBot 接话机制](https://docs.mai-mai.org/faq/chat-and-reply)、
[MaiBot 插件](https://docs.mai-mai.org/plugin/)、
[NoneBot2](https://github.com/nonebot/nonebot2)。

轻量脚本有一些不能照搬的细节：示例入口记录原始事件；非 @ 消息被配上一条并未实际发送的
assistant 回复；聊天实现使用同步模型客户端。这里只借鉴结构，不复用这些行为，也不能从
该脚本的旧模型名或注释推断当前 DeepSeek API 能力。

快照：AstrBot `832fc6d98ac25facd54b07424c16067435c118e6`，MaiBot
`062d45cf8bd4272ac57d7ec03fcf405e5a458211`，轻量脚本
`d854f54026144b80843714dda3fc53996c5def0b`。作者文档会继续更新，实施时应锁定目标版本。
仓库元数据显示 AstrBot 为 AGPL-3.0、MaiBot 为 GPL-3.0；本次未复制第三方实现代码。

## QQ 接入与聊天框架是不同的层

常见链路是：QQ 接入端 → OneBot 消息 → 聊天宿主 → DeepSeek → 工具 → 发送回复。
DeepSeek 提供语言能力；QQ 登录、事件接收、群身份和发送由接入端及适配器负责。

项目当前运营接入是 renka-bot 的 OneBot v11 边界。调研其他项目用到 LLOneBot/NapCat，
不意味着本项目需要更换接入端。renka-bot 与目标 AstrBot 版本的事件和 action 兼容性仍需
实际验证，不能仅凭双方都声称 OneBot 就宣布兼容。

腾讯也提供[官方 Python SDK 的群 @ 回复示例](https://github.com/tencent-connect/botpy/blob/master/examples/demo_group_reply_file.py)。
这是另一条接入路线；该示例不证明能收到普通群消息或任意历史，不能直接替代当前上下文来源。

## 当前代码逐项对照

| 能力 | 当前工作树证据 | 实际边界 |
|---|---|---|
| 日常闲聊、问答、总结 | `src/fairmeet/deepseek.py` 的 `SYSTEM_PROMPT`；`decision.py` 的 `RESPOND`；`shadow.py` 的回复分支 | 已有实现；提示词明确 @ 不等于约饭 |
| 同群上下文与历史 | `im.py`、`conversation.py`、`onebot_sidecar.py` | 直接 @ 才触发；默认预览 12 条、分页 50 条、最多 500 条/7 天；不是完整 QQ 历史 |
| 群友人设与回复 | `deepseek.py`、`onebot_shadow.py` | 有猫系群友提示词和回复通道；源码默认不发送，实际运行开关本次未检查 |
| 身份与记忆 | `deepseek.py::_pseudonymized_context`、`memory.py` | 身份假名化；记忆仅限地点、菜系和禁忌；AUD-04 等问题仍开放 |
| 地铁商圈推荐 | `onebot_shadow_cli.py::build_service`、`shadow.py::process` | 应用注入 DeepSeek、L1 和惰性天气；不等于完整实时路线服务 |
| 混合交通 | `routing/mixed.py`、`coordinator.py` | 组件存在；现有应用的 Taxi 分支仍返回 `needs_live_routing`；全 Taxi 另有未完成条件 |
| 选择商圈后查店 | `coordinator.py`、`shadow.py::process_area_selection` | 有组件和约束校验，尚未接入 `OneBotShadowApplication`；模型决策也缺少类型化选择字段 |
| 发送确认 | `onebot_sidecar.py::_accept_action_response` | 有 OneBot action 回执处理；当前回调只有 kind/bool，尚未绑定具体排名/草稿的协调器转换 |
| 两轮验收 | `tests/test_onebot_two_turn_acceptance.py` | 直接调用协调器并模拟 ack；没有经过应用模型决策与 OneBot 收发链路 |

上述为静态核查。本次没有重新运行测试，不把 9 月的 156 项历史结果算作本次验证。
现有审计 [FLOW-01、AUD-01 至 AUD-05 等](CODE_FRAMEWORK_AUDIT_2026-09-12.md)继续有效。

## 推荐目标结构

```text
QQ 群
  ↕
renka-bot / OneBot v11
  ↕
AstrBot + 薄适配插件
  ├─ 普通聊天：群内有限上下文 → DeepSeek → 简短回复
  └─ 约饭意图：FairMeet 工具
        ├─ 约束提取、澄清、确认当前出发地
        ├─ PlanningCoordinator → L1 / Geocoder / Transit / Driving
        ├─ 生成区域排名 → 发送 → 成功回执绑定排名
        └─ 明确选区域 → 校验状态 → POI → 餐厅草稿 → 发送回执
```

这是目标结构，不是当前已运行架构。一个入口负责群消息和最终发送；迁移后原有 sidecar
不同时对同一消息独立回复。聊天宿主负责普通聊天，FairMeet 保留结构化规划与事实边界。
不让每句闲聊都再进入一遍完整 FairMeet 聊天模型；约饭确需独立结构化提取时，单独计入预算。

### 薄插件需要做的具体适配

1. **上下文与身份。** 从真实事件取得机器人实例、群、发送人和消息 ID，生成有界
   `ConversationContext`。参与者逐条保留，模型侧继续假名化；群 ID 不由模型自由填写。
   约饭状态按机器人实例/群/规划上下文隔离，个人长期记忆单独校验所有者。
2. **群聊内容。** 同群背景消息可供理解，实际触发消息仍单独标记。AstrBot 的
   [会话隔离和群聊上下文配置](https://docs.astrbot.app/dev/astrbot-config.html)
   需要显式检查；多人约饭不能变成互不相通的个人会话。其文档描述的群记录注入涉及系统提示词，
   本项目应在输入适配中保留“不可信群消息”的数据边界，并核查实际请求内容。
3. **工具接口。** 可先设计为 `plan_meal`、`select_ranked_areas`、`get_meal_status`
   和 `cancel_meal`。这些是拟议接口，不是现有函数。查店必须先验证服务器保存的排名和
   用户选择证据，不直接暴露绕过批准的 POI 工具；模型传 `approved=true` 不能独立构成授权。
4. **排名与批准。** 模型理解“第二个”“徐家汇那个”等语义，服务端绑定当前群、
   规划上下文、排名版本、有效期、约束指纹和源消息。闲聊提到地名不算批准；约束变更先重排。
   当前 `RankedAreaSelection` 一次选一个 ordinal，多区域批准还需另行扩展原子校验。
5. **发送与回执。** 协调器继续区分生成和发送确认。AstrBot 当前
   [OneBot 发送封装](https://github.com/AstrBotDevs/AstrBot/blob/832fc6d98ac25facd54b07424c16067435c118e6/astrbot/core/platform/sources/aiocqhttp/aiocqhttp_message_event.py)
   会 await 底层发送，但返回类型为 None，未向上返回 action 的 message_id。
   插件需要专门适配可关联的发送结果；不能把工具返回文本、进入发送钩子或用户已读混为一谈。
6. **调度与容量。** 保持读消息/回执与慢规划分离，每群串行、跨群有限并发；设置队列、
   单轮调用数、字符、deadline 和去重上限。采用宿主不自动关闭 AUD-01/02/05。

早期可采用同一 Python 环境的插件调用；独立服务或 MCP 是后续部署选择。
MCP 本身不会自动提供可信 QQ 群身份、选择证据或发送回执，仍需上述适配。
框架负责语言交互，工具负责事实；聊天模型二次表述时也要避免把未知营业/座位/禁忌兼容性
改写成确定承诺。

## 交互目标与验收

目标体验：平时 @ 能聊天、回答、总结；明确约饭才收集必要信息并规划；可在规划期间聊别的，
回到“刚才第二个商圈”仍引用正确状态；“取消这次”结束规划，“重新来”不沿用旧批准。
这些是产品验收目标，不是现成功能声明。

当前先保留直接 @ 触发。引用回复、名字唤醒、连续对话窗口和低频主动插话可分阶段扩展，
需显式设置触发策略，不能通过放开所有群消息到工具层实现。无需第一版就学习全群人格或长期保存所有聊天。

| 场景 | 验收条件 |
|---|---|
| 日常聊天、问答、总结 | 正确识别人和上下文；零路线、天气、POI 调用；无约饭菜单式追问 |
| 缺信息的约饭 | 只问缺项，当前出发地未确认不套用历史位置 |
| 地铁 + Taxi 两轮规划 | 先排名并得到 action 成功回执；同群选择后才调用 POI；不偷换模式 |
| 排名未确认、过期、跨群、约束变化 | 明确拒绝旧选择，零 POI；失败状态不伪装为已完成 |
| 慢模型期间新消息/回执 | 能持续收取；按群顺序处理；不重复发送，不提交过期工作 |
| 普通聊天插入、取消、重开 | 不丢失有效规划，不复活已取消批准，不串群 |
| 重启 | 后续持久化补丁完成前明确说明状态丢失；完成后按群恢复可验证状态 |
| 真实专用试点群 | 区分模型输出、外部工具结果、平台发送成功与用户确认；取得两轮实测证据 |

## 单一下一步

先按现有 AGENTS 的顺序，在小补丁中将 `PlanningCoordinator` 接到
`OneBotShadowApplication`：扩展模型的区域选择契约、注入混合路线与 POI、丰富发送回执关联，
增加实际经过应用入口的假 provider 两轮验收，同时保证 RESPOND/READ_MORE/纯记忆零事实工具调用。

这个转换契约固定后，再增加 AstrBot 薄插件；持久化状态随后独立实现。
天气、记忆和必要 CI 修复仍可按原审计独立推进。两轮线下和真实群验收分别记录，
不因框架已支持聊天或组件测试存在就宣布完整约饭 bot 已完成。
