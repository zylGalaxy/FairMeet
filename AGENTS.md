# FairMeet Project Instructions

## Mission

Build a defensible Shanghai group-dining Agent for 3-10 people. The Agent
extracts constraints from chat, selects a commercial area before selecting a
restaurant, and explains fairness, weather, transit, and trade-offs. Deterministic
tools own facts and hard constraints; an LLM owns extraction, tool selection,
clarification, negotiation, and explanation.

## Current Status

- Repository: `main` tracks `origin/main`; local work currently includes the
  provider contracts, Amap adapter skeleton, and L1 metro cache foundation.
- Environment: `.venv` is managed by `uv`; Python 3.12.11; `uv.lock` is checked
  in.
- Completed: offline domain models, a 29-center municipal registry from the
  official 2022-2035 plan, four explicitly labeled meal hubs, hard-constraint
  filtering, explainable area ranking, JSON CLI, demo request, local Codex
  Skill, provider contracts and deterministic fixtures, and the L1 cache/router
  foundation.
- In progress: Amap adapter normalization and L1 snapshot refresh workflow.
  Live smoke output is now saved as normalized JSON; transit selection excludes
  bus segments and prefers metro candidates. Request accounting is secret-free,
  point matrices avoid redundant geocoding, same-station routes are local, and
  live calibration uses bounded QPS throttling/retry.
- In progress: Taxi-first travel mode foundation. `ResolvedOrigin` separates
  raw location, coordinates, and metro access; mode extraction now resolves the
  active dining context, speaker ownership, commitment/negation/question, and
  corrections into auditable `travel` plus `needs` state. Amap Driving and the
  mixed Metro/Taxi router are normalized; Taxi cost/distance remain separate
  burdens. Ranked areas expose per-user route distance/time/source, with unknown
  L1 distance explicitly pending live calibration. No live Driving call has
  been made. Context/output regressions and the full offline suite pass (79
  tests); the real consented mixed-mode calibration remains pending.
- Completed for MVP: QQ shadow-mode runtime with offline replay and unsent
  draft generation.
- In progress: the restaurant-stage minimum gate now requires explicit area
  approval and supports one or more selections from the preceding ranking. It
  validates every selected name before any provider call, searches a 1.5 km
  radius around each selected area's anchor, filters known budget/cuisine
  violations, groups output by area, retains source times, and exposes missing
  capacity/indoor facts. Opening-hours/capacity/indoor hard-fact coverage is not
  complete.
- In progress: evaluation data foundation. FairMeet-Sim-1K v0 now has 1,000
  deterministic synthetic conversation windows, exact taxonomy/noise quotas,
  evidence-backed Hidden Space and Gold labels, offline location fixtures,
  correction/conflict coverage, rule-shaped evidence timing, and genuinely
  disjoint surface plus conversation-act templates across splits.
- Added a model-independent `ConversationContext`, QQ/Sim boundary adapters,
  label-isolated Sim-1K loader, and an executable fixture-extractor benchmark
  baseline. Added an opaque request-token visible export with a private scorer
  mapping, strict file prediction backend, and category/difficulty state
  scorer. A frozen Luna Max sub-agent run now covers all 1,000 cases: simple
  action/core-state is 100%, complex action is 99.77%, complex core state is
  98.16%, and explicit hard-conflict handling is 100%. Local-LLM execution,
  cross-model comparison, cost/latency capture, and planning-stage scoring
  remain unfinished; the fixture baseline must not be described as model
  evaluation.
- Current focus: manually replayed QQ messages now produce a structured
  constraint record, L1 area ranking, and an unsent draft reply. A frozen
  10-case Sim-1K live Top-3/restaurant calibration is complete: the controlled
  batch made 72 successful Amap calls, avoided 21 route calls with cache/local
  proximity, and reached restaurant search in 3/10 cases. The main blocker is
  that Amap total walking was treated as outdoor exposure, causing conservative
  rejection in the other seven cases. Current code now separates total walking
  from known outdoor exposure and uses a 1000 m normal / 500 m adverse-weather
  default. The next action is one sanitized real mixed-mode Transit + Driving
  case. See `docs/SIM_1K_LIVE_TOPK_RESTAURANT_REPORT.md` and
  `docs/FAIRMEET_TAXI_FIRST_INTEGRATION_PLAN.md`.
- Repository layout: supporting Markdown lives under `docs/`; executable
  maintenance code lives under `scripts/`; L1 policy data lives under
  `data/l1/metro/`; generated evaluation data lives under `data/sim/`.

## Roadmap

Track each item as `planned`, `in progress`, `blocked`, or `done` in the next
progress update. Do not mark an item `done` without its acceptance check.

1. **Provider contracts and fixtures** (`done`)
   - Define typed contracts for geocoding, transit matrix, weather, and POI
     providers.
   - Add recorded fixtures for success, timeout, unavailable route, and stale
     weather responses.
   - Acceptance: met by `tests/test_ranker.py`; the ranker consumes normalized
     fixture data and imports no network client.
2. **Amap adapters** (`in progress`)
   - Read the API key only from an environment variable.
   - Implement geocoding, public-transit route planning, weather, and POI
     normalization with timestamps and source metadata.
   - Acceptance: live calls are opt-in, errors are visible, and secrets never
     appear in logs, fixtures, Git, or chat.
3. **L1 metro cache and shortlist** (`in progress`)
   - Keep a manually refreshed snapshot under `data/l1/metro/`.
   - Load it read-only and use local Dijkstra to reduce live route calls.
   - Acceptance: offline fixture tests cover station lookup, transfer-aware
     routing, freshness reporting, deterministic Top-K ordering, and feeding
     the normal ranker.
   - A 19-line/405-station snapshot is now present and the upstream bootstrap
     parser accepts both legacy JavaScript keys and current JSON-style keys.
4. **Restaurant stage** (`in progress`)
   - Search only inside explicitly accepted areas; filter budget, cuisine,
     dietary constraints, opening hours, capacity, and indoor access, with
     results grouped by selected area.
   - Acceptance: area approval is required before restaurant search and every
     recommendation cites its source time.
   - The approval-before-provider gate, multi-area 1.5 km fixture workflow, and
     a 3-sample live POI exercise meet those checks; provider-backed opening,
     capacity, and indoor confirmation remain.
5. **Codex Skill workflow and evaluation** (`in progress`)
   - Add structured group-chat state, clarification policy, vote/veto state, and
     50-100 fixed scenarios.
   - Compare model and reasoning strength with identical tools and fixtures.
   - FairMeet-Sim-1K v0 generation and automatic structural validation are in
     place. Semantic acceptance tests now cover evidence recoverability, noise
     ratios, correction fields, conflict handling, mixed spans, timing, seeds,
     and split leakage. The model-independent loader, label isolation, and
     deterministic fixture baseline runner are covered. Luna Max execution and
     its auditable report are complete; local-model comparison, cost/latency,
     ablation reporting, and planning-stage scoring remain.
   - Acceptance: report hard-constraint violation rate, route/tool correctness,
     unnecessary questions, latency, cost, and acceptance rate.
6. **QQ shadow adapter** (`done`)
   - Parse a manually supplied QQ context, generate a plan, and write a draft
     plus replayable run record.
   - Acceptance: `fairmeet-qq-shadow` handles trigger, clarification, and
     draft-ready states with no automatic sending or credential handling;
     covered by `tests/test_qq_shadow.py`.
7. **Resume evidence package** (`planned`)
   - Record architecture, ablations, metrics, failure cases, and a short demo.
   - Acceptance: claims are backed by reproducible commands and captured output.
8. **Taxi-first origin and travel mode** (`in progress`)
   - Preserve raw locations and canonical coordinates without forcing every
     participant to a metro station.
   - Use Taxi only after contextual participant intent; support Metro/Taxi mixed
     route matrices, structured user/mode/needs output, per-user distance
     summaries, cost/distance limits, and correction handling.
   - Acceptance: offline fake-provider mixed routing and extraction regression
     pass; a real consented Taxi-only-participant E2E case, TravelMode-50, and a
     frozen travel-mode baseline remain.

## Working Rules

- Use `uv` and the checked-in lockfile. Prefer `.venv\Scripts\python.exe` on
  Windows when PATH is stale.
- Run `uv sync --locked` and `python -m unittest discover -s tests -v` before
  declaring a code change complete.
- Keep the deterministic core dependency-light and provider-independent.
- Treat the seed catalog as heuristic development data, never as current POI,
  route, closure, weather, or restaurant facts.
- Keep API keys in environment variables and add new local-secret patterns to
  `.gitignore` before using them.
- Never request, store, or transmit QQ passwords, verification codes, cookies,
  or session tokens. Do not enable automatic group messages without explicit
  approval.
- Do not make broad refactors while implementing a roadmap item. Update tests
  with behavior changes and preserve explainable rejection reasons.
- Do not commit `.venv`, `.uv-cache`, `.uv-python`, bytecode, build output,
  credentials, or raw chat exports.

## Progress Update Format

After each meaningful change, update `Current Status` or the roadmap item and
report:

1. What changed and why.
2. Files or interfaces affected.
3. Verification commands and outcomes.
4. New risks, blockers, or decisions.
5. The single next action.

Keep this file aligned with the actual Git history. A roadmap item is not
complete merely because code exists; tests, fixtures, and acceptance evidence
must be present.
