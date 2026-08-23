# Sim-1K live Top-K and restaurant calibration (2026-08-21)

## Scope

This is a planning-stage integration calibration, not a Luna/model/extractor
evaluation. It uses Hidden Space from 10 `PLAN` cases in the Sim-1K test split
as deterministic origin/constraint fixtures. The selection fixes group size at
three and covers one case from each category A through J:

`fm_000083`, `fm_000238`, `fm_000367`, `fm_000496`, `fm_000609`,
`fm_000706`, `fm_000778`, `fm_000841`, `fm_000900`, `fm_000939`.

The local stage used a refreshed 19-line, 405-station L1 snapshot and 10
calibration meal-area anchors, then selected Top 3. Live Amap reranked those
three areas for each case. Weather was a fixed clear fixture; this run did not
call live weather or geocoding because Sim-1K already provides auditable
coordinates.

Reproduction command:

```powershell
uv run --env-file .env python scripts\calibrate_live_topk.py `
  --samples 10 --top-k 3 --restaurant-limit 3 `
  --request-interval 0.4 --qps-retries 2 `
  --output runs\live-calibration-20260821\report-final.json
```

`runs/` is ignored because it contains time-sensitive live provider output.
The API key is read only from the environment and is not retained in the
request audit, output, or this report.

## Final controlled batch

- 10 samples, 90 logical route combinations.
- 69 live Amap transit calls, 18 in-run route-cache hits, and 3 same-station
  local proximity results. All 90 normalized routes were available.
- 72/72 Amap calls succeeded: 69 transit and 3 around-POI searches; zero
  provider errors or network exceptions.
- Call latency: p50 0.278 seconds, p95 0.393 seconds; summed provider wait
  20.784 seconds. Throttling wait is not included in those latency values.
- 3/10 samples retained at least one area after hard constraints. L1 and live
  Top-1 agreed in 2 of those 3 cases. The accepted areas were 徐家汇,
  打浦桥, and 徐家汇.
- The three POI searches each returned 25 nearby dining POIs. The restaurant
  stage emitted three recommendations per accepted area, nine total.
- All nine recommendations had a known Amap per-person price within the sample
  budget and no known excluded-cuisine violation. Every recommendation records
  `amap-web-service` and its fetch time (2026-08-21 11:43:03 to 11:43:20
  Asia/Shanghai).
- Capacity and indoor connectivity remained unknown for all nine and were
  surfaced as confirmation caveats. These are not claimed as satisfied facts.

The seven non-completing samples were not API failures. Every candidate in
those cases was rejected because the normalized outdoor-walk value exceeded
the current 800 m hard limit for at least one participant.

## Amap usage during this task

The table counts HTTP attempts emitted by this task, not billable units and not
the account-wide daily quota.

| Run | Transit attempts | POI attempts | Success | Provider error | Purpose |
| --- | ---: | ---: | ---: | ---: | --- |
| Unthrottled first batch | 72 | 0 | 33 | 39 | Exposed rate-limit instability |
| Throttled one-case pilot | 8 | 1 | 8 | 1 | Captured `CUQPS_HAS_EXCEEDED_THE_LIMIT` and validated the flow |
| Final controlled batch | 69 | 3 | 72 | 0 | Reported result |
| Total | 149 | 4 | 113 | 40 | All calibration attempts in this task |

There were no network exceptions. Amap's route/POI responses do not return the
account-wide daily used/remaining quota, so that value cannot be derived from
the run and must be checked in the Amap developer console. The audit therefore
reports exact task-local attempts, endpoint mix, success/error counts, caching,
and latency without claiming the console quota balance.

## Findings and decisions

1. A minimum 0.4-second request interval (about 2.5 QPS) plus bounded QPS
   backoff produced 72/72 successful final calls. The unthrottled mode is not
   acceptable for calibration runs.
2. The L1/cache boundary avoided 21 of 90 route API calls in the final batch:
   18 duplicates and 3 same-station combinations.
3. At the time of this frozen run, `AmapTransit` mapped Amap's total `walking_distance` to
   `outdoor_walk_meters`. Amap's value can include transfer/in-station walking,
   so this is a conservative upper bound rather than measured outdoor exposure.
   It caused 7/10 samples to fail the outdoor hard constraint and is the main
   calibration blocker.
4. The restaurant gate works as intended for this small run: it searches only
   after explicit test approval of the live winning area, uses a 1.5 km
   around-search, rejects known budget/cuisine violations, and refuses to
   invent missing capacity or indoor facts.
5. The candidate universe was deliberately limited to 10 meal-area anchors.
   These results do not establish acceptance rate for the full 33-area catalog.

## Next acceptance action

Separate total route walking from defensible outdoor-exposure evidence in the
provider/domain contract, add fixtures for both known and unknown exposure,
and rerun the same frozen 10 sample IDs before expanding the restaurant stage.

### Follow-up implementation note (2026-08-21)

The current code now stores Amap total walking separately from known outdoor
exposure and relaxes the normal/default limit to 1000 m (500 m in adverse
weather). The metrics above remain the immutable historical result of the
earlier run and have not been recalculated.
