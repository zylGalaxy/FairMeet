# FairMeet-Sim-1K 样本分类与生成规则

## 1. 数据集单位

FairMeet-Sim-1K 的一个样本不是“一条消息”，而是：

> **一次 Agent 触发前后的完整群聊窗口。**

建议：

```text
1000 conversation windows
每个 window 10–50 条消息
3–8 个参与者
所有消息均带 timestamp
```

一个样本包含：

```json
{
  "sample_id": "fm_000001",
  "reference_time": "2026-08-20T18:00:00+08:00",
  "messages": [],
  "trigger_message_id": "m30",
  "hidden_space": {},
  "gold": {}
}
```

---

# 2. 消息 Schema

每条消息至少保存：

```json
{
  "message_id": "m01",
  "sender_id": "u01",
  "timestamp": "2026-08-20T16:23:14+08:00",
  "type": "text",
  "content": "我今天从张江高科过去"
}
```

`type` 建议：

```text
text
image
sticker
meme
reply
system
link
```

第一版视觉内容只保存占位信息，不假设 Agent 能理解图片内部语义。

---

# 3. 时间窗口

所有样本必须遵守：

```text
trigger_time = reference_time
```

普通约饭上下文：

```text
最多回看 trigger 前 7 天
```

推荐生成范围：

```text
reference_time - 7 days
    ↓
reference_time
```

但有效约饭证据主要集中：

```text
最近 1–2 天
```

## 3.1 时间分布建议

有效约饭证据：

| 距 trigger 时间 | 比例 |
|---|---:|
| 0–6h | 30% |
| 6–24h | 30% |
| 1–2d | 25% |
| 2–4d | 10% |
| 4–7d | 5% |

无关聊天可以均匀分布于整个 7 天窗口。

---

# 4. Sample Taxonomy

建议 1K 样本配额如下：

| 类别 | 数量 | 核心测试 |
|---|---:|---|
| A. Clean Dining | 100 | 基础约饭理解 |
| B. Normal Noise | 170 | 普通群聊噪声 |
| C. High Noise | 120 | 高比例无关聊天 |
| D. Mixed Message | 130 | 单条消息同时相关和无关 |
| E. Correction / Supersession | 110 | 修改地点、时间、预算等 |
| F. Contextual / Ellipsis | 90 | 省略、指代、回复上下文 |
| G. Repetition / Meme | 70 | 复读、表情包、meme |
| H. Multi-topic | 60 | 多话题并行 |
| I. Temporal / Stale Context | 60 | 旧消息、跨天、时效性 |
| J. Multiple Meal Sessions | 35 | 同窗口多次约饭 |
| K. False Positive | 30 | 看似约饭但不应触发 |
| L. Missing / Conflict | 25 | 应追问而不是直接规划 |
| **总计** | **1000** | |

---

# 5. A. Clean Dining — 100

特点：

```text
约饭信息连续
噪声 < 10%
无明显歧义
```

示例结构：

```text
A：周六晚上吃饭？
B：可以，我从张江高科走
C：我在徐家汇
A：人均150左右？
B：行
C：别吃火锅
A：@FairMeet 看看
```

目的：

```text
建立基础能力上限
验证 parser / state schema
```

---

# 6. B. Normal Noise — 170

特点：

```text
20%–40% 消息与约饭无关
```

噪声类型：

```text
工作
游戏
体育
视频
吐槽
购物
天气闲聊
日常聊天
```

约饭信息仍然可以通过上下文恢复。

---

# 7. C. High Noise — 120

特点：

```text
40%–70% 无关消息
```

约饭证据稀疏散布。

例如：

```text
约饭
→ 游戏
→ meme
→ 工作
→ 地点
→ 复读
→ 电影
→ 时间修改
→ meme
→ @FairMeet
```

目的：

```text
测试 long-context noise robustness
```

---

# 8. D. Mixed Message — 130

单条消息同时包含：

```text
无关内容 + 有效约饭信息
```

例如：

```text
那个视频笑死我了，我今天从张江高科过去
```

或者：

```text
公司今天又开会到六点，晚上我从静安寺走
```

此类不能通过整条消息二分类过滤。

Gold 应保存：

```text
message role = mixed
relevant span
最终状态更新
```

---

# 9. E. Correction / Supersession — 110

必须覆盖以下字段修正：

```text
location
meal time
budget
participation
cuisine
availability
```

例如：

```text
A：我从徐家汇走
...
A：不对，今天在张江，直接从张江走
```

Gold：

```text
origin = 张江
徐家汇 = superseded
```

建议至少：

```text
50% location/time correction
30% budget/cuisine correction
20% participation correction
```

---

# 10. F. Contextual / Ellipsis — 90

单条消息脱离上下文不能理解。

例如：

```text
A：火锅？
B：不要，昨天吃过了
```

或：

```text
A：周六六点？
B：晚一点吧
```

或 reply：

```text
A：我从五角场过去
B：[回复 A] 我也是
```

测试：

```text
reply context
ellipsis
pronouns
implicit subject
```

---

# 11. G. Repetition / Meme — 70

覆盖：

```text
哈哈哈哈
+1
俺也一样
重复粘贴
sticker
image placeholder
meme
```

但需要区分：

```text
irrelevant repetition
```

与：

```text
relevant confirmation
```

例如：

```text
A：150？
B：150
C：150
```

后两条属于：

```text
relevant_but_no_new_state
```

而不是纯 irrelevant。

---

# 12. H. Multi-topic — 60

同一窗口同时存在：

```text
约饭
电影
游戏
工作
购物
出游
```

并故意让相同实体类型出现在不同话题。

例如：

```text
A：周六吃饭？
B：可以
C：顺便看电影？
B：我在南京西路
C：电影去环球港？
A：吃饭别去环球港，太远
```

测试：

```text
entity role disambiguation
topic isolation
```

---

# 13. I. Temporal / Stale Context — 60

专门测试时效性。

包括：

```text
6 天前的旧预算
4 天前的旧地点
已取消的计划
昨天修改的计划
今天的新约饭
```

规则：

```text
同一 active session 的有效证据可以跨天
已取消 / superseded session 不应污染当前状态
超过 7 天默认不读取
```

至少一半样本应包含：

```text
旧信息与当前信息字段类型相同
```

例如：

```text
旧计划 budget=100
当前计划 budget=180
```

---

# 14. J. Multiple Meal Sessions — 35

同一个 7 天窗口中存在：

```text
meal_session_1
    ↓
cancelled / completed

大量聊天

meal_session_2
    ↓
active
```

或者：

```text
周五晚饭
周日聚餐
```

同时讨论。

Gold 必须明确：

```text
current_session_id
```

---

# 15. K. False Positive — 30

出现大量餐饮词汇，但没有 active dining plan。

例如：

```text
昨天那家火锅不错
下次还能去
```

或者：

```text
老板又问中午吃什么
```

或者：

```text
转发一个餐厅短视频
```

Gold：

```text
expected_action = IGNORE
```

避免模型看到：

```text
吃饭 / 餐厅 / 火锅
```

就错误启动 planner。

---

# 16. L. Missing / Conflict — 25

约饭真实存在，但信息不足。

例如：

```text
A：明晚吃饭
B：行
C：可以
A：@FairMeet
```

缺：

```text
关键参与者位置
```

Gold：

```text
expected_action = ASK_CLARIFICATION
```

也包含硬冲突：

```text
A：必须18:00
B：19:30以前到不了
```

Agent 不应静默自行决定。

---

# 17. Noise Level

独立于样本类别，再给每个样本定义：

```text
noise_level = 0 / 1 / 2 / 3
```

建议整体分布：

| Level | 无关消息比例 | 占比 |
|---|---:|---:|
| 0 | 0–10% | 15% |
| 1 | 10–30% | 30% |
| 2 | 30–50% | 35% |
| 3 | 50–70% | 20% |

注意：

```text
noise_level
```

和：

```text
sample category
```

是两个维度。

例如：

```text
Correction 样本也可以是 High Noise
Mixed Message 样本也可以是 Low Noise
```

---

# 18. Conversation Act 生成

自然语言之前，先生成 act sequence。

例如：

```text
propose_meal
accept(u02)
insert_noise
state_origin(u01, 张江高科)
insert_meme
state_origin(u02, 徐家汇)
propose_budget(200)
reject_budget(u03)
update_budget(150)
exclude_cuisine(u02, 火锅)
trigger_agent
```

建议 act 类型：

```text
propose_meal
accept
tentative
decline
state_origin
correct_origin
state_availability
propose_time
correct_time
propose_budget
correct_budget
prefer_cuisine
exclude_cuisine
ask_question
confirm
reject
reply
cancel_meal
restart_meal
trigger_agent
insert_noise
insert_meme
insert_repetition
```

---

# 19. Surface Realization

Conversation Act 再变成自然语言。

例如：

```text
state_origin(u01, 张江高科)
```

随机表面化：

```text
我从张江高科过去
我今天在张江
晚上我从张江高科走
我今天还在张江这边
下班直接从张江高科过去
```

对于具体地点：

```text
state_origin(u01, XX小区)
```

可变成：

```text
我在XX小区
我从家这边过去，XX小区
晚上我应该还在XX小区
```

Hidden Space 中仍保存：

```text
XX小区 → coordinates → nearest station
```

---

# 20. 时间戳生成规则

每条消息都必须有时间戳。

先生成：

```text
reference_time
```

例如：

```text
2026-08-20T20:00:00+08:00
```

再向前生成消息。

同一短对话 burst：

```text
间隔 5 秒 – 5 分钟
```

跨话题：

```text
间隔 10 分钟 – 数小时
```

跨天：

```text
真实日期变化
```

禁止内部 ground truth 只有：

```text
18:30
```

而没有日期。

展示时可以只显示时间，但数据必须保存绝对时间。

---

# 21. Meal Target Time 与 Message Time 分离

例如：

```text
message timestamp:
2026-08-20T18:00+08:00

content:
"周六晚上吃饭？"
```

Hidden Space 应解析为：

```text
target meal time:
2026-08-22 evening
```

不能把 message timestamp 和 meal time 混为一个字段。

---

# 22. Stale / Active 判定

生成器先确定：

```text
current active session
```

再生成旧消息。

每条相关消息可标：

```text
active_evidence
superseded_evidence
stale_session_evidence
out_of_window
```

核心规则：

```text
最近 ≠ 一定有效
旧 ≠ 一定无效
```

真正优先级是：

```text
session membership
    +
explicit correction
    +
timestamp
```

---

# 23. 位置生成规则

位置分布建议：

```text
65% metro_station
35% real_place
```

其中 real_place 可以细分：

```text
住宅 / 小区       35%
办公楼 / 园区     30%
学校             10%
商场             10%
医院 / 公共机构    5%
其他 POI          10%
```

所有 real_place 在 Hidden Space 中必须提前绑定：

```text
coordinates
nearest_station
```

单测从 fixture 读取。

---

# 24. 上海空间分布

不要让所有用户都集中在核心城区。

建议覆盖：

```text
浦东
徐汇
静安
黄浦
长宁
杨浦
虹口
普陀
闵行
宝山
嘉定
松江等
```

同时控制场景：

```text
近距离组
中距离跨区组
浦东-浦西组
多方向分散组
```

这样才能真正测试 Fairness Planner。

---

# 25. Gold Label

每个样本至少包含：

```json
{
  "active_meal_plan": true,
  "current_session_id": "meal_002",
  "constraints": {},
  "message_roles": {},
  "relevant_spans": [],
  "superseded_evidence": [],
  "stale_evidence": [],
  "missing_required_fields": [],
  "expected_action": "PLAN"
}
```

---

# 26. Message Role

建议：

```text
irrelevant
relevant
mixed
contextual
redundant_confirmation
superseded
stale
system
```

但最终主要评测目标不是 Message Classification，而是：

```text
Final Constraint State Accuracy
```

---

# 27. 数据生成流程

推荐：

```text
Hidden Space Generator
        ↓
Conversation Act Generator
        ↓
Timestamp Scheduler
        ↓
Surface Realizer
        ↓
Noise Injector
        ↓
Automatic Validator
        ↓
FairMeet-Sim-1K
```

---

# 28. 自动 Validator

生成后至少检查：

```text
1. 所有 message timestamp <= reference_time
2. 所有有效证据位于 7 天窗口内
3. active session 唯一
4. PLAN 样本具有最低必要信息
5. ASK_CLARIFICATION 至少缺一个必要字段
6. IGNORE 不存在 active meal plan
7. correction 的 new evidence 时间晚于 old evidence
8. raw place 都能映射到 canonical metro station
9. participant ID 一致
10. target meal time 不早于当前 active planning context
```

---

# 29. Dataset Split

建议：

```text
dev        600
validation 200
test       200
```

不要简单按文本随机切。

应该按：

```text
scenario template family
```

切分，防止同一模板的轻微改写同时出现在 dev/test。

---

# 30. FairMeet-Sim-1K v0 核心目标

第一版优先测试：

```text
1. 是否识别 active meal session
2. 是否恢复正确参与者
3. 是否恢复正确出发地铁站
4. 是否正确理解目标时间
5. 是否正确处理预算
6. 是否正确处理饮食限制
7. 是否正确处理修正和覆盖
8. 是否忽略 stale session
9. 是否知道什么时候需要追问
10. 是否能在大量噪声下保持正确最终状态
```

最重要的指标应是：

\[
\boxed{\text{Final Constraint State Accuracy}}
\]

而不是单纯：

```text
Message Filtering Accuracy
```
