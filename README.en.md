# FairMeet

FairMeet is an LLM-directed group dining planner for 2-10 people in Shanghai.
It interprets a bounded, group-scoped slice of natural group chat, uses deterministic
route/weather/POI tools for facts, and helps the group compare commercial-area
and restaurant combinations. A candidate area can be kept open while the group
chooses a cuisine; restaurant results may then be compared across several
candidate areas before a final choice.

The main product entry is the Aurabot group command /吃什么. The Python core
also runs offline. OneBot Shadow, QQ Shadow and the calibration CLIs remain
compatibility and evaluation tools. See the [current implementation and
verification notes](docs/PROJECT_SIMPLIFICATION.md).

The first milestone is intentionally offline and deterministic. Route, weather,
geocoding, and POI providers expose typed responses with source timestamps and
explicit timeout/unavailable/stale states. Fixtures exercise those contracts so
ranking behavior can be tested before connecting live APIs or a chat platform.

## Current scope

- Support groups of 2 to 10 people.
- Keep a complete 29-center municipal baseline from Shanghai's Commercial
  Space Layout Special Plan (2022-2035), plus explicitly labeled meal hubs.
- Enforce route availability and explicit travel limits. Check known restaurant
  prices and exclusions after area approval. Preserve unknowns as caveats.
- Rank surviving areas by worst commute, average commute, commute spread,
  transfers, outdoor exposure, cuisine coverage, restaurant density, and
  sheltered access.
- Return score components and rejection reasons for interview-friendly
  explainability.
- Provide a project-local Codex Skill in `skills/shanghai-meal-planner`.
- Provide a temporary read-only QQ intake Skill in
  `skills/qq-visible-chat-reader`; it reads only a user-opened visible window,
  uses bounded history scrolling when requested, and never sends or retains raw
  screenshots.

`fairmeet.catalog.PLANNING_CENTERS` contains the 29 municipal centers and their
planning phase/source metadata from the official plan. Its station labels,
price ranges, restaurant density, shelter scores, and walking distances remain
development heuristics until provider adapters refresh them. `MEAL_HUBS` holds
practical dining areas that are useful for meals but are not additional
municipal planning centers. Neither collection is a live statement about
station exits, mall connections, restaurant availability, or current transit
conditions.

Planning source: <https://www.shanghai.gov.cn/gwk/search/content/29c11c419fbc40dc9f10213a37dea7d4>

## Run

With Python 3.11 or newer:

```powershell
python -m unittest discover -s tests -v
python -m fairmeet.demo
python -m fairmeet.cli examples/demo_request.json
```

The CLI accepts a JSON file or `-` for standard input. Its schema is documented
in `skills/shanghai-meal-planner/references/schemas.md`.

## Provider boundary

`fairmeet.providers` defines the provider protocols and `ProviderResponse`.
`fairmeet.fixtures` implements deterministic local providers, including failure
states. The ranker accepts normalized domain objects and never imports a
network client.

## Current integration work

Aurabot now has a group-scoped `/吃什么` meal module: explicit start, natural
follow-ups, L1 area comparisons, delivered ranking references and approved POI
selection share one host sender. Install with `scripts/install_aurabot_meal.ps1`.
See [current verification](docs/PROJECT_SIMPLIFICATION.md) and [original installation notes](docs/AURABOT_MEAL_SESSION_IMPLEMENTATION_2026-11-03.md)
for settings, synthetic replay evidence and the live group acceptance boundary.
This entry does not yet wire live Taxi routing or restore meals after restart.

Pure L1 scores every reachable catalog area locally and displays the highest
ranked survivors after filtering. Only mixed live routing shortlists before the
provider matrix. See [metro refresh notes](docs/README_L1_METRO.md).

The Aurabot coordinator binds explicit approval to a delivered ranking. If the
budget is missing, a confirmed budget question can be answered once without
repeating that choice. The original approval and travel constraints are checked
again before the search.

Restaurant selection is a second call. `QQShadowRuntime.process_area_selection`
accepts one or more explicitly selected names from the preceding ranking,
rejects unknown/unselected areas before any provider call, and runs a 1.5 km
anchor-radius POI search for each accepted area. Output stays grouped by area
and every restaurant retains source time plus unresolved price, opening-hours,
capacity, or indoor-access caveats.

## Manual QQ shadow test

The first QQ workflow is deliberately offline and unsent. A fixture extractor
reads locations, time, budget, cuisines, and travel limits from a manually
authored message context; route estimates come from the synthetic L1 snapshot.

For temporary native-window intake, invoke `$qq-visible-chat-reader` after
opening the exact QQ group conversation. It produces a pseudonymized constraint
record from current visible pixels (or up to 50 messages of explicitly requested
history) and saves it as UTF-8 JSON under the Git-ignored
`runs/qq-visible/<capture-id>/context.json`. It does not access QQ credentials,
hidden databases, attachments, or a send control; screenshots and unminimized
raw chat exports are not persisted.

```powershell
.venv\Scripts\python.exe -m fairmeet.qq_shadow_cli `
  examples/qq_shadow_messages.json
```

The command prints a JSON result with `status`, `draft_reply`, `ranking`, and
`sent: false`. After the group selects one or more returned areas, the runtime's
second-stage API produces `restaurant_groups` and a separate unsent restaurant
draft; no restaurant lookup occurs during the first-stage command. By default
the command writes only a minimized `audit.json` under `runs/<run_id>/`; it
contains status and counts but no message text, participant identity, ranking,
or draft. Use `--no-record` for a console-only run. `--replayable-record`
explicitly retains messages and outputs and is only for approved synthetic
fixtures, never live QQ intake. The sample topology and messages are synthetic
development fixtures, not live route or restaurant facts.

### OneBot-compatible QQ + DeepSeek V4 inbound planner

The QQ transport (currently supplied by the operator's renka-bot deployment)
stays outside the planner and crosses the existing text-only OneBot v11
boundary. `fairmeet-onebot-shadow` listens on
`ws://127.0.0.1:8765/onebot/v11/ws`, requires a separate Bearer token and an
explicit group allowlist, drops non-text segments and raw events, pseudonymizes
sender/message IDs before DeepSeek, and produces `sent: false` drafts. Accepted
allowlisted text and FairMeet's outbound replies are also retained locally as
daily JSONL with direction, group, sender, message ID, timestamp, normalized
text, and trigger flag. Operational events
such as connection authentication, rejection reason, context emission,
planning result, and delivery receipt are written to a separate daily audit
JSONL file and echoed to the terminal. Normal OneBot lifecycle and 30-second
heartbeat frames are silently counted in memory rather than recorded as
`event_rejected` noise.
Only a direct @bot mention triggers FairMeet; `@all` and mentions of other
members remain anonymized conversational context. A direct mention wakes the
semantic controller: dining requests enter planning, while ordinary questions,
casual conversation, and bounded group-message summaries use `RESPOND` and skip
weather, routing, and POI tools. A non-empty direct mention that the model still
classifies as `IGNORE` receives a short local help reply when `--send-drafts`
is enabled. Each accepted @bot trigger first shows the model only the latest 12
messages and the count of additional per-group history available. If that
preview is insufficient, the model also receives the oldest/newest available
history timestamps and may issue `READ_MORE` repeatedly; every
request prepends the next older timestamped page (50 messages by default), up
to the configured 500-message/7-day active-context bounds. The per-group
window is not cleared after a trigger, and successfully delivered Bot replies
are retained with role `assistant`, so later turns can resolve references to
earlier answers. Accepted messages remain available from the local daily JSONL
after process restarts. No
response keyword or command grammar selects planning, history expansion, or
memory management—the model decides semantically from references, topic
continuity, timestamps, and the requested task. Users never need to mention a
restart or explicitly command it to read history.
When the transcript clearly moves to another topic or meal, the model may name
the earliest relevant visible message as a new soft boundary. FairMeet validates
and persists that boundary, then reruns the request on the clean suffix. A new
@Bot mention or process restart is never a boundary by itself.
By default it emits no OneBot action. With the explicit
`--send-clarifications` flag, it may send only a fixed local missing-field
clarification to the same allowlisted group and triggering message. The model
chooses the action semantically, but cannot author this outbound path. With the separately
explicit `--send-drafts` flag, `draft_ready`, `no_candidate`, and
`needs_live_routing`, structured-memory confirmation, ordinary chat/summary
text, and a fixed sanitized failure fallback are sent directly to that group.
Provider details and raw model output remain local; failures never cause the bot
to invent weather, route, or restaurant facts. OneBot delivery acknowledgements are
audited without retaining QQ message IDs. DeepSeek V4 Flash and V4 Pro use JSON
Object mode. Common model drift—extra fields, code fences, action casing,
numeric strings, or a malformed optional memory operation—is normalized or
dropped locally before deterministic identity, authorization, and planning
constraints are enforced.

The live planner also maintains local structured participant memory for
`location`, `cuisine_preference`, and `dietary_restriction`. Raw QQ numbers are
not written to the database: a deployment-only secret derives an HMAC identity
key. Memory values themselves are stored locally in clear text and must be
treated as sensitive user data. The model can add memories from clear
participant-owned meal statements and can process natural-language deletion or
update requests. It sees only the current participants' memories. Up to three
historical locations are ordered by usage count and recency and are offered for
confirmation; a remembered address is never silently treated as the current
origin.

QQ input remains an ordinary natural-language transcript: users do not fill a
form or follow keywords. DeepSeek resolves conversational meaning, corrections,
relative dates, budgets, and travel intent. The structured decision is only the
typed boundary to deterministic planning tools. Model-visible timestamps are
normalized to China Standard Time (UTC+8, represented as `Asia/Shanghai`), and required gaps are recomputed from the model's
final state instead of trusting a possibly stale self-reported missing list.

The live model path also accepts one speaker describing two or more people,
for example: `@FairMeet 我们两个人，一个在徐家汇，一个在张江高科，找个地方吃饭`.
Unidentified people become meal-scoped temporary participants, not QQ identities
or long-term memory owners. Date, exact time, and budget may remain unknown for
the initial area comparison. Date-only and vague time expressions are retained
without inventing a clock time; uncertain locations prompt for a nearby station.
Recent Shanghai day/night forecasts list available dates and rain/snow reminders.
Without a meeting date, those forecasts do not change the shortlist's ranking;
an unavailable forecast does not prevent area comparison. Restaurant filtering
still requires budget and explicit approval of a ranked area. See the
[implementation and verification report](docs/FLEXIBLE_MEAL_PLANNING_2026-10-26.md).

The live command is opt-in and requires local DeepSeek, OneBot, and Amap secrets:

```powershell
uv run --env-file .env fairmeet-onebot-shadow --check-config
uv run --env-file .env fairmeet-onebot-shadow
uv run --env-file .env fairmeet-onebot-shadow --send-clarifications
uv run --env-file .env fairmeet-onebot-shadow --send-clarifications --send-drafts
```

Do not add real values to `.env.example` or chat. See
[`docs/NAPCAT_DEEPSEEK_SHADOW_RUNBOOK.md`](docs/NAPCAT_DEEPSEEK_SHADOW_RUNBOOK.md)
for NapCat settings, key handling, acceptance checks, account isolation, and
rollback. Draft printing is disabled unless `--print-drafts` is explicit.
Clarification sending is disabled unless `--send-clarifications` is explicit.
Planning-result sending is disabled unless `--send-drafts` is explicit.
The live JSONL directory defaults to `runs/onebot-live/` and can be changed with
`FAIRMEET_ONEBOT_LOG_DIR`. Files are named `messages-YYYY-MM-DD.jsonl` and
`audit-YYYY-MM-DD.jsonl`; the whole `runs/` tree remains Git-ignored. Additional
history exports can be supplied through `FAIRMEET_ONEBOT_HISTORY_PATHS` (use
semicolon-separated paths on Windows). A path may name one `.json`, `.jsonl`,
or `.txt` file, or a directory containing those files. JSON accepts an array or
`{"messages": [...]}`; JSONL accepts one object per line. Message objects use
`group_id`, `sender_id`, `message_id`, `message_at`, and `content`. Plain TXT
uses tab-separated `message_at`, `group_id`, `sender_id`, `message_id`, and
`content`. This imports local data only; it does not ask QQ for server-side
history that was never logged or exported.

## Simulated evaluation dataset

FairMeet-Sim-1K lives under `data/sim/fairmeet-sim-1k-v0/` as deterministic
JSONL splits (600 dev, 200 validation, 200 test). Its 1,000 synthetic group-chat
windows follow the exact 12-category quotas, use disjoint template-family
namespaces across splits, and include Hidden Space plus Gold state labels.

```powershell
.venv\Scripts\python.exe scripts\generate_fairmeet_sim_1k.py
```

Generation performs zero network calls. See `data/sim/README.md` and the source
rules in `docs/datasets/` for the schema, quotas, and validation policy.

The independent `data/sim/fairmeet-travelmode-50-v0/` benchmark reuses the
same label-isolated JSONL boundary for Taxi-first extraction. Its fixed
distribution is 30 all-Metro, 10 explicit-Taxi, 5 conditional-Taxi, 3
Metro-to-Taxi corrections, and 2 Taxi-to-Metro corrections. Every case also
contains negated, questioned, third-person, and unrelated-trip Taxi mentions.

```powershell
.venv\Scripts\python.exe scripts\generate_travelmode_50.py
.venv\Scripts\python.exe -m unittest tests.test_travelmode_dataset -v
```

See `docs/TRAVELMODE_50_DATASET.md` for the Luna Max-authored generation rules,
private label contract, and acceptance checks.

A fresh Luna Max `max` run over the frozen 10-case test split reached 10/10
whole-case exact and 30/30 participant travel/provider exact, with no
unsupported or missed Taxi assumptions. This test split has no Metro-to-Taxi
correction case, and the executor interface did not expose native token, cost,
or instrumented latency metadata. See
`docs/TRAVELMODE_50_LUNA_MAX_REPORT.md`.

The QQ wire schema and Sim-1K schema remain separate at their boundaries. Both
are converted to the model-independent `ConversationContext`; benchmark Gold,
Hidden Space, and `generation_trace` stay on the evaluation case and are never
passed to an extractor. Run the deterministic fixture baseline with:

```powershell
.venv\Scripts\python.exe -m fairmeet.sim_eval_cli
# or, after `uv sync --locked`:
uv run fairmeet-sim-eval --split validation
```

The command emits machine-readable JSON containing `total`, `correct`,
`action_accuracy`, `confusion`, `by_split`, and missing-field statistics. This
is an extractor fixture baseline, not a local-LLM or model-comparison result.

For an external executor (such as a Luna Max sub-agent), first export the
label-free visible input and a separate private token mapping. The model file
contains only an opaque `request_token`, `reference_time`,
`trigger_message_id`, and `messages`; it never writes sample ids, split/source
metadata, Gold, Hidden Space, noise, category, or template fields:

```powershell
uv run fairmeet-sim-eval --export-visible runs/sim-visible.jsonl `
  --mapping runs/sim-token-map.jsonl --run-salt "private-run-salt"
```

The executor can return one strict JSON object per line with
`request_token`, `action`, `missing_fields`, `constraints` (containing
`group_constraints` and `participants`), and `hard_conflicts`. Each participant
always has `participant_id` and `origin`, and may add contextual `travel`
(`primary_mode`, `fallback_mode`, `mode_policy`, `evidence_message_ids`) plus
structured `needs` (`max_travel_minutes`, Taxi cost/distance limits).
Score that file against the selected split(s); the private mapping is
mandatory and is consumed only by the scorer:

```powershell
uv run fairmeet-sim-eval --predictions runs/luna-predictions.jsonl `
  --mapping runs/sim-token-map.jsonl
```

The scorer rejects malformed, duplicate, missing, and extra request tokens or
mapping entries and
reports action plus core-state metrics by category and by difficulty. The
simple gate reports `A_clean_dining` plus `K_false_positive` independently;
complex is `B` through `J` plus `L` (870 full-dataset cases), excluding `K`.
Acceptance thresholds remain a separate evaluation policy; the CLI does not
manufacture a pass result.

The frozen Luna Max execution run completed all 1,000 cases with 100% simple
action/core-state accuracy and 99.77% complex action plus 98.16% complex
core-state accuracy. See `docs/SIM_1K_LUNA_MAX_REPORT.md` for isolation,
protocol-retry, split, category, and failure details. This result covers the
Luna Max sub-agent backend; it does not claim local-model evaluation.

Next integration work:

1. Amap geocoding, public-transit route planning, POI search, and weather.
2. Connect L1 shortlist output to the existing area ranker.
3. Restaurant selection inside the chosen area.
4. Calibrate QQ shadow output with live Top-K route and POI fixtures while
   keeping automatic sending disabled.
5. Replace the fixture decision backend with local/OpenAI-compatible model
   backends and compare models on the fixed scenario set.

## Amap smoke output

Use `uv` to inject the local `.env` into the process; the Python code reads the
already-injected `AMAP_WEB_KEY` environment variable, with `AMAP_API_KEY` kept
only as a compatibility fallback:

```powershell
uv run --env-file .env python scripts\smoke_amap.py `
  --output tmp/amap_smoke.json
```

Transit candidates containing a bus segment are discarded. Remaining
candidates prefer metro and then shortest duration; if every returned option
uses a bus, the normalized route is marked unavailable. The saved route data
includes `transit_modes` so later ranking and explanations can show the mode.

For the small Sim-1K planning-stage calibration (10 cases, local Top 3, live
route reranking, explicit-area POI search, and request accounting), run:

```powershell
uv run --env-file .env python scripts\calibrate_live_topk.py `
  --samples 10 --top-k 3 --request-interval 0.4
```

The command records endpoint-level attempts, success/errors, latency, cache
hits, and restaurant source times without retaining URLs or the key. See
`docs/SIM_1K_LIVE_TOPK_RESTAURANT_REPORT.md` for the frozen 2026-08-21 result
and the historical outdoor-walking finding. Current code now separates Amap
total walking from known outdoor exposure. Account-wide Amap daily quota
must still be checked in the Amap console because these endpoints do not return
the remaining balance.

## Taxi-first travel mode

The first mixed-mode boundary is now available without changing Sim-1K. A
participant remains Metro by default. Travel mode is resolved from the active
dining conversation, speaker ownership, commitment/negation/question semantics,
and chronological correction; it is not a bare Taxi keyword flag. An explicit
first-person commitment such as “我会打车过去” becomes `taxi/fixed`, “打车太贵”
does not switch mode, and “如果下雨我就打车过去” becomes a conditional Taxi
fallback. `ResolvedOrigin` preserves raw location, coordinates, and optional
metro access; Taxi routing uses coordinates directly through `AmapDriving`.

`MixedModeRouter` combines Amap Transit and Driving, while
`rank_mixed_with_l1` shortlists on Metro riders and retains Taxi riders in the
final fairness matrix. Fare and distance have separate optional limits.
Time fairness uses commute minutes. The fare is a
distance-only upper-bound estimate, not a ride-hailing quote.

Ranked areas now include `participant_routes`, so the QQ draft is structured as
`user | mode | needs` followed by up to three `area: user mode/distance/time`
summaries. L1-only distances are explicitly shown as pending live calibration;
the system does not invent a distance from travel time.

Travel time, outdoor walking, Taxi fare and Taxi distance limits are optional.
Only supplied limits reject routes on these metrics. Weather can influence shelter
scores when passed to the ranker. Aurabot limits weather to dated advisories.
Total walking and known outdoor exposure remain separate estimates. See the
[Taxi plan](docs/FAIRMEET_TAXI_FIRST_INTEGRATION_PLAN.md) for historical milestones.

The first sanitized mixed-mode live case is complete. It uses two Metro riders
and one explicit Taxi rider, then runs L1 Top-3, live Transit + Driving,
controlled area approval, and radius-bounded POI selection:

```powershell
uv --cache-dir .uv-cache run --env-file .env python `
  scripts\calibrate_mixed_live_case.py --top-k 3 --request-interval 0.4
```

The accepted batch made 11 successful Amap calls with no errors and preserved
Taxi mode throughout. Raw output stays in ignored `runs/`; normalized evidence
and API accounting are in `docs/MIXED_MODE_LIVE_CALIBRATION_REPORT.md`.

Secrets belong in environment variables or a local `.env` file that is never
committed. Do not send QQ passwords, verification codes, or API keys in chat.

## License

FairMeet code and documentation are available under the [MIT License](LICENSE).
See [third-party notices](THIRD_PARTY_NOTICES.md) for the metro data.

The meme in the Chinese README was sourced online and is excluded from the
MIT license. Rights holders can contact the maintainers to request removal.
