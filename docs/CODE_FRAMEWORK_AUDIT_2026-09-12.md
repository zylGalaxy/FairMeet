# FairMeet 代码框架审计 — 2026-09-12

## 结论与范围

当前状态是**组件能力较完整，OneBot 两轮规划闭环未完成，长期运行可靠性尚未验收**。
原审计与同日复核已合并到本报告；不再保留一套正文结论和另一套补充修正。

- 范围：领域/provider、Amap、L1、混合出行、餐厅、DeepSeek、OneBot、历史记忆、评测与工程化。
- 基线：审计工作区 HEAD 为 f81c3ef，main 上存在大量未提交/未跟踪实现。本报告覆盖工作区，不仅是该提交；原审计记录本地 origin/main 同为该值，未据此声称远端实时状态。
- 方法：代码/测试/文档对照、离线回归、合成数据探针。未执行真实 DeepSeek、Amap 或 QQ 调用，未访问实际记忆库。
- 本轮文档整理：合并重复项、明确证据与验收，未修改业务代码，未关闭实现问题。
- 状态维护：AGENTS.md 负责当前任务规则和 roadmap；本报告负责问题证据和关闭条件。

### 优先级与证据约定

- **产品阻塞**：目标链路尚未实现，不等同于紧急安全事故；不再标为 P0。
- **P1**：影响约束正确性、状态完整性或在线可用性，扩大 live 使用前应处理。
- **P2**：候选质量、工程可复现性与维护性；基础 CI 可提前建设。
- **探针复现**：合成输入实际触发了指定行为；不代表已验证真实业务发生率。
- **静态确认**：代码分支/字段足以确认缺口；尚无相应故障注入或 live 复现。
- **待验证风险**：需要基准或专项测试确认影响，不能写成已发生事故。

所有 FLOW/AUD/EVAL/ENG 条目当前均为**开放**。关闭时补修复版本、回归测试、命令和结果；
代码存在、文档更新或既有测试全绿都不足以关闭条目。

## 验证记录

| 检查 | 已有证据 | 边界 |
|---|---|---|
| uv sync --locked | 同日复核通过 | 锁定环境可用 |
| 完整 unittest | 同日复核 156/156，7.005 秒；初审约 7.6 秒 | 未覆盖下列新增故障 |
| L1 新鲜度 | 初审 fresh，405 站 | 仅配置日期阈值，不证明拓扑正确或实时运营 |
| fairmeet / fairmeet-demo / fairmeet-qq-shadow --no-record | 初审三项退出码 0 | 源码 checkout 冒烟，不是 wheel 验收 |
| git diff --check | 初审及复核通过，存在 LF→CRLF 提示 | 不验证未跟踪文件内容，也不是语义检查 |
| 合成探针 | 雨雪识别、记忆遮蔽/部分提交、NaN 接受已复现 | 临时数据库自动清理，未使用真实数据 |
| 实时调用、并发压测、wheel 安装 | 未执行 | 不作通过声明 |

代码变更后的复验命令（从仓库根目录执行）：

```powershell
uv sync --locked
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe scripts/check_metro_snapshot.py
git diff --check
```

文档整理只需检查链接、编号、状态一致性和差异；不得把本节历史结果写成此次重新执行。

## 架构与真实调用链

| 层 | 主要位置 | 当前边界 |
|---|---|---|
| 领域与契约 | models.py、providers.py | 确定性数据对象；数值/事实边界仍有缺口 |
| 事实适配 | amap.py | Geocoding、Transit、Driving、Weather、POI 归一化 |
| 路由与排序 | cache/、routing/、planner.py、ranker.py | L1 粗排、混合路由和解释性输出 |
| 模型决策 | conversation.py、decision.py、deepseek.py | 自然聊天、伪名化、类型化决策 |
| 应用编排 | shadow.py、onebot_shadow.py、onebot_shadow_cli.py | 当前 OneBot 仅接 DeepSeek + L1 + Weather |
| 输入与状态 | im.py、onebot_sidecar.py、memory.py | 授权、收发、历史与本地记忆 |
| 实验 | evaluation/、scripts/、tests/ | 校准/fixture 不能代替生产入口验收 |

继续沿现有分层小步修复，不进行广泛重构。LLM 解释选择语义，本地代码校验身份、约束、
排名引用、批准与副作用；不能靠加长 prompt 替代缺失的编排状态。

## FLOW-01：OneBot 两轮产品链路未闭环

2026-11-03 补充：独立 Aurabot 饭局入口已接通 L1 排名、自然选区决策接口、
POI 授权与宿主发送/回读，并有合成多轮回放。见[实现记录](AURABOT_MEAL_SESSION_IMPLEMENTATION_2026-11-03.md)。
旧 OneBotShadowApplication 和实时混合路由入口未因此接通，真实群多轮验收未完成；
本条 FLOW-01 保持开放，不能用 Aurabot 的组件/合成证据替代原验收。

**产品阻塞 · 静态确认**

证据：onebot_shadow_cli.py 的应用构建只注入 AmapWeather；shadow.py 的 Taxi 分支返回
needs_live_routing；process_area_selection 未连接 OneBot 后续触发；AgentDecision 缺少明确的
前轮商圈选择动作。rank_mixed_with_l1 要求至少一位 Metro 参与者，全 Taxi 仍不支持。

建议增加按群管理的协调器接口（PlanningCoordinator 是建议名），持有 planning_context_id、
约束快照、排名 ID/版本、生成/ack 状态、有效期、选择结果与 provider 时间。通过类型化选择动作
连接 Geocoder、Transit、Driving、POI；RESPOND、READ_MORE 和纯记忆操作保持事实工具惰性调用。

**第一条验收：**同群两人，Metro/Taxi 各一人；首轮获得并保存 Top-K，模拟发送 ack；
第二轮自然选择“第二个商圈”，本地验证引用与批准后才查 POI，生成餐厅草稿并模拟 ack。
同时验证未批准零 POI、Taxi 不被换成 Metro、跨群/过期/未知排名拒绝、
参与者或约束改变使旧选择失效、未 ack 的结果不被默认视为用户已见。
provider 失败必须输出明确的不可用状态，不能填入虚构路线或餐厅数据。
全 Taxi 加独立验收，不把“两人混合通过”扩写成所有模式均通过。

## P1：状态与运行可靠性

### AUD-01：读取循环被规划阻塞

**静态确认**：onebot_sidecar.py 的 handle_connection 在读循环中等待 on_context 和发送；
应用级 heartbeat/receipt 不能及时被消费，max_queue 为 4。不是声称协议层 ping 一定停止。

**修复与验收**：解耦持续读帧与有界规划队列；每群串行、跨群有限并发。
测试慢模型下突发消息、heartbeat/receipt、队列满、断连和取消。
asyncio.to_thread 的等待被取消不等于后台线程已停止；超时后不得继续提交过期状态或发送旧回复。

### AUD-02：发送生命周期与去重不完整

**静态确认**：_reply_triggers、_pending_echoes、_pending_replies 无 TTL/容量；
send 前已标记，异常后可能无法重试；重启丢失内存去重。reply_key 仅含 kind/message_id，
应验证群作用域，不能依赖消息 ID 在所有群全局唯一。

**修复与验收**：明确 at-most-once 或有界重试语义，区分发送失败、ack 丢失与明确 failed ack。
加入群/会话绑定、pending 回收、连接代次与重复回执处理；测发送异常、重连、重启、
同 ID 跨群、ack 延迟/丢失、上限。不能将 ack 丢失简单等同于未发送并无限重试。

### AUD-03：上下文边界过早提交

**静态确认**：onebot_shadow.py 的 _process 在二次 predict 成功前写 context_boundary；
失败重启后仍可能按该边界截断历史。

**修复与验收**：内存候选边界与持久化提交分离，明确最终决策/状态成功的提交点。
二次模型失败、规划失败、重启时不加载未提交候选；成功时边界稳定且跨群隔离。

### AUD-04：记忆部分提交、禁忌被遮蔽及容量无界

**探针复现**：
1. 两条操作中第一条有效、第二条 owner 越权；apply 抛错后第一条仍在数据库。
2. 默认配置写入 30 个不同 location 和 1 条 dietary_restriction；list_for_identity
   只返回 3 个地点，禁忌完全不可见。

证据：memory.py 的 apply 逐条执行各自事务；list_for_identity 先按 location 优先 SQL LIMIT，
再在 Python 截取地点。max_facts_per_user 只限制查询，并非存储上限。

**修复与验收**：整批校验并在单事务内执行，验证失败全回滚、重放幂等与并发删除；
按类别取限，地点不能挤掉禁忌；为超限记录提供明确管理方式。增加真实存储上限、
memory_events 留存、敏感数据库备份/访问策略和 HMAC 版本/迁移方案。
另需定义“记忆已提交、随后规划失败”的状态反馈，不能一概告知整轮未生效。

### AUD-05：历史 I/O 与模型成本预算不足

**静态确认**：onebot_sidecar.py 的 _history_rows 使用整体 read_text；最终保留 500 条
不限制实际读取字节。500 × 4096 字符的理论正文约 205 万字符，分页重复发送还会增加总量。

READ_MORE 每次消耗有限 available_history，耗尽后结束，**并非无限循环**。

**修复与验收**：限制单文件/总文件/总字节、累计可见字符、每轮调用数和总 deadline；
流式或逆向读取近期内容，增加日志保留策略。测大文件、多文件、跨日、损坏行、预算耗尽、
重启与群隔离；预算不足要明确降级，不能静默拼接不完整约束。

## P1：事实与约束正确性

### AUD-06：天气语义与观测时间错误

**2026-10-26 工作树进展（部分修复，未关闭）**：近期预报已读取日期和日/夜天气，
保留供应商发布时间，中文雨雪参与 adverse 判断；日期未定不套用当天预报，天气失败不阻塞
L1 初选。新增离线回归，未做真实天气调用。位置仍使用配置城市，其他时间/位置验收待完成。
详见[轻量约饭实现报告](FLEXIBLE_MEAL_PLANNING_2026-10-26.md)。下列复现描述为 9 月审计基线。

**探针复现 + 静态确认**：AmapWeather.forecast 丢弃 location/at，请求当前实况；
中文 weather 原样进入 Weather，但 is_adverse 只匹配 rain/storm/snow。
Weather("小雨", 20) 和 Weather("大雪", 20) 均为 False。
observed_at 又被设置成抓取时间，未区分供应商观测时刻。

**修复与验收**：归一化中文天气；按目标位置/日期选择可用观测或预报，保留实际时间语义；
供应商不支持的时段粒度或超范围目标明确不可用，不能发明小时级事实。
测试中文晴雨雪、今天/明天/超范围、时区边界、陈旧观测和步行阈值。

### AUD-07：路线缓存缺少真实新鲜度

**静态确认**：Transit/Driving 缓存无 TTL，保存 RouteEstimate/None 而非原始 fetched_at；
Transit key 无时间，Driving key 使用费率时间档；矩阵返回新的 _now()。
MixedModeRouter 以最新子响应时间聚合，也不能表达更旧路线的年龄。

**修复与验收**：缓存保存原始抓取时间与过期时间，定义失败结果的短缓存策略；
逐路线保留 provenance，聚合时间不得掩盖旧条目。测命中不改时间、过期刷新、
跨档/跨天、失败恢复与部分矩阵。仅有时间参数不能被描述为供应商支持未来路况预测。

### AUD-08：出发时刻与数值边界

**静态确认**：planner.py 把 request.meeting_at 直接作为 departure_at，
聚餐到达时间可能被误用于高峰/夜间费用；统一时区和到达/出发契约尚不明确。

**探针复现**：TravelPreference(max_taxi_cost_yuan=float("nan")) 和
RouteEstimate(10, 0, 0, mode="taxi", estimated_cost_yuan=float("nan")) 均成功构造。
NaN 比较可能绕过金额拒绝。

**修复与验收**：明确每人出发时间和到达时间的推导/不确定性；
在模型、配置和 provider 边界拒绝非有限值及不合适的 bool/类型。
测试跨费用档、UTC/Shanghai 等价时刻、naive datetime、NaN、Infinity、负数和极值。

### AUD-09：启发式数据参与硬拒绝

**静态确认**：ranker.py 用目录价格下限与目录菜系淘汰整个商圈。
目录并非实时、完整餐厅清单；也将未知室外距离按 0 与目录接驳距离合并。

**修复与验收**：分清用户限制、provider 事实、启发式估计及 unknown。
缺乏事实支持的目录项只影响候选评分/待核实提示；不将未知视为已满足。
用“目录不匹配但 fixture 餐厅满足”的案例证明不会错杀；说明估计步行与已知室外暴露的区别。

### AUD-10：POI 坏记录与空间归属

**静态确认**：AmapPOI._normalize 以外层异常包住整批，单条损坏可丢掉有效结果；
around 结果没有本地坐标半径复核，area 标签不足以证明范围。

**修复与验收**：逐条归一化并记录脱敏拒绝原因，验证坐标和半径，明确无坐标处理；
稳定门店 ID 去重。测试好坏混合、越界、重复门店、多商圈部分失败和 provider 抛异常；
保留成功分组及各自 source time。

### AUD-11：餐厅硬约束传递不完整

**静态确认**：RestaurantRequest / SelectedAreasRestaurantRequest 缺少 meeting_at
与独立 dietary_restrictions；PlanningRequest 已有 meeting_at。
Amap capacity/indoor 当前为 None；默认确认开关为 False。
已知容量小于人数仍可能通过且无对应不足 caveat；非空 opening_hours 不证明目标时段营业。

**修复与验收**：把当前确认的饮食限制、目标时刻、人数与室内要求传到餐厅阶段。
已知违反明确拒绝；未知标记待确认，不能标成满足硬限制。菜系不是食材禁忌证明。
测试记忆→当前确认→请求→推荐全链路、容量不足、闭店时段、未知信息和批准前零调用。

## P1/P2：L1 与混合路由

### AUD-12：换乘 override 与快照完整性

**静态确认**：MetroGraph 使用统一 transfer_minutes，未应用 snapshot 的
transfer_overrides；check_metro_snapshot.py 只检查日期新鲜度。

**修复与验收**：P1 修复站点/双向 line-pair override、全局回退、多次换乘累计。
P2 补 schema/status、ID 与 alias 歧义、edge 端点、运营线路白名单、
预期连通性、坐标范围与未来 generated_at 校验。operating_lines.json 的拓扑来源表述
与 snapshot metadata 不一致，应对齐实际来源和刷新证据，不能将第三方拓扑称为 Amap 事实。

### AUD-13：候选召回、fallback 与缺失矩阵

**静态确认**：混合 shortlist 只看 Metro 参与者，Taxi 后加入最终排序；
fallback 仅在单条 route unavailable 时执行，主 provider 整体失败提前返回，
超时长路线不会自动触发 fallback。缺失 matrix key 的直接索引可抛错。

**待验证风险**：Metro-only 预筛可能丢失混合最优商圈，实际损失尚未量化。

**修复与验收**：用全部 33 个开发锚点的 fixture 穷举作为对照，测 shortlist recall/regret，
再决定扩大/合并候选；不把 33 锚点最优称为全上海最优。
明确用户条件、技术故障与硬约束违规的区别，不能静默允许 Taxi。
测试全 Taxi、条件回退、provider 整批失败、success 缺 key、重复出发地和同站路线。

## EVAL-01：模型与执行评测

**开放 · 验收缺口**

- TravelMode-50 validation 需覆盖 Metro→Taxi correction；冻结测试分数不能代替该覆盖。
- 用固定 provider fixtures 实际执行 geocode/routing/ranking/POI，评分工具调用及结果，
  不能只评分模型“声称选择了哪个 provider”。
- 报告硬约束违规率、工具正确率、无必要追问率、完成率；用户接受率需独立用户证据，
  不以离线完成率代替。
- 同输入/fixtures/scorer 比较至少两个模型或推理档，保持标签隔离。
- 记录调用数、token、provider 次数、p50/p95 延迟；成本注明价格依据和口径，
  无原生元数据时写 unavailable，不推算伪精确值。
- 增补 2/10/11 人边界、对抗聊天、跨群/过期引用、工具不可用和 RESPOND 事实一致性。
  RESPOND 直接使用模型文本，prompt 要求不能证明“绝不编造”。

## ENG-01：工程与证据可复现性

**P2 · 静态缺口 / 部分待验证风险**

- 缺基础 CI：优先加 locked sync + unittest；再逐步引入 Python 3.11/3.12、
  lint/type checking、wheel 构建安装与 console-script smoke，避免一次全仓格式化。
- demo.py 从仓库 examples/ 读文件，但 wheel 配置未包含该资源。
  源码外安装失败属于待实际 wheel 验证的风险；改 package resource 并在仓库外验收。
- pyproject.toml 声明 MIT，但未发现独立 LICENSE；发布前由项目权利人确认并补齐，
  不把 metadata 当作全部代码/外部数据的许可证明。
- 用 .gitattributes 明确换行；中文 PTY 乱码仅为观察，需实测 PowerShell、
  文件重定向与日志采集 UTF-8，不能直接认定业务 bug。
- 将现有 dirty 工作区按可审查边界整理版本证据，默认新分支用 codex/；
  不自动覆盖、丢弃用户改动或为“整理”重写历史。记录提交与工作树差异，
  未提交审计仅凭 HEAD 无法完整复现。

## Roadmap 对齐与执行顺序

Roadmap 1/6 保持 done；7 为 planned；2/3/4/5/8/9/10 均为 in progress。
没有因本次文档整理新增 done 或 blocked。具体范围见 [AGENTS.md](../AGENTS.md)。

1. 写 FLOW-01 的离线两轮失败验收，冻结状态和批准契约。
2. 按独立补丁修复 P1：天气/NaN、记忆可见性与事务、边界提交、发送/读队列。
   每项先补失败回归；不要在一个补丁里同时改所有状态机制。
3. 增量接线协调器与路由/POI，同时补时间、缓存、目录证据及餐厅硬约束。
   基础 CI 在此之前或过程中落地，不等待 live 验收。
4. 完成 L1、候选质量、TravelMode validation 和实际工具执行评测。
5. 离线关键正反例通过后，按已有授权范围做两轮 live 验收；再整理安装/展示证据。

**单一下一步：FLOW-01 的 fake-provider 两轮 OneBot 验收测试。**
历史 smoke、当前能力和发送授权已在 AGENTS.md 分开；后续更新应直接修改对应条目，
不要再追加一份互相覆盖的“补充结论”。
