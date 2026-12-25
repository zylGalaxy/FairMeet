# Mixed-mode live calibration report (2026-08-23)

## Scope and privacy

This is a controlled planning-stage calibration, not model evaluation and not
an automatic QQ send. The chat uses role labels plus public landmarks only:

- Metro West: Hongqiao Railway Station
- Metro East: Zhangjiang High Technology Park
- Taxi participant: Shanghai Gongqing National Forest Park

The committed case contains no personal address, account identifier, QQ
credential, API key, coordinate, phone number, or raw user chat. The raw local
report stays under ignored `runs/`; the normalized evidence below omits POI
addresses, phone numbers, provider IDs, coordinates, and request URLs.

Fixed weather was used so this run evaluates extraction, origin resolution,
mixed routing, fairness ranking, area approval, and POI selection rather than
weather-provider variability.

## Reproducible command

```powershell
uv --cache-dir .uv-cache run --env-file .env python `
  scripts\calibrate_mixed_live_case.py --top-k 3 --request-interval 0.4
```

Live execution is opt-in. The key is read from the ignored `.env` file and is
never saved in the report.

## Final accepted run

- Status: `completed`
- Route matrix fetched at: `2026-08-23T08:58:54.069311+00:00`
- Explicit controlled approval: live Top-1 only
- Approved area: People's Square
- Mode integrity: passed; the Taxi participant stayed Taxi on every candidate
- Automatic QQ send: false
- Taxi origin metro access: nearest station 1,455 m away, outside the 1,200 m
  usable-walk threshold

Live Top-3:

| Area | Score | West Metro | East Metro | Taxi | Taxi distance | Taxi estimate |
|---|---:|---:|---:|---:|---:|---:|
| People's Square | 82.58 | 38 min | 33 min | 38 min | 14.430 km | ¥49.20 |
| 南京西路 | 80.49 | 35 min | 34 min | 36 min | 19.221 km | ¥68.77 |
| Jing'an Temple | 78.95 | 29 min | 34 min | 43 min | 21.651 km | ¥79.10 |

Taxi estimates use the recorded Shanghai distance-only upper-bound policy.
They are not ride-hailing quotes and exclude waiting plus holiday surcharges.

The approved-area POI call returned current Amap dining records. Two selected
items were normal Chinese restaurants. A third item was classified by Amap as
a dessert shop; that observation added a deterministic rejection rule for
known dessert, bakery, cold-drink, ice-cream, cafe, tea-house, and bar POIs.
Capacity and indoor access remain provider-unknown and are still shown as
caveats rather than invented facts.

## Amap usage

Final accepted batch:

| Endpoint | Successful calls |
|---|---:|
| `/v3/geocode/geo` | 1 |
| `/v3/direction/transit/integrated` | 6 |
| `/v3/direction/driving` | 3 |
| `/v3/place/around` | 1 |
| **Total** | **11** |

All 11 calls succeeded, with zero provider errors and zero exceptions. Total
measured HTTP time was 3.361 seconds; p50 was 0.249 seconds and p95 was 0.880
seconds. Account-wide remaining quota is not returned by these endpoints and
must still be checked in the Amap console.

Calibration audit before the accepted case:

1. A sandbox-only attempt recorded one network exception and did not receive a
   provider response.
2. Qingpu Outlets made one successful geocode call, then correctly stopped
   because its nearest metro access was 893 m, inside the 1,200 m threshold.
3. Chenshan Botanical Garden made 10 successful calls (1 geocode, 6 Transit,
   3 Driving), then correctly rejected all areas because Taxi distance, fare,
   and time exceeded the participant's hard limits. It made no POI call.

Across provider-reached batches, 22 Amap calls succeeded: 3 geocoding, 12
Transit, 6 Driving, and 1 POI. The sandbox exception is reported separately and
is not counted as a successful Amap call.

## Acceptance and remaining boundary

T3 acceptance is met: a sanitized explicit-Taxi case completed geocoding,
local L1 shortlist, live Transit + Driving, mixed fairness, controlled area
approval, and accepted-area POI selection with secret-free call accounting and
no silent mode switch or automatic send.

Provider-backed capacity and indoor confirmation remain incomplete. The next
Taxi-first action is TravelMode-50; it must be a new dataset and must not rewrite
the frozen Sim-1K evidence.
