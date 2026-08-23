# L1 地铁缓存模块

FairMeet 的 L1 不是一份长期不变的“地铁站表”，而是一份**人工刷新、运行时只读**的上海轨道交通 snapshot。

运行时契约按 **高德 Web Service 公交信息查询 API** 设计：FairMeet 正常运行和单元测试均不调用该接口。`scripts/bootstrap_metro_l1.py` 是人工刷新 snapshot 的维护入口；替换其数据源不会影响 L1 cache、Dijkstra 和 shortlist 接口。

## 设计目标

```text
人工刷新（低频）
  ↓
高德当前线路/站点数据
  +
FairMeet 运营线路 allowlist
  ↓
metro_snapshot.json
  ↓
运行时 0 网络请求
  ↓
本地 Dijkstra + 多人商圈 Top-K 粗排
  ↓
高德实时路线仅校准 Top-K
```

主要组件：

- `data/l1/metro/operating_lines.json`：截至指定日期的运营线路纳入策略。
- `scripts/bootstrap_metro_l1.py`：使用高德当前数据生成/刷新 snapshot。
- `scripts/check_metro_snapshot.py`：检查 snapshot 是否过旧。
- `fairmeet/cache/l1_metro.py`：只读加载、站名解析、最近站查询、freshness 检查。
- `fairmeet/routing/metro_graph.py`：带换乘惩罚的 Dijkstra 粗略路由。
- `fairmeet/routing/shortlist.py`：worst commute → average → spread → transfers 的多人商圈粗排。
- `tests/`：全部离线测试，不消耗高德额度。

## 最短使用流程

Windows PowerShell：

```powershell
$env:AMAP_WEB_KEY="你的高德 Web Service Key"
python scripts/bootstrap_metro_l1.py --save-raw-dir data/l1/metro/raw/2026-08-19
python scripts/check_metro_snapshot.py
python -m unittest discover -s tests -v
```

Linux / WSL：

```bash
export AMAP_WEB_KEY='你的高德 Web Service Key'
python scripts/bootstrap_metro_l1.py --save-raw-dir data/l1/metro/raw/2026-08-19
python scripts/check_metro_snapshot.py
python -m unittest discover -s tests -v
```

详细接入方式见 `docs/FairMeet_Development_Guide.md`。
