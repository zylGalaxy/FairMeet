# FairMeet 开发指南

## 1. 项目目标

FairMeet 是一个面向上海多人聚餐场景的群体决策 Agent。

```text
QQ 群聊
  ↓
提取参与者、地点、时间、预算和饮食约束
  ↓
上海商圈先验生成候选区域
  ↓
L1 本地地铁图进行低成本粗筛
  ↓
高德 API 校准 Top-K 实时路线 / POI / 天气
  ↓
确定性 Planner 做公平排序
  ↓
候选商圈与餐厅
  ↓
Agent 解释并回复 QQ
```

当前目标是先完成真实可用 MVP；Eval、Memory、复杂模型路由后置。

---

## 2. 核心架构原则

### 2.1 Codex 只是推理后端

```text
QQ Listener
    ↓
FairMeet Runtime
    ├── Session State
    ├── Skills
    ├── Domain Catalog
    ├── L1 Metro Cache
    ├── Tools
    └── Deterministic Planner
           ↓
       LLM Backend
       ├── Codex（MVP）
       ├── OpenAI API
       └── Local Qwen（后续）
```

高德、商圈数据、地铁图、Planner 和 QQ 接入均不得写成 Codex 专属逻辑。

### 2.2 LLM 与确定性模块边界

LLM 主要负责：

1. `extract_constraints`：群聊 → 结构化约束。
2. `ask_clarification`：必要字段缺失时追问。
3. `explain_result`：解释 Planner 已经产生的结果。

Python / Provider 负责：

- 地理编码和实时路线；
- hard constraints；
- 地铁图寻路；
- fairness ranking；
- Top-K candidate generation；
- 缓存和失败处理。

---

## 3. 数据与 Provider 分层

### Domain Catalog：上海商圈先验

保存官方规划中心和明确标注的 meal hubs，承担 **Candidate Generation**。每个商圈至少配置一个地铁 anchor station。

### L1：静态地铁缓存

保存：

- 站名与经纬度；
- 线路归属；
- 相邻站拓扑；
- 换乘关系；
- 粗略区间耗时参数。

特点：

- 正常运行 **0 次网络请求**；
- 进程启动时载入内存；
- 用 Dijkstra 进行粗略 transit routing；
- 只用于候选粗排，不作为最终实时通勤时间。

### L2：路线结果缓存（后续）

缓存高德真实路线，例如 `(origin, destination, time_bucket)`。TTL 较长但不是永久静态数据。

### L3：短期实时缓存（后续）

天气、餐厅 POI、临时路线状态等短 TTL 数据。

### 高德 API

只负责需要实时性的 Reality Check：

- geocoding；
- Top-K 公共交通路线；
- POI / 餐厅；
- 天气；
- 最终 walking / transfer 校验。

公交过滤：Amap 公共交通候选中，只要路线包含公交 segment 就不进入 FairMeet
路线矩阵；剩余候选优先地铁。若没有纯地铁候选，该参与者到该目的地的路线会
标记为 unavailable，不用公交结果替代。

---

# 4. L1 静态地铁缓存：使用说明

## 4.1 目标

L1 只解决一个问题：

> 用一份**足够新的、本地可复现的上海轨道交通图**完成候选商圈粗排，避免对所有“用户 × 商圈”组合调用高德实时路线。

```text
低频人工刷新
    ↓
高德当前线路/站点拓扑
    +
运营线路 policy
    ↓
metro_snapshot.json
    ↓
运行时只读 / 0 网络请求
    ↓
Dijkstra 粗排全部候选商圈
    ↓
Top-K
    ↓
高德实时路径规划精排
```

## 4.2 当前数据策略（2026-08-19 修订）

**不再默认使用“截至 2025 年底”的第三方 snapshot。**

现在拆成两类来源。运行时契约已经按这个方向落地；当前 bootstrap 仍保留旧静态源兼容入口，下一步再替换为高德线路拓扑刷新器：

1. **线路是否允许进入普通约饭网络**：`data/l1/metro/operating_lines.json`，人工依据上海官方运营/建设公告维护 `as_of` 日期。
2. **线路当前站点、经纬度与拓扑**：目标是刷新时通过高德 Web Service 的公交信息查询 API 获取。

因此（当前实现中，第二项仍由兼容 bootstrap 提供）：

```text
官方信息
  ↓
决定：这条线路现在是否算“已运营”

高德当前数据
  ↓
决定：这条已运营线路现在有哪些站、站点坐标与顺序
```

截至当前 policy（2026-08-19），默认纳入 1~18 号线与浦江线；市域机场线、磁浮线作为 optional。18 号线二期新增站点不手工写死，而由刷新时的高德当前拓扑获取。

## 4.3 目录

```text
fairmeet/
├── cache/
│   └── l1_metro.py
├── routing/
│   ├── metro_graph.py
│   └── shortlist.py
scripts/
├── bootstrap_metro_l1.py
├── check_metro_snapshot.py
└── bootstrap_metro_l1_legacy.py     # 非默认，仅 fallback
data/
└── l1/metro/
    ├── operating_lines.json
    ├── metro_snapshot.json          # bootstrap 后生成
    └── raw/<date>/                  # 可选，保存高德原始响应
tests/
├── fixtures/metro_small.json
├── test_l1_metro.py
└── test_bootstrap_metro_l1.py
```

## 4.4 第一次生成 snapshot

高德 Key **只通过环境变量传入**，不要提交到 Git。

WSL / Linux：

```bash
uv run --env-file .env python scripts/bootstrap_metro_l1.py \
  --save-raw-dir data/l1/metro/raw/2026-08-19
```

Windows PowerShell：

```powershell
uv run --env-file .env python scripts/bootstrap_metro_l1.py `
  --save-raw-dir data/l1/metro/raw/2026-08-19
```

`uv --env-file .env` 负责把本地 key 注入进程；FairMeet Python 代码只读取
环境变量，不解析或打印 `.env` 文件内容。

生成：

```text
data/l1/metro/metro_snapshot.json
```

`--save-raw-dir` 推荐开启：只有**人工刷新阶段**才消耗线路查询额度，之后可以基于保存的 JSON 完全离线重建：

```bash
python scripts/bootstrap_metro_l1.py \
  --raw-dir data/l1/metro/raw/2026-08-19
```

如果要把市域机场线、磁浮线也纳入：

```bash
python scripts/bootstrap_metro_l1.py --include-optional
```

## 4.5 Freshness 检查

```bash
python scripts/check_metro_snapshot.py
```

默认 `max_age_days=45`。也可以：

```bash
python scripts/check_metro_snapshot.py --max-age-days 30
```

snapshot 会保存：

```text
topology_retrieved_at
operating_policy_as_of
source_name
requested_lines
```

因此后续可以明确知道缓存到底是什么时候生成的，而不是依赖 README 的模糊描述。

建议：

- 正常时期：30~45 天检查一次；
- 新线正式开通、线路延伸、重要站名调整：立即更新 `operating_lines.json` 并重新 bootstrap；
- FairMeet 服务启动时只提示 stale，不自动联网刷新。

## 4.6 运行测试

```bash
python -m unittest discover -s tests -v
```

测试只读取 fixture 或构造 fake Amap payload，**0 次真实高德请求**。

## 4.7 服务启动时加载一次

```python
from fairmeet.cache.l1_metro import MetroL1Cache
from fairmeet.routing.metro_graph import MetroGraph

cache = MetroL1Cache.from_file("data/l1/metro/metro_snapshot.json")
graph = MetroGraph(cache.snapshot)

if not cache.is_fresh(max_age_days=45):
    # 记录 warning；不要在请求路径里自动刷新
    pass
```

## 4.8 用户地点 → 最近地铁站

用户位置只需要 geocode 一次：

```text
“张江某办公楼”
      ↓
高德 Geocode
      ↓
真实经纬度
      ↓
L1 nearest_station()
      ↓
最近地铁 anchor
```

```python
station, distance_km = cache.nearest_station(
    lon=121.4737,
    lat=31.2304,
    max_distance_km=3.0,
)
```

## 4.9 本地粗略路线

```python
origin = cache.resolve_station("张江高科")
dest = cache.resolve_station("徐家汇")
route = graph.shortest_path(origin.station_id, dest.station_id)
```

L1 的 `estimated_minutes` 是 heuristic，只能参与候选排序，不能直接作为对用户展示的“实时通勤时间”。

## 4.10 商圈 Top-K 粗排

```python
from fairmeet.routing.shortlist import AreaAnchor, shortlist_areas

areas = [
    AreaAnchor("xujiahui", "徐家汇", ("徐家汇",)),
    AreaAnchor("wujiaochang", "五角场", ("五角场",)),
]

shortlist = shortlist_areas(
    graph,
    cache,
    participant_stations=["张江高科", "五角场", "漕河泾开发区"],
    areas=areas,
    top_k=5,
)
```

粗排优先：

```text
worst commute
  ↓
average commute
  ↓
commute spread
  ↓
transfers
```

之后只对 Top-K 调高德实时公共交通路线。

## 4.11 API 调用量目标

例如 5 人、40 个候选商圈：

```text
原始方案：
5 × 40 = 200 组高德路线组合

L1 后：
200 组本地图粗排
        ↓
Top 5
        ↓
5 × 5 = 25 组实时路线组合
```

即使不考虑后续 L2 route cache，也能把核心路线查询组合压缩约一个数量级。

## 4.12 更新纪律

不要：

```text
服务启动 → 自动 bootstrap → 覆盖 snapshot
```

要：

```text
人工检查官方运营变化
    ↓
更新 operating_lines.json
    ↓
手工 bootstrap
    ↓
保存 raw response
    ↓
check freshness
    ↓
运行 tests
    ↓
review Git diff
    ↓
提交新 snapshot
```

刷新失败会 fail closed，不覆盖已有 L1。

## 5. QQ 交互

MVP 采用显式触发：

```text
@FairMeet 帮我们看看去哪吃
```

触发后读取最近 N 条群消息，而不是全天候让 Agent 自主插话。第一阶段使用 shadow mode，只记录结果，不自动发送。

当前可用的离线回放命令：

```powershell
.venv\Scripts\python.exe -m fairmeet.qq_shadow_cli `
  examples/qq_shadow_messages.json
```

输入包含模拟消息和明确标注的天气 fixture。程序会输出 `draft_reply`，并在
`runs/<run_id>/` 保存 `messages.json`、`parsed_constraints.json`、
`ranking.json` 和 `final_response.txt`；`sent` 固定为 `false`。没有触发词时
返回 `ignored`，缺少参与者、时间或预算时返回 `needs_clarification`。

---

## 6. 模型策略

### 当前 MVP

优先使用 Codex / 强模型验证 Workflow：

```text
QQ → FairMeet Runtime → LLM → Skills/Tools → Planner
```

### 后续

统一抽象：

```text
LLMProvider
├── CodexProvider
├── OpenAIProvider
└── QwenProvider
```

Qwen 直接调用 FairMeet 的 Tool/Skill，不需要也不应该通过 Qwen 再调用 Codex。

---

## 7. 开发阶段

### v0.0 — CLI Prototype

手动输入群聊 → constraint extraction → L1 粗排 → 高德 Top-K → 输出结果。

### v0.1 — QQ Shadow Mode

检测 `@FairMeet` → 读取上下文 → 生成规划 → 仅 console/log。

### v0.2 — QQ Bot

稳定后自动回复群聊，开始真实朋友群测试。

### v0.3 — Runtime 解耦

彻底分离 QQ / LLM / Skill / Tool / Planner / Catalog / Cache。

### v0.4 — Local LLM

在 4070 Super 12GB 上测试量化 Qwen，共用同一套 Skills / Tools / Planner。

### v1.0 — Eval & Production

再加入 FairMeet-Eval、模型路由、Memory、L2/L3 cache、observability、latency/cost metrics。

---

## 8. 从第一天保存运行记录

```text
runs/<run_id>/
├── messages.json
├── parsed_constraints.json
├── resolved_origins.json
├── local_shortlist.json
├── tool_calls.jsonl
├── amap_routes.json
├── ranking.json
└── final_response.txt
```

后续可以直接作为 Eval / failure cases / prompt tuning 数据。

---

## 9. 当前最重要的原则

1. 先完成真实可用闭环，不提前做复杂 Agent infra。
2. Codex 是 MVP 后端，不是 FairMeet 核心。
3. Skill / Tool / Catalog / Cache / Planner 全部模型无关。
4. LLM 负责理解与编排，Python 负责可验证的数值决策。
5. **L1 本地图先粗排，高德只做 Top-K 实时精排。**
6. Unit test 不调用高德；integration test 才允许真实 API。
7. L1 snapshot 人工刷新，不在 runtime 自动刷新。
8. 从第一版保存真实运行轨迹，Eval 后做。

## 10. 当前推荐路线

```text
L1 Metro Cache
      ↓
CLI 跑通
      ↓
Codex-powered MVP
      ↓
QQ Shadow Mode
      ↓
真实朋友群测试
      ↓
QQ 自动回复
      ↓
抽象 FairMeet Runtime
      ↓
Local Qwen
      ↓
Eval + L2/L3 Cache + Model Routing
```

当前阶段的验收目标：

> 完成一次真实的“群聊 → 结构化约束 → 本地地铁粗筛 → 高德 Top-K 校准 → 商圈/餐厅推荐 → QQ 回复”闭环。
