# FairMeet

FairMeet is a weather-aware and transit-constrained group dining planner for
Shanghai. It turns a group chat into structured constraints, chooses a fair
commercial area first, and only then searches for restaurants in that area.

The first milestone is intentionally offline and deterministic. Route, weather,
geocoding, and POI providers expose typed responses with source timestamps and
explicit timeout/unavailable/stale states. Fixtures exercise those contracts so
ranking behavior can be tested before connecting live APIs or a chat platform.

## Current scope

- Support groups of 3 to 10 people.
- Keep a complete 29-center municipal baseline from Shanghai's Commercial
  Space Layout Special Plan (2022-2035), plus explicitly labeled meal hubs.
- Enforce budget, route availability, maximum travel time, excluded cuisine,
  and bad-weather outdoor-walking limits.
- Rank surviving areas by worst commute, average commute, commute spread,
  transfers, outdoor exposure, cuisine coverage, restaurant density, and
  sheltered access.
- Return score components and rejection reasons for interview-friendly
  explainability.
- Provide a project-local Codex Skill in `skills/shanghai-meal-planner`.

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

The L1 metro foundation now lives in `src/fairmeet/cache` and
`src/fairmeet/routing`. It reads a manually refreshed snapshot, resolves nearby
stations, computes heuristic transfer-aware routes, and returns a deterministic
Top-K area shortlist. It makes zero network calls at runtime. See
`docs/FairMeet_Development_Guide.md` and `docs/README_L1_METRO.md` for the
refresh flow.

`fairmeet.planner.rank_with_l1` connects that shortlist to the existing
deterministic ranker. It accepts already-resolved participant stations and
catalog area profiles, converts L1 estimates into `AreaCandidate` values, and
keeps all budget, weather, cuisine, and route hard constraints in one place.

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

```powershell
.venv\Scripts\python.exe -m fairmeet.qq_shadow_cli `
  examples/qq_shadow_messages.json
```

The command prints a JSON result with `status`, `draft_reply`, `ranking`, and
`sent: false`. After the group selects one or more returned areas, the runtime's
second-stage API produces `restaurant_groups` and a separate unsent restaurant
draft; no restaurant lookup occurs during the first-stage command. By default
the command writes a replayable record under `runs/<run_id>/`.
Use `--no-record` for a dry console-only run. The sample topology and messages
are synthetic development fixtures, not live route or restaurant facts.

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
final fairness matrix. Fare and distance are separate burdens with safety
limits; they are not converted into commute minutes. The fare is a
distance-only upper-bound estimate, not a ride-hailing quote.

Ranked areas now include `participant_routes`, so the QQ draft is structured as
`user | mode | needs` followed by up to three `area: user mode/distance/time`
summaries. L1-only distances are explicitly shown as pending live calibration;
the system does not invent a distance from travel time.

The normal known-outdoor limit is now 1000 m, capped at 500 m in adverse
weather. Amap total walking remains visible as a soft burden but is no longer
misrepresented as outdoor exposure. See
`docs/FAIRMEET_TAXI_FIRST_INTEGRATION_PLAN.md` for completed and pending
acceptance stages.

Secrets belong in environment variables or a local `.env` file that is never
committed. Do not send QQ passwords, verification codes, or API keys in chat.
