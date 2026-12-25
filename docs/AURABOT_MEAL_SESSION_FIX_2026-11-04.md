# 测试群命令无回复的定位与修正（2026-11-04）

17:45:21 测试群收到 `/吃什么 民雷路 永德路 虹口足球场三个地铁站附近出发，周六，在哪吃饭合适`，
模块接管但没有回复。检查时 processed=0、failed=1、acknowledged=0；原日志仅有笼统失败提示。

在宿主的发送拦截模拟中使用相同文本复现，定位到决策提交阶段 `shadow.py:463`：
模型将未指定的交通方式输出为 null，原校验器把它当成非法 primary_mode，整轮被拒绝。

修正内容：

- 饭局边界将已支持的可选字段 null 规范化为未提供，再使用原有默认值和严格校验。
  显式 Taxi、固定模式、已有数值和未知字段校验继续保留；没有改成宽松接受任意模型值。
- 增加仅含阶段、固定原因码和代码位置的诊断；日志不输出原始模型 JSON、群聊文本或 provider 错误。
- 明确模型可以将单人描述的三个出发站作为三个临时参与者初选，不要求每人发言或提供姓名。

影响文件：[饭局会话](../src/fairmeet/meal_session.py)、[worker](../src/fairmeet/aurabot_worker.py)、
[Aurabot 扩展](../scripts/aurabot-meal/index.mjs)及相关回归测试。

验证：`uv sync --locked`、200 项 Python unittest、14 项 Node 桥接测试、`git diff --check` 通过。
真实宿主模型发送拦截复测返回完整排名，首位为徐家汇，并返回带发布日期的天气提醒；
processed=1、failed=0、acknowledged=0。结果位于 Git 忽略的
`runs/aurabot-stack/meal-acceptance/real-model-three-origins-2026-11-04.json`。
排名为本地 L1 估算，单次模型复测不建立稳定理解能力；本次没有补发测试群消息。

修正已安装并重新加载。重新加载清空了原内存饭局；下一步在原测试群重新发送命令，
核对真实送达及后续选区，FLOW-01 和完整真实群多轮验收仍开放。

后续全流程检查与增量修改见[流程检查记录](AURABOT_MEAL_FLOW_REVIEW_2026-11-04.md)。
