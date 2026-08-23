# FairMeet Hidden Space 生成规则

## 1. 目标

Hidden Space 是每个模拟群聊样本背后的**真实约饭状态（ground truth）**。

生成流程统一为：

```text
先生成 Hidden Space
    ↓
再生成 Conversation Acts
    ↓
再表面化为群聊消息
    ↓
注入噪声 / 复读 / meme / 无关话题
```

这样可以保证最终测试的约束、时间、参与者和位置均有确定答案，而不是依赖 LLM 在生成对话后再反推标签。

---

## 2. Hidden Space 顶层结构

建议每个样本至少包含：

```json
{
  "sample_id": "fm_000001",
  "reference_time": "2026-08-20T18:00:00+08:00",
  "meal_session": {},
  "participants": [],
  "group_constraints": {},
  "timeline": {},
  "expected_action": "PLAN"
}
```

### 必须字段

| 字段 | 含义 |
|---|---|
| `sample_id` | 样本唯一 ID |
| `reference_time` | Agent 被触发时的绝对时间 |
| `meal_session` | 本次约饭事件 |
| `participants` | 参与者及个人约束 |
| `group_constraints` | 已形成共识的群体约束 |
| `timeline` | 对话证据的时间范围 |
| `expected_action` | `PLAN` / `ASK_CLARIFICATION` / `IGNORE` |

所有时间统一使用：

```text
ISO 8601 + Asia/Shanghai 时区
```

例如：

```text
2026-08-20T18:30:00+08:00
```

---

# 3. 约饭事件 Meal Session

```json
{
  "session_id": "meal_001",
  "status": "active",
  "meal_type": "dinner",
  "target_time": "2026-08-22T18:30:00+08:00",
  "target_time_precision": "exact",
  "created_at": "2026-08-20T12:13:00+08:00",
  "last_updated_at": "2026-08-20T17:54:00+08:00"
}
```

## 3.1 `status`

可取：

```text
active
cancelled
completed
superseded
```

测试的主要目标是恢复**当前 active session**。

## 3.2 `meal_type`

第一版建议只保留：

```text
lunch
dinner
late_dinner
unspecified
```

## 3.3 时间精度

`target_time_precision` 可取：

```text
exact
hour
daypart
date
relative
unknown
```

示例：

```text
"周六晚上"     → daypart
"周六六点半"   → exact
"明晚"         → daypart / relative
"这周找一天"   → date range
```

---

# 4. 参与者 Hidden State

每个参与者建议使用：

```json
{
  "participant_id": "u01",
  "display_name": "A",
  "participation": "confirmed",
  "origin": {},
  "availability": {},
  "commute_constraints": {},
  "budget": {},
  "food_constraints": {},
  "preferences": {},
  "evidence": []
}
```

---

# 5. 参与状态

`participation` 可取：

```text
confirmed
likely
tentative
declined
unknown
```

例：

```text
"我来"             → confirmed
"应该可以"         → likely
"到时候看"         → tentative
"我不去了"         → declined
```

只对本次 active meal session 生效。

---

# 6. 位置 Hidden Space

FairMeet 第一版以**地铁站作为统一的规划位置表示**。

用户原始位置分两类：

```text
1. 直接提供地铁站
2. 提供具体真实地点
```

例如：

```text
张江高科
徐家汇
南京西路
```

或：

```text
XX小区
XX大厦
公司
学校
商场
医院
办公园区
```

统一标准化为：

```text
raw location
    ↓
coordinates
    ↓
nearest metro station
    ↓
canonical station
```

## 6.1 Origin Schema

```json
{
  "raw_text": "XX小区",
  "location_type": "place",
  "place_name": "XX小区",
  "coordinates": {
    "lng": 121.000000,
    "lat": 31.000000
  },
  "canonical_station": {
    "station_id": "shmetro_xxx",
    "name": "张江高科",
    "line_ids": ["2"]
  },
  "resolution_source": "amap",
  "resolution_confidence": "high"
}
```

如果用户直接说地铁站：

```json
{
  "raw_text": "张江高科",
  "location_type": "metro_station",
  "canonical_station": {
    "station_id": "shmetro_xxx",
    "name": "张江高科",
    "line_ids": ["2"]
  },
  "resolution_source": "local_metro_catalog",
  "resolution_confidence": "high"
}
```

---

# 7. 位置生成规则

## 7.1 地铁站位置

建议约：

```text
60% ~ 70%
```

参与者直接以地铁站或地铁站附近区域表达。

例如：

```text
我从张江高科过去
我在徐家汇
今天在五角场这边
我六点从漕河泾开发区走
```

## 7.2 具体真实地点

建议约：

```text
30% ~ 40%
```

例如：

```text
XX小区
XX大学
XX产业园
XX写字楼
XX商场
```

生成时 Hidden Space 必须提前存：

```text
真实地点
坐标
nearest_station
```

### 测试阶段

为了避免频繁调用高德：

```text
synthetic place
    ↓
offline geocode fixture
    ↓
offline nearest-station fixture
```

正常 unit test：

```text
0 次高德调用
```

只有 integration test 才真正调用高德 API。

---

# 8. 位置时效性

用户的位置不是长期固定属性，而是**本次约饭时的出发位置**。

例如：

```text
A：我平时住浦东
A：但明天在静安开会，直接从静安寺走
```

最终：

```text
origin = 静安寺
```

因此位置状态必须绑定时间：

```json
{
  "canonical_station": "静安寺",
  "valid_for": "2026-08-22",
  "source_timestamp": "2026-08-20T16:20:00+08:00"
}
```

优先级：

```text
明确指定本次出发地点
    >
针对目标日期的地点
    >
当天当前位置
    >
长期默认位置
```

第一版模拟数据可以不加入长期住址 memory，避免增加不必要复杂度。

---

# 9. Availability

```json
{
  "available_from": "2026-08-22T18:00:00+08:00",
  "hard_latest_arrival": null
}
```

典型表达：

```text
我六点下班
七点之前到不了
我六点半以后都行
```

必须区分：

```text
departure availability
```

与：

```text
meal target time
```

---

# 10. 通勤约束

```json
{
  "max_travel_minutes": 60,
  "max_transfers": null,
  "walking_tolerance": "normal"
}
```

例如：

```text
别让我坐一个多小时
最多四十分钟
不想换三次线
下雨的话少走点
```

---

# 11. 预算

建议标准结构：

```json
{
  "preferred_per_person": 120,
  "max_per_person": 150,
  "hard": false
}
```

区分：

```text
preferred
hard maximum
rough suggestion
group consensus
```

例如：

```text
"150以内"        → max=150
"100多吧"        → preferred≈120
"200也不是不行"  → soft preference
```

---

# 12. 饮食约束

不要过早合并成一个 group-level cuisine。

每个人分别保存：

```json
{
  "excluded_cuisines": ["火锅"],
  "preferred_cuisines": ["日料"],
  "dietary_constraints": []
}
```

区分：

```text
hard exclusion
soft dislike
preference
neutral
```

---

# 13. Group Constraints

只有明确形成群体共识时才写入：

```json
{
  "budget_max": 150,
  "target_time": "2026-08-22T18:30:00+08:00",
  "excluded_cuisines": []
}
```

例如：

```text
A：150？
B：可以
C：我也行
```

可以形成 group budget。

但：

```text
A：我想吃日料
B：我想吃烧烤
```

不能压成：

```text
group.cuisine = 日料
```

---

# 14. Evidence 与覆盖关系

每个最终状态最好保留证据：

```json
{
  "field": "participants.u01.origin",
  "value": "张江高科",
  "message_id": "m18",
  "timestamp": "2026-08-20T17:40:00+08:00"
}
```

如果发生修正：

```text
A：我从徐家汇走
...
A：不对，我今天在张江，直接从张江走
```

需要：

```json
{
  "superseded": {
    "old_value": "徐家汇",
    "new_value": "张江高科",
    "old_message_id": "m05",
    "new_message_id": "m18"
  }
}
```

状态更新优先级：

```text
explicit correction
    >
later session-specific statement
    >
earlier statement
```

---

# 15. 时间窗口规则

约饭消息具有明显时效性。

FairMeet 第一版规定：

```text
最大回看窗口：7 天
```

即：

\[
t_{reference} - t_{message} \le 7\text{ days}
\]

超过 7 天的普通消息默认：

```text
stale / out_of_window
```

不参与当前约饭状态恢复。

## 15.1 有效证据时间分布

模拟样本建议：

| 有效约饭证据距 trigger 的时间 | 占比 |
|---|---:|
| 0–6 小时 | 30% |
| 6–24 小时 | 30% |
| 1–2 天 | 25% |
| 2–4 天 | 10% |
| 4–7 天 | 5% |

即：

```text
85% 左右的有效约饭信息集中在最近 2 天
```

符合真实群聊使用习惯。

---

# 16. Stale Evidence

测试数据必须包含：

```text
旧约饭
旧地点
旧预算
已取消计划
```

例如：

```text
6 天前：
A：周末吃饭吧，人均100
B：好

5 天前：
A：算了这周不约了

今天：
A：明晚吃饭？
B：我在徐家汇
```

Gold 中：

```text
旧的 budget=100 不应继承
```

---

# 17. 两次约饭 Session Boundary

Hidden Space 必须明确：

```json
{
  "current_session_id": "meal_002",
  "previous_sessions": [
    {
      "session_id": "meal_001",
      "status": "cancelled"
    }
  ]
}
```

同一 7 天窗口内允许存在多次约饭。

Agent 只能恢复：

```text
current active session
```

---

# 18. Expected Action

第一版只使用：

```text
PLAN
ASK_CLARIFICATION
IGNORE
```

### PLAN

必要信息已经足够：

```text
参与者基本确定
目标时间可确定
关键出发位置足够
没有无法解决的硬冲突
```

### ASK_CLARIFICATION

例如：

```text
关键参与者缺出发地点
时间完全不明确
存在需要人工确认的硬冲突
```

### IGNORE

例如：

```text
不存在 active dining plan
只是回忆以前吃饭
只是转发餐厅 meme
当前约饭已取消
```

---

# 19. Hidden Space 生成顺序

推荐固定生成顺序：

```text
1. reference_time
2. meal target date/time
3. participant count
4. participant identities
5. participation state
6. raw origin
7. canonical metro station
8. availability
9. commute constraints
10. food constraints
11. budget
12. group consensus
13. corrections / superseded state
14. previous meal sessions
15. expected action
```

Hidden Space 完成后，才允许生成自然语言群聊。

---

# 20. 第一版建议约束

为了避免 1K 数据集一开始过度复杂，v0 建议：

```text
参与人数：3–8
地理范围：上海
位置统一归一化到地铁站
时间范围：trigger 前最多 7 天
主要证据：最近 0–2 天
每个样本最多 2 个 meal session
每个参与者最多 2 次位置修正
```

这样已经足够覆盖真实 FairMeet MVP 的主要难点。
