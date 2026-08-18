# FairMeet Project Instructions

## Mission

Build a defensible Shanghai group-dining Agent for 3-10 people. The Agent
extracts constraints from chat, selects a commercial area before selecting a
restaurant, and explains fairness, weather, transit, and trade-offs. Deterministic
tools own facts and hard constraints; an LLM owns extraction, tool selection,
clarification, negotiation, and explanation.

## Current Status

- Repository: `main` tracks `origin/main` at the initial prototype commit
  `d19063a`.
- Environment: `.venv` is managed by `uv`; Python 3.12.11; `uv.lock` is checked
  in.
- Completed: offline domain models, a 29-center municipal registry from the
  official 2022-2035 plan, four explicitly labeled meal hubs, hard-constraint
  filtering, explainable area ranking, JSON CLI, demo request, local Codex
  Skill, and five unit tests.
- Not started: live map/weather adapters, restaurant-stage search, QQ adapter,
  and model/reasoning-effort evaluation.
- Current focus: keep the area-selection core ready for provider adapters
  without allowing live facts to leak into planning metadata, seed metrics, or
  prompts. Provider contracts and deterministic fixtures are now in place.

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
3. **Restaurant stage** (`planned`)
   - Search only inside the accepted area; filter budget, cuisine, dietary
     constraints, opening hours, capacity, and indoor access.
   - Acceptance: area approval is required before restaurant search and every
     recommendation cites its source time.
4. **Codex Skill workflow and evaluation** (`planned`)
   - Add structured group-chat state, clarification policy, vote/veto state, and
     50-100 fixed scenarios.
   - Compare model and reasoning strength with identical tools and fixtures.
   - Acceptance: report hard-constraint violation rate, route/tool correctness,
     unnecessary questions, latency, cost, and acceptance rate.
5. **QQ shadow adapter** (`planned`)
   - Prefer official bot interfaces; start with receive -> draft -> human review.
   - Acceptance: no automatic sending, no password/verification-code handling,
     and a replayable message audit trail.
6. **Resume evidence package** (`planned`)
   - Record architecture, ablations, metrics, failure cases, and a short demo.
   - Acceptance: claims are backed by reproducible commands and captured output.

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
