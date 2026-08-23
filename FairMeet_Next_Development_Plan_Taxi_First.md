# FairMeet 后续开发 Plan（Taxi-first 版本）

## 当前目标

FairMeet 核心功能已基本完成，当前剩余工作集中在：

1. 补齐真实位置与 Taxi 出行模式
2. 跑通真实 taxi-only 参与者场景
3. 冻结新的稳定 Baseline
4. 验证 Qwen 本地后端
5. 接入 QQ 并完成端到端真实使用

当前最高优先级：

> **先解决参与者无法使用地铁、必须打车的 blocking case。**

---

## Phase 1：重构 Origin 表示

不要再强制把参与者位置最终归一化为地铁站。

统一使用：

```text
Participant Origin
├── raw_location
├── coordinates          # canonical origin
└── metro_access
    ├── nearest_station
    ├── station_status
    ├── walking_distance
    └── usable
```

原则：

- 真实坐标是统一位置表示
- 地铁站只是 metro 模式下的 routing anchor
- 小区、公司、学校、园区等真实地点都保留原始坐标
- 最近地铁站未开通或不可达时，不能强制映射后继续规划

---

## Phase 2：补齐 Travel Mode

第一版支持：

```text
metro
taxi
```

Participant 增加：

```text
travel.primary_mode
travel.fallback_mode
travel.mode_policy
```

推荐取值：

```text
primary_mode:
metro | taxi

mode_policy:
default
fixed
conditional
last_resort
```

规则：

- 默认使用 metro
- 用户明确表示打车时使用 taxi
- metro 不可用时记录 mobility fact
- 不自动假设用户愿意打车
- Taxi 用户直接使用真实坐标规划

---

## Phase 3：统一 Route Provider

Planner 不关心路线具体来自地铁还是打车。

统一接口：

```text
get_route(
    origin,
    destination,
    mode,
    departure_time
)
```

### Metro

```text
真实位置
→ nearest usable metro station
→ Local MetroGraph 粗排
→ Amap Transit 精排
```

### Taxi

```text
真实坐标
→ Amap Driving
```

统一返回：

```text
travel_minutes
distance
mode
transfers
walking_distance
estimated_cost
```

---

## Phase 4：修改 Fairness Planner

核心排序逻辑继续保持：

```text
1. Hard Constraints
2. Worst Travel Time
3. Average Travel Time
4. Travel Time Spread
5. Mode-specific Burden
6. Walking / Transfer / Weather
7. Restaurant Quality
```

Taxi 额外考虑：

```text
estimated_cost
distance
```

但 Taxi Cost 作为 secondary burden，不直接和分钟硬加权。

原则：

> 愿意打车不等于允许 Planner 无限增加该参与者的负担。

---

## Phase 5：先跑真实 Taxi-only Case

先固定一个真实 regression case：

```text
3–5 人
├── 多数参与者：Metro
└── 1 人：周边无可用地铁，只能 Taxi
```

验证完整链路：

```text
群聊
→ Constraint Extraction
→ Origin Resolution
→ Travel Mode
→ Candidate Areas
→ Metro / Taxi Route
→ Fairness Ranking
→ Restaurant Search
→ Final Recommendation
```

这个 case 跑通后再继续后面的工作。

---

## Phase 6：补 Travel Mode Regression

无需重做 Sim-1K。

新增一组小规模 regression：

```text
TravelMode-50
```

建议：

```text
30  全 Metro
10  明确 Taxi
5   Conditional Taxi
3   Metro → Taxi 修正
2   Taxi → Metro 修正
```

重点测试：

- mode extraction
- mode correction
- taxi-only origin
- metro unavailable
- mixed-mode fairness ranking
- route provider switching

---

## Phase 7：冻结新的 Baseline

Taxi/Origin 修改完成后保存：

```text
Sim-1K 回归结果
TravelMode-50 结果
Prompt / Skill
Schema
Planner 配置
Metro Snapshot
Route Provider 配置
```

建议 Git Tag：

```text
fairmeet-travelmode-baseline
```

之后 Qwen 和 QQ 的所有修改都与该版本比较。

---

## Phase 8：Qwen Backend

抽象统一：

```text
LLMProvider
├── CurrentProvider
└── QwenProvider
```

重点验证：

- Constraint Extraction
- `PLAN / ASK_CLARIFICATION / IGNORE`
- Structured Output
- Session / Supersession
- Travel Mode Extraction
- Tool Calling

使用：

```text
Sim-1K
+
TravelMode-50
```

做回归测试。

---

## Phase 9：QQ Adapter

QQ 只负责消息输入输出：

```text
QQ
→ QQAdapter
→ NormalizedMessage
→ ConversationBuffer
→ FairMeet Runtime
```

统一保存：

```text
sender
timestamp
message_type
content
reply_to
```

FairMeet Core 不依赖 QQ 原始事件格式。

---

## Phase 10：QQ Shadow Mode

先只读取真实群聊，不自动回复：

```text
@FairMeet
→ 读取最近上下文
→ FairMeet
→ 生成规划结果
→ Console / Log
```

重点检查：

- 消息是否漏收
- 时间戳是否正确
- 7 天窗口是否正确
- Reply / Meme / Sticker 是否正常
- Session 是否正确
- Travel Mode 是否正确恢复

---

## Phase 11：端到端真实测试

完整链路：

```text
QQ
→ Qwen
→ Structured State
→ Origin Resolution
→ Metro / Taxi Routing
→ Amap Top-K Refinement
→ Fairness Planner
→ Restaurant Search
→ QQ Reply
```

每次运行保存：

```text
runs/<run_id>/
├── raw_messages.json
├── parsed_state.json
├── origin_resolution.json
├── tool_calls.jsonl
├── candidate_areas.json
├── routes.json
├── ranking.json
└── final_response.txt
```

---

## Phase 12：API Guard

正式接入 QQ 后补充：

- Trigger 去重
- Planning Fingerprint
- Route Cache
- 相同 Session 结果复用
- 高德 API 调用次数限制
- Taxi / Transit Route Cache 分离

---

## 最终开发顺序

```text
Origin 重构
    ↓
Travel Mode
    ↓
真实 Taxi-only Case
    ↓
TravelMode Regression
    ↓
冻结新 Baseline
    ↓
Qwen Backend
    ↓
Sim-1K + TravelMode 回归
    ↓
QQ Adapter
    ↓
QQ Shadow Mode
    ↓
E2E Test
    ↓
API Guard
    ↓
QQ Auto Reply
    ↓
真实朋友群使用
```

---

## 当前三个 Milestone

### M1 — Travel Mode Ready

真实位置 + Metro / Taxi 混合出行可以完整规划。

### M2 — Qwen Ready

Qwen 可以替换当前后端，且 Sim-1K 与 TravelMode Regression 无明显 Hard Constraint 退化。

### M3 — Real Usage Ready

```text
@FairMeet
→ Qwen
→ Tools
→ Metro / Taxi Planner
→ QQ Reply
```

完成后进入真实使用与 Failure Case 驱动迭代阶段。
