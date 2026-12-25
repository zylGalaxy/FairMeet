# L1 地铁缓存

FairMeet 把站点、线路和相邻站之间的预计用时保存在一份 JSON 文件里。做地铁规划时，[路由器](../src/fairmeet/routing/metro_graph.py)读取本地数据，用 Dijkstra 算法找出计入换乘时间后用时最短的路线。这一步不调用地图 API，也无法反映临时停运、拥挤或实时等车情况。

## 接入其他城市

以上海以外的城市为例，下面用 `data/l1/metro/my-city/` 存放当地数据。目录名可以自定，程序不会自动发现新城市。

1. **生成独立的线路缓存。** 取得可使用的当地线路、站点坐标和相邻站用时数据，按[上海样例](../data/l1/metro/metro_snapshot.json)的结构生成 `my-city/metro_snapshot.json`。当前的[生成脚本](../scripts/bootstrap_metro_l1.py)按上海数据源解析，线路过滤、最小站点数等检查也针对上海。移植时要改这些规则，单改 `operating_lines.json` 不会生成新路网。
2. **准备商圈表。** 参照 [`catalog.py`](../src/fairmeet/catalog.py) 新建当地的 [`AreaProfile`](../src/fairmeet/models.py) 列表。每个商圈的 `nearest_station` 要能在新缓存里解析。Aurabot 用这个站的坐标查附近餐厅，找不到站的商圈会被跳过。
3. **核对数据。** 先查生成时间，再用几条熟悉的直达和换乘路线核对用时、换乘次数。最后检查每个商圈能否从各出发站到达。

| 缓存字段 | 填写要点 |
| --- | --- |
| `metadata` | 填写城市、来源、数据日期和带时区的生成时间 `generated_at`。生成日期和线路数据的实际日期分开记录。 |
| `lines`、`stations` | 每站填写唯一的 `station_id`、站名 `name`、经纬度 `lon` 和 `lat`、所属线路 ID 列表 `lines`。可换乘的线路共用同一站点 ID。 |
| `edges` | 每段用 `a` 和 `b` 指向两个站点 ID，并给出 `line_id` 和 `estimated_minutes`。当前路由器按双向通行计算。 |
| `routing_model.transfer_minutes` | 每换一次线增加的分钟数，缺省为 7。当前路由器使用统一换乘时间。 |

在仓库根目录执行以下命令。把路径换成实际文件名。

```sh
uv sync --locked
uv run --locked python scripts/check_metro_snapshot.py --snapshot data/l1/metro/my-city/metro_snapshot.json
```

检查脚本默认以 45 天为限，报告缓存是否过期和站点数。即使显示 `fresh`，也仍需核对线路和站点。

## 本地试算

下面以仓库自带的上海数据为例。换城市时，把 `cache` 的路径、`areas` 的商圈列表和 `origins` 的出发站一起换掉。可以把这段交给 Codex 在项目环境里运行。

```python
from fairmeet.cache.l1_metro import MetroL1Cache
from fairmeet.catalog import SEED_AREAS
from fairmeet.models import Participant, PlanningRequest
from fairmeet.planner import rank_with_l1
from fairmeet.routing.metro_graph import MetroGraph

cache = MetroL1Cache.from_file("data/l1/metro/metro_snapshot.json")
areas = SEED_AREAS
origins = {"甲": "五角场", "乙": "徐家汇", "丙": "张江高科"}

for area in areas:
    cache.resolve_station(area.nearest_station)

request = PlanningRequest(
    participants=tuple(Participant(name, station) for name, station in origins.items()),
    meeting_at=None, budget_per_person=None, weather=None,
)
result = rank_with_l1(request, MetroGraph.from_cache(cache), cache, origins, areas)
for row in result.ranked:
    print(row.area, [(r.participant_id, r.travel_minutes, r.transfers)
                     for r in row.participant_routes])
```

这段只做商圈排名，不查餐厅。使用 Codex 时，同步调整 [Skill](../skills/shanghai-meal-planner/SKILL.md) 里的适用城市和数据说明。接入群聊时，在 [Aurabot worker](../src/fairmeet/aurabot_worker.py) 的 `build_service` 中加载同一份缓存和商圈表。将天气查询的中心坐标换成当地坐标，并在天气和餐厅查询的 `AmapConfig.from_env(city=...)` 中显式传入当地城市编码。修改后重新加载饭局模块。

## 刷新上海缓存

当前脚本默认从上海地铁静态数据页面读取线路，也可用 `--source-file` 指定同格式的本地文件。建议先输出到独立文件，核对来源日期、站点和线路变化后再替换默认缓存。

```sh
uv run --locked python scripts/bootstrap_metro_l1.py --output runs/metro/shanghai-preview.json
uv run --locked python scripts/check_metro_snapshot.py --snapshot runs/metro/shanghai-preview.json
```

省略 `--output` 会覆盖 `data/l1/metro/metro_snapshot.json`。重新生成文件不会让上游的线路资料自动更新。
