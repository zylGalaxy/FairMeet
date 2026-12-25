# 饭局回复中文显示修正（2026-11-05）

## 原因与修正

11:44 测试群排名已实际送达；模块状态为 processed=1、acknowledged=1、failed=0。
只读检查该群最近五条消息确认，排名含 `Dapuqiao`、`People's Square`，
天气来源含 `amap-web-service`。原因是四个启发式商圈的目录主名仍为英文，
排名模板直接使用主名；天气摘要直接输出 provider 标识。

工作树增加中文显示映射：人民广场、新天地、打浦桥、静安寺；天气及餐厅来源
`amap-web-service`/`amap-poi` 显示为“高德地图”。餐厅不可用提示不再显示状态枚举。
排名及餐厅标题使用中文，模型排名输入增加 display_name 并提示使用中文说明。
内部 area/source、排序、选区序号、POI 授权及真实店名保持原值。

影响接口：catalog.area_display_name、weather.provider_display_name、
MealSessionService 的排名显示/模型输入、协调器餐厅回复。

## 验证和部署边界

本次 `uv sync --locked`、210 项 Python unittest、25 项 Node/stdio 测试及
`git diff --check` 通过。新增真实站名离线回归验证中文排名、中文选区对应原内部
商圈和 POI 调用，以及餐厅标题；天气测试验证中文来源不修改原来源字段。
测试日志在 Git 忽略的 `runs/aurabot-stack/meal-acceptance/chinese-labels-*.log`。

未重载正在运行的模块/worker，以免清空刚送达排名对应的内存会话。
因此修改目前在工作树，当前存活 worker 仍运行旧版本；未新增群消息。
这次真实送达仅验证开始轮，不关闭真实群多轮验收。

单一下一步：保留当前饭局继续多轮测试，结束后重载模块启用中文显示，再核对新回复。

后续：同日随[输出精简](AURABOT_READABLE_OUTPUT_2026-11-05.md)重载，中文显示已启用；
上述“尚未重载”描述的是本报告初次修改时的状态。
