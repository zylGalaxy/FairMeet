# Aurabot 独立运行记录（2026-11-02）

## 当前目标与验收边界

按当前安排，先运行通用群聊宿主 Aurabot，后续再讨论 FairMeet 工具接入。
本次没有改动 FairMeet 的规划、餐厅授权、OneBot 应用或消息发送路径。

| 组件 / 检查 | 本机结果 |
|---|---|
| DeepSeek Harness | `@deepseek-ai/dsh@0.2.1-rc.5`；本机 Web 服务启动成功 |
| Aurabot | `1.1.24`；管理页面、设置向导和状态接口可用 |
| 内置模块 | 18 个模块已加载；状态接口未报告模块加载错误 |
| SnowLuma | 操作者手动安装 `v2.3.3` Windows x64 lite，并在面板确认协议；服务运行 |
| QQ 网关 | 正向 OneBot WebSocket 已连接，`get_login_info` 机器人号核对通过 |
| 模型 | 经用户同意复用 FairMeet 已有 DeepSeek 密钥；当前发现的 Flash 模型为 `deepseek-official / deepseek-flash`（DeepSeek-V4.1-Flash） |
| 真实模型连通 | Aurabot `/model/ping` 返回 `ok: true`、文本“在呢”，一次观测约 1.1 秒 |
| 模块模拟 | 合成文本经过模块处理和回复拆分成功；不调用真实模型、不发送 QQ |
| 启动维护 | 启动、停止、再次启动和重复启动检查通过；最后服务保持运行 |
| QQ 私聊试运行 | 收到 1 条真实私聊，建立独立 DSH 会话并选择 Flash，生成回复后记录“试运行（没真发）”；该单轮通过 |
| QQ 实际发送 / 群聊 | 本次未由本代理调用发送接口；不声称已完成真实群聊验收 |

首次安装验收时，总开关开启，`dryRun=true`，群白名单为空。
后续群测准备检查发现，操作者已切到 `dryRun=false`，网关保持连接，群白名单仍为空。
早先的单轮私聊试运行不等于 QQ 群聊或多轮可靠性验证。

## 群聊读图与表情包测试准备

用户要求在一个指定测试群验证群聊、读图和表情包。本轮只检查运行配置，尚未获得测试群号，
没有新增群白名单、邀请账号或向群发送消息。

- 实际模型仍为 `deepseek-official / deepseek-flash`，DSH 模型发现返回 `vision=true`。
  保持 `vision=auto`，不靠手动强制开启来代替真实识图测试。
- 表情包模块已开启，QQ 系统表情、自动收集、群内收集及识图命名均已开启；本机表情库有 31 张已命名表情。
- 这些是当前配置与目录证据，不代表已经通过真实群图片读取或表情包送达验收。
- 最小化检查快照保存在 Git 忽略的 `runs/aurabot-stack/group-acceptance/baseline.json`，
  不包含凭据、群号、原始消息或图片。

拿到指定群号与实际测试发送范围后，只放行该测试群，并依次验证：

1. 机器人确已入群，群内参与者知道测试消息和图片会交给模型处理。
2. `@机器人` 的文字消息可触发，群会话与主人私聊分离。
3. 发送内容明确、无敏感信息的图片并询问其中内容，核对具体物体、颜色或文字。
4. 要求从已有表情库回一张表情包，核对真实图片消息及发送结果；QQ 小黄脸另行记录。
5. 引用含图消息继续追问，检查引用图片和多轮上下文。

继续保持 FairMeet 工具未接入。本轮为运行配置检查与文档更新，没有重跑此前的 178 项业务测试。

## 本机布局与入口

- 管理入口：<http://127.0.0.1:3080/>，只监听 loopback。
- DSH 与依赖：`D:\code\runs\aurabot-stack\node_modules`。
- Aurabot 官方源码快照：`D:\code\runs\aurabot-stack\source\dsh-aurabot-qq-main`。
- DSH profile / 状态：`D:\code\runs\aurabot-stack\dsh-home`。
- Aurabot 配置、记忆和运行日志：`D:\code\runs\aurabot-stack\aurabot-data`。
- QQ 会话工作区：`D:\code\runs\aurabot-stack\qq-chats`。
- 操作者安装的 SnowLuma：`D:\SnowLuma-v2.3.3-win-x64-lite`。

本机模型列表已不再提供旧配置名 `deepseek-v4-flash`，因此使用实际发现的
`deepseek-flash`，没有修改 FairMeet 原有模型配置。
DSH 凭据保存在其独立 home 的 `.credentials.yaml`；上述 `runs/` 整体被 Git 忽略。
不要把该目录、登录 URL、运行日志或配置文件作为公开调试包提交。

在项目根目录的 PowerShell 中启动并打开浏览器：

```powershell
.\scripts\start_aurabot.ps1 -Open
```

停止本记录管理的 DSH 进程：

```powershell
.\scripts\stop_aurabot.ps1
```

启动脚本设置独立的 `DSH_HOME` 和 `AURABOT_DATA_DIR`，以隐藏后台进程运行 DSH，
保存进程身份并等待 Aurabot 健康接口；重复启动复用本脚本已记录的存活进程。
端口被其他程序占用时拒绝接管。停止脚本核对进程启动时间、程序路径与入口后才停止。
脚本只管理 DSH；SnowLuma 在 Aurabot 面板单独管理，停止 DSH 不代表网关已经退出。
使用 `-Open` 时，脚本从本机日志读取当前带凭据的登录链接并打开，不将其打印出来。
本次没有配置 Windows 登录自启动。

## 安装来源与必要的手动步骤

- [DSH 官方运行说明](https://github.com/deepseek-ai/deepseek-harness/blob/master/README.zh.md)
- [DSH 模型配置说明](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/user/guide/providers.zh.md)
- [Aurabot 官方仓库](https://github.com/aureth-labs/dsh-aurabot-qq)
- [Aurabot 用户手册](https://github.com/aureth-labs/dsh-aurabot-qq/blob/main/docs/USER-MANUAL.md)
- [SnowLuma v2.3.3 发布页](https://github.com/SnowLuma/SnowLuma/releases/tag/v2.3.3)

Aurabot 用户手册明确说明：“SnowLuma 的协议不允许别的程序替你下载安装，所以这一步要你自己来”。
本次由操作者完成 SnowLuma 下载、安装、协议确认和 QQ 登录；没有由代理代为接受协议或获取 QQ 凭据。

DSH 通过 pnpm 安装固定版本；Aurabot 因 GitHub Git 连接失败，改用官方仓库 codeload
源码压缩包，再通过 DSH 的 `plugin --profile web add <本机目录>` 注册。
依赖安装最初因 pnpm 的构建脚本策略返回非零；检查所需脚本后完成原生依赖初始化，
后续 `pnpm install --frozen-lockfile` 与所需包的 rebuild 均返回成功。
插件本身没有修改。固定版本和 lockfile 位于本机安装目录；本记录不是其他机器的完整自动部署包。

## 项目验证与后续动作

本次新增维护脚本，不改业务实现。执行了：

- `uv sync --locked`：通过。
- `.venv\Scripts\python.exe -m unittest discover -s tests -v`：178 项通过。
- 维护脚本实际停止、启动与重复启动：通过。
- Aurabot 健康接口、模型发现、模型 ping、模块模拟和 loopback 监听检查：通过。
- 一条真实 QQ 私聊到独立 DSH 会话、Flash 生成和试运行拦截：通过，实际发送计数为 0。
- 清理了启动过程中多起的 5100 端口 SnowLuma 控制台副本；保留 5099 控制台，QQ 连接与账号核对保持正常。

这些 FairMeet 离线测试不验证 Aurabot，也不建立真实 QQ 验收结论。
FairMeet 的 FLOW-01 及现有审计项保持原状态。

**单一下一步：** 选定一个明确的试验群并加入白名单，验证群消息触发、上下文和多轮试运行。
QQ 实际发送需单独明确操作范围，最后再讨论 FairMeet 工具模块。
工具接入时继续由 FairMeet 持有确定性事实、显式约束、群身份与区域批准状态。
