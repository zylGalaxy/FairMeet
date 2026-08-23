---
name: shanghai-meal-planner
description: Plan fair group meals in Shanghai for 3-10 people by extracting chat constraints, selecting a commercial area using public-transit and weather data, explaining tradeoffs, and then narrowing restaurants. Use for group dining coordination, meetup-area comparison, bad-weather walking constraints, or model evaluation of this workflow.
---

# Shanghai Meal Planner

Follow a two-stage decision: select areas, obtain explicit group acceptance,
and only then select restaurants inside each accepted area.

## Workflow

1. Extract participants, raw origins, meeting time, per-person budget,
   cuisine preferences, exclusions, dietary constraints, travel limits, and
   explicit travel-mode statements. Default to Metro; never infer Taxi consent.
2. Ask only for missing information that can materially change the result.
   Never request exact home addresses when a nearby station or landmark works.
3. Validate a group size of 3-10. Keep uncertain preferences explicit instead
   of silently inventing defaults.
4. Resolve real coordinates separately from metro access. Obtain geocoding,
   Metro/Taxi routes, and forecast weather from tools. Never use
   model memory as evidence for routes, exits, closures, walking distance,
   weather, or restaurant availability.
5. Build a route matrix from every participant to each candidate area. Use
   Driving only for an explicitly Taxi participant (or an explicit fallback),
   and preserve mode, provider, retrieval time, distance, fare caveat, and errors.
6. Apply hard constraints before scoring. Run the deterministic FairMeet ranker
   using the schema in `references/schemas.md` and the policy in
   `references/scoring-policy.md`.
7. Present no more than three areas. For each, state the worst commute, commute
   spread, mode-specific burden, transfers, known outdoor exposure, total
   walking, weather suitability, budget fit, and the main tradeoff. Keep Taxi
   cost separate from minutes and label estimates, mock, or stale inputs clearly.
8. Ask the group to vote or veto. Record the reason for a veto, then rerank.
9. After area selection, verify every selected name came from the preceding
   ranking, then search live restaurant POIs within 1.5 km of each selected
   area's anchor. Keep results grouped by area and verify opening hours, price,
   cuisine, dietary constraints, capacity, and current availability. Do not
   call the POI provider before explicit selection.

For local workflow testing, use `fairmeet-qq-shadow` with a manually authored
QQ context. Treat its synthetic topology and fixture extractor as development
inputs; do not present them as live transit or restaurant facts.

## Safety And Platform Boundaries

- Treat `fairmeet.catalog` as development seed data, not live facts.
- Fail visibly when route or weather data is missing; do not fabricate it.
- Keep API keys in local environment variables and out of chat and Git.
- For QQ integration, use a separate adapter and begin in shadow mode. Never
  request or store a QQ password, verification code, or session credential.
- Prefer official bot APIs. Require local interactive login for any account
  flow and keep automatic sending disabled until explicitly approved.
