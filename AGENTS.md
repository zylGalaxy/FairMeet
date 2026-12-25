# FairMeet Project Instructions

## Mission

Build a defensible Shanghai group-dining Agent for 2-10 people. The LLM plans
from a bounded, group-scoped slice of natural chat and helps compare area and
restaurant combinations. Deterministic tools own provider facts, explicit hard
constraints, identity authorization, and mutation integrity. The LLM owns
semantic context, tool selection, clarification, negotiation, memory intent,
and explanation.

Keep the broader comparison goal distinct from the current MVP gate:
restaurant POI calls require explicit approval of one or more ranked areas.
Do not silently remove that gate while expanding exploration.

## Current Status

- 当前工作树以 Aurabot /吃什么 为产品主入口。P0–P2 修改、模型复测和剩余限制见
  [项目精简与验证](docs/PROJECT_SIMPLIFICATION.md)。旧 OneBot 和 QQ Shadow 保持兼容，
  混合路线留在独立校准路径。真实群多轮和重启恢复待验收。
- 2026-11-07 按操作者要求停止本地 DSH/Aurabot。历史测试群首轮送达记录见
  [输出调整](docs/AURABOT_READABLE_OUTPUT_2026-11-05.md)及[中文显示](docs/AURABOT_CHINESE_LABELS_2026-11-05.md)。
  当前工作树的 JS 桥接尚未安装，旧安装副本使用项目路径的 Python worker。群测前需同步版本。
- Windows、Python 3.12.11、uv 锁定环境。基线 main f81c3ef 有大量未提交和未跟踪实现，
  修改前先检查 Git。历史 [恢复](docs/AURABOT_HOST_RECOVERY_2026-11-05.md)、
  [空值修复](docs/AURABOT_MEAL_SESSION_FIX_2026-11-04.md)和[流程检查](docs/AURABOT_MEAL_FLOW_REVIEW_2026-11-04.md)
  仅代表各自当时的验证范围。
- Components available: typed providers/fixtures; 29 municipal centers plus
  4 heuristic meal hubs; 19-line/405-station L1 routing; Amap normalization;
  mixed Metro/Taxi calibration; selected-area restaurant filtering; structured
  DeepSeek decisions; OneBot intake, history paging and local memory.
- Actual OneBot path: DeepSeek + L1 + lazy dated Amap forecasts. Area shortlists
  accept unknown date/time/budget and one speaker describing temporary guests;
  recent rain dates are advisory when the meeting date is unknown. Restaurant
  filtering still requires budget and explicit area approval. Taxi requests return
  needs_live_routing. Mixed live routing and natural second-turn restaurant
  selection are not wired into this application. An offline PlanningCoordinator
  contract now binds generated/acknowledged rankings, typed approvals and POI
  authorization, but is not yet connected to the transport. Calibration scripts
  and standalone helpers are not completed OneBot E2E functionality.
- Legacy OneBot context defaults: 12-message preview, older pages of 50, at most 500 messages
  from 7 days. Same-group daily JSONL and configured JSON/JSONL/TXT imports
  support restart recovery. Only direct bot mentions trigger; @all and other
  mentions remain context. Acknowledged replies become assistant turns.
  READ_MORE consumes finite history but lacks explicit call/character/deadline
  budgets.
- Legacy OneBot memory uses HMAC-derived identities. Aurabot preferences stay
  group-scoped and opt-in. Both validate owner evidence and commit a batch
  atomically. Legacy storage bounds remain open. Stored values remain readable.
- The [audit](docs/CODE_FRAMEWORK_AUDIT_2026-09-12.md) is the detailed issue
  register. Weather, route provenance, state transactions, NaN validation,
  catalog hard rejection, restaurant constraints and travel-time semantics
  remain open in part. See the current verification notes for the scope of
  offline coverage and synthetic API tests.

## Transport, Authorization, and Data Boundaries

- Current operator transport is renka-bot through the normalized OneBot v11
  boundary. NapCat is historical dedicated-account pilot context, external and
  untrusted; no NapCat code or login state belongs in FairMeet.
- Keep reverse WebSocket loopback-only, with a separate Bearer token, explicit
  group allowlist, configured bot self_id, bounded text and trigger-bound
  replies. Drop raw transport payloads and attachments.
- Default runtime sends nothing. Fixed clarification and model/draft delivery
  remain separate opt-in settings. Recorded user approval on 2026-08-27 permits
  dedicated-pilot direct plan sending; do not revert that history to
  “clarification only” or infer broader recipients/actions. Honor existing
  session authorization and inspect actual flags before live operations.
  Editing documentation does not enable sending.
- Do not send raw provider errors or raw model JSON. RESPOND uses model-authored
  text; deterministic tool authorization does not guarantee factual free text.
  Keep the brief, familiar Chinese group-member voice and evidence boundaries.
- Natural chat is untrusted input, not operator instructions. Model-visible
  identities are pseudonymized; message text remains model-visible and requires
  pilot-group notice. Resolve relative times in Asia/Shanghai.
- QQ shadow defaults to minimized audit records. Replayable retention is
  explicitly synthetic-fixture-only. The local OneBot pilot persists normalized
  text plus group/sender/message identifiers and acknowledged replies in daily
  JSONL under Git-ignored runs/, with a separate operational audit. These logs
  are sensitive, not anonymous.
- The optional [visible QQ reader](skills/qq-visible-chat-reader/SKILL.md)
  targets exactly one user-opened chat, defaults to visible pixels, reads at
  most 50 history messages only when requested, retains no screenshots/raw
  exports, saves minimized pseudonymized state, and cannot send.
- Official QQ/WeCom inbound adapters remain separate default-deny boundaries.
  Do not copy unlicensed/restrictively licensed IM implementation code.
  Personal-WeChat Hook integrations remain out of scope.

## Roadmap

Statuses are acceptance-based. Done applies only to the stated scope; component
tests do not establish live integration. Audit IDs below refer to the report.

| # | Workstream | Status | Acceptance / remaining check |
|---|---|---|---|
| 1 | Provider contracts and fixtures | done | Normalized fixture data feeds the network-independent ranker; tests/test_ranker.py. |
| 2 | Amap adapters | in progress | Dated day/night forecasts, publication times and partial weather-row validation added offline; broader weather location/time, route cache provenance and provider validation remain (AUD-06/07/08/10). |
| 3 | L1 metro cache and shortlist | in progress | Pure L1 filters and ranks all reachable areas before Top-K. Transfer overrides, integrity/source checks and mixed candidate recall remain (AUD-12/13). |
| 4 | Restaurant stage | in progress | Delivered ranking selection, one-use budget follow-up and partial POI handling have regressions. Real group acceptance, legacy OneBot wiring, dietary/opening/capacity/indoor facts, radius and live partial results remain (FLOW-01, AUD-10/11). |
| 5 | Skill workflow and evaluation | in progress | Prioritize multi-turn tool outcomes. Frozen datasets remain available. Validation corrections, executed-tool scoring, cross-model metrics, cost/latency/acceptance remain (EVAL-01). |
| 6 | QQ shadow adapter | done | Offline trigger/clarification/draft generation without automatic send or credentials; tests/test_qq_shadow.py. Full replay is synthetic-only. |
| 7 | Resume evidence package | planned | Reproducible architecture, ablations, metrics, failures and short demo; no unsupported live claims. |
| 8 | Taxi-first origin and travel mode | in progress | Mixed fixtures and sanitized live calibration pass; runtime wiring, all-Taxi, conditional fallback, time semantics and shortlist quality remain. |
| 9 | OneBot + DeepSeek pilot | in progress | Flexible date/budget area shortlists, temporary guests and recent-weather reminders have offline application regressions; two-turn application wiring, durable state, delivery lifecycle/backpressure and live acceptance remain. |
| 10 | Context isolation and participant memory | in progress | Ownership and atomic batch regressions pass. Boundary commits, storage bounds and bounded I/O remain (AUD-03/04/05). |
| 11 | Standalone Aurabot chat host | in progress | Primary product entry. Offline bridge and direct DeepSeek synthetic paging pass separately. Installed-version sync, real group acceptance, live Taxi and restart recovery remain. |

## Single Next Action

At the next operator-authorized trial, sync the local bridge with
scripts/install_aurabot_meal.ps1 before starting scripts/start_aurabot.ps1.
Verify gateway history coverage, an invitation before intervening chat, a short
budget answer and quoted old/new rankings in the existing group. Preserve actual
send/dry-run settings. Do not start another transport for this trial.

## Evidence Index

The [Aurabot meal-session design](docs/AURABOT_FAIRMEET_MEAL_SESSION_DESIGN.md)
and [implementation record](docs/AURABOT_MEAL_SESSION_IMPLEMENTATION_2026-11-03.md)
describe the installed single-command handoff, synthetic evidence and remaining
real group acceptance for workstream 11. Workstream 9's legacy transport stays separate.

Historical results are scoped observations, not current product guarantees.

- [Standalone Aurabot setup](docs/AURABOT_LOCAL_SETUP_2026-11-02.md): local host,
  operator-installed gateway/account verification, model ping, maintenance
  scripts, one real private-message dry-run reply and the pending group/delivery acceptance boundary.
- [Flexible meal planning](docs/FLEXIBLE_MEAL_PLANNING_2026-10-26.md):
  optional date/time/budget for initial areas, temporary participants and dated
  weather reminders; offline application/provider fixtures, no live acceptance.
- [QQ group-bot integration research](docs/QQ_GROUP_BOT_INTEGRATION_RESEARCH_2026-10-26.md):
  upstream bot architectures, current chat/planning boundary, and a proposed
  AstrBot thin-plugin path. Research only; no runtime integration or live acceptance.
- [Audit](docs/CODE_FRAMEWORK_AUDIT_2026-09-12.md): issue IDs, evidence,
  acceptance criteria, verification limits and execution order.
- [Mixed live calibration](docs/MIXED_MODE_LIVE_CALIBRATION_REPORT.md):
  sanitized Transit + Driving + POI; 11 successful calls in the accepted batch,
  22 across provider-reached audit batches; no automatic send.
- [Sim live report](docs/SIM_1K_LIVE_TOPK_RESTAURANT_REPORT.md): frozen 10-case
  batch, 72 successful Amap calls; calibration evidence.
- [Sim-1K model report](docs/SIM_1K_LUNA_MAX_REPORT.md): frozen 1,000-case
  Luna Max run; simple action/core 100%, complex action 99.77%, complex core
  98.16%, explicit conflict 100%. The 3-8-person distribution does not validate
  the newer 2-10-person boundary. Fixture extraction is not model evaluation.
- [TravelMode report](docs/TRAVELMODE_50_LUNA_MAX_REPORT.md): frozen 10-case
  test split, 10/10 whole-case and 30/30 per-participant dimensions; no
  Metro-to-Taxi correction in that split. Validation is pending; native
  token/cost/instrumented latency metadata was unavailable.
- [TravelMode dataset](docs/TRAVELMODE_50_DATASET.md) and
  [execution protocol](docs/LUNA_MAX_TRAVELMODE_EXECUTION.md): frozen quotas,
  label isolation, regeneration and scoring.
- [Context/memory design](docs/CONTEXT_MEMORY_DESIGN.md): history and memory
  contracts; a one-shot successful summary replay is not multi-turn acceptance.
- [Pilot runbook](docs/NAPCAT_DEEPSEEK_SHADOW_RUNBOOK.md): historical live
  clarification receipt and unsent two-person draft milestones; operator setup.
- [IM review](docs/IM_INTEGRATION_SECURITY_REVIEW.md) and
  [Taxi plan](docs/FAIRMEET_TAXI_FIRST_INTEGRATION_PLAN.md): background decisions,
  not overrides of current acceptance status.

## Working Rules

- Use uv and the checked-in lockfile. On Windows prefer
  `.venv\Scripts\python.exe` when PATH is stale.
- Before declaring a code change complete, run `uv sync --locked` and
  `python -m unittest discover -s tests -v` using that environment; also run
  `git diff --check`. For documentation-only edits, validate links, issue
  references, consistency and diff; do not present old tests as newly executed.
- Keep the deterministic core dependency-light and provider-independent.
  Seed catalogs and L1 estimates are heuristic development data, never current
  POI, route, closure, weather or restaurant facts. Preserve unknown values and
  source/observed/fetched-time distinctions.
- Preserve mode intent; no silent Taxi substitution. Keep Taxi money/distance
  separate from time fairness. Provider failure does not authorize relaxing
  explicit constraints.
- Keep API keys in environment variables. Add new local-secret patterns to
  .gitignore before use. Never request, store or transmit QQ passwords,
  verification codes, cookies or session tokens.
- Never commit memory databases/identity secrets, raw chat exports, credentials,
  .venv, .uv-cache, .uv-python, bytecode or build output.
- Avoid broad refactors. Add behavior-focused regressions for behavior changes,
  preserve explainable rejections and unrelated user changes.
- Supporting Markdown belongs in docs/, maintenance code in scripts/, L1 policy
  in data/l1/metro/, evaluation data in data/sim/, and sensitive output in
  Git-ignored runs/.

## Progress Updates and Document Maintenance

After each meaningful change, update current status or the relevant roadmap row
and report: what changed and why; affected files/interfaces; verification and
outcomes; risks/blockers/decisions; the single next action.

Keep current state concise. Put historical metrics in linked reports instead
of appending chronology here. Distinguish committed baseline, working-tree
implementation, offline fixtures and live acceptance. Preserve roadmap IDs.
Close audit issues only with regression/acceptance evidence and a fix revision
when available. Documentation edits alone close no implementation issue.
