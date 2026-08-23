# FairMeet Taxi-first integration plan

This plan adapts `FairMeet_Next_Development_Plan_Taxi_First.md` to the current
repository without invalidating the frozen Sim-1K/Luna evidence.

## Decisions for the current architecture

1. **Compatibility-first origin migration.** `Participant.origin` remains the
   raw location string accepted by existing JSON, QQ, fixtures, and Sim code.
   Optional `ResolvedOrigin` now carries canonical coordinates and
   `MetroAccess`. Mixed routing consumes those coordinates directly for Taxi;
   a metro station is only required for a Metro participant.
2. **Contextual Taxi consent, not direct matching.** Default remains
   `metro/default`. The resolver consumes the active dining window, speaker,
   commitment/question/negation semantics, and message order. “我会打车过去”
   produces `taxi/fixed`; “打车太贵” and “我会打车过去吗” do not; an unrelated
   ride before the dining context is not reused. “如果下雨我就打车过去” is a
   `metro -> taxi` conditional fallback, and a later explicit correction wins.
   Evidence message IDs are retained in the structured state.
3. **Walking semantics are separated.** Amap transit `walking_distance` is now
   stored as total walking and is a soft burden. It is no longer asserted to be
   outdoor exposure. Only provider-backed `outdoor_walk_meters` plus the area
   indoor-anchor walk participates in the outdoor hard constraint.
4. **Small threshold relaxation.** The normal known-outdoor limit is 1000 m
   (previously 800 m); adverse weather caps it at 500 m (previously 400 m).
   Explicit user limits still override the normal default.
5. **Taxi burden stays separate from minutes.** Estimated fare and distance
   are reported separately and used as deterministic hard safety limits/tie
   breakers, not converted into travel minutes. Development defaults are
   ¥120 and 40 km per Taxi participant until the user states tighter limits.
6. **Fare is an estimate, not a quote.** The distance-only upper-bound policy
   uses the Shanghai Transport Commission tariff (base up to ¥16/3 km,
   ¥2.7/km thereafter, 50% long-distance increment after 15 km, night/peak
   multipliers). It excludes low-speed waiting and holiday surcharges and does
   not claim to predict ride-hailing platform prices.

## Implementation stages

### T1 — Travel-mode core (`done`)

- `ResolvedOrigin`, `MetroAccess`, and `TravelPreference` domain contracts.
- `metro | taxi` route mode plus distance, total walking, outdoor exposure,
  and Taxi estimate fields.
- Contextual Taxi/correction extraction in the deterministic QQ fixture, with
  an injectable production resolver and auditable evidence IDs.
- Hard mode, Taxi cost, Taxi distance, and known-outdoor checks.
- Structured `user + travel + needs` state and per-user route summaries on
  every ranked area; unknown L1 distance is labeled for live calibration.

Acceptance evidence: `tests/test_travel_mode.py` covers explicit consent,
unrelated context, questions, third-party mentions, conditional fallback,
mode correction/evidence, fare bands, hard cost limits, walking semantics, and
QQ shadow refusal to substitute Metro.

### T2 — Mixed route provider (`done` for offline/fake-provider boundary)

- `AmapDriving` normalizes driving duration/distance and estimates fare.
- `MixedModeRouter` partitions participants by primary mode and uses fallback
  only when explicitly represented.
- `rank_mixed_with_l1` shortlists on Metro riders, keeps Taxi riders in the
  final live fairness matrix, and derives Taxi points from `ResolvedOrigin`.

Acceptance evidence: a 2-Metro + 1-Taxi regression completes without a metro
station for the Taxi participant and records Taxi cost/distance in each area.

### T3 — Real Taxi-only participant case (`planned`)

Freeze one consented real/sanitized case with 2-4 Metro riders and one Taxi
rider whose origin has real coordinates but unusable metro access. Run:

```text
chat -> extraction -> geocode/origin resolution -> L1 shortlist
     -> Amap Transit + Driving -> mixed fairness -> accepted area -> POI
```

Required evidence: secret-free tool log, per-mode API counts, route timestamps,
estimated-fare caveats, no silent mode switch, and no automatic QQ send.

### T4 — TravelMode-50 (`planned`)

Create a new dataset rather than rewriting Sim-1K:

- 30 all Metro
- 10 explicit Taxi
- 5 conditional Taxi
- 3 Metro-to-Taxi corrections
- 2 Taxi-to-Metro corrections

Score extraction, corrections, origin resolution, provider switching, mixed
fairness, hard violations, and unnecessary Taxi assumptions.

### T5 — New baseline / Qwen / QQ (`planned`)

Freeze Sim-1K plus TravelMode-50, prompt/Skill, schemas, route configuration,
and metro snapshot before comparing Qwen. QQ stays shadow-only until the mixed
live case and TravelMode-50 pass.

## Known boundaries

- All-Taxi group candidate generation is not implemented; the current mixed
  L1 planner requires at least one Metro participant.
- QQ shadow records explicit Taxi and returns `needs_live_routing`; it does not
  fabricate an offline Metro result. The live origin/router boundary must be
  injected before it can draft a mixed recommendation.
- Conditional Taxi is emitted by the fixture resolver; `last_resort` remains a
  contract/router capability without a fixture-language rule.
- No new live Amap call was made for this change. The Driving adapter is covered
  with deterministic payloads first.

## Single next action

Add one sanitized, explicitly consented mixed-mode real case with coordinates
and run a throttled Amap Transit + Driving smoke calibration before building
TravelMode-50.
