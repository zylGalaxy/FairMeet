# Ranking Input Schema

Pass one JSON object to `python -m fairmeet.cli <file>`.

```json
{
  "request": {
    "participants": [
      {
        "name": "alice",
        "origin": "Hongqiao",
        "max_travel_minutes": 70,
        "resolved_origin": {
          "raw_location": "Hongqiao",
          "latitude": 31.1939,
          "longitude": 121.3205,
          "metro_access": {
            "nearest_station": "虹桥火车站",
            "station_status": "operating",
            "walking_distance_meters": 120,
            "usable": true
          }
        },
        "travel": {
          "primary_mode": "metro",
          "fallback_mode": null,
          "mode_policy": "default",
          "max_taxi_cost_yuan": 120,
          "max_taxi_distance_km": 40
        }
      }
    ],
    "meeting_at": "2026-08-22T18:30:00+08:00",
    "budget_per_person": 120,
    "weather": {
      "condition": "rain",
      "temperature_c": 30,
      "precipitation_probability": 0.8,
      "warning": null
    },
    "preferred_cuisines": ["chinese", "hotpot"],
    "excluded_cuisines": [],
    "max_outdoor_walk_meters": 700
  },
  "candidates": [
    {
      "area": "People's Square",
      "routes": {
        "alice": {
          "travel_minutes": 38,
          "transfers": 1,
          "outdoor_walk_meters": 120,
          "walking_distance_meters": 640,
          "mode": "metro",
          "distance_meters": 18000,
          "estimated_cost_yuan": null,
          "available": true,
          "source": "amap"
        }
      }
    }
  ]
}
```

Every participant must have one route entry for every candidate. A missing or
unavailable route causes that area to fail hard constraints. `walking_distance_meters`
is total route walking and is a soft burden. `outdoor_walk_meters` must be null
unless the provider can defend it as outdoor exposure; the ranker adds the seed
catalog's station-to-indoor walking estimate. Taxi routes require explicit
participant consent, `mode: taxi`, distance, and an estimated cost with source.

Provider adapters should add retrieval timestamps to their own raw records.
The current ranking input is deliberately small and provider-independent.

## Context decision and ranked output

Context extraction is speaker-owned and chronological. A model/adapter may add
the following fields to each participant; these are state produced from the
full active dining conversation, not from a bare mode keyword:

```json
{
  "participant_id": "alice",
  "origin": "张江高科",
  "travel": {
    "primary_mode": "metro",
    "fallback_mode": "taxi",
    "mode_policy": "conditional",
    "evidence_message_ids": ["m3"]
  },
  "needs": {
    "max_travel_minutes": 60,
    "max_taxi_cost_yuan": 100,
    "max_taxi_distance_km": 30
  }
}
```

Every ranked area contains `participant_routes`. Each entry reports
`participant_id`, `mode`, `travel_minutes`, nullable `distance_meters`, walking,
known outdoor walking, Taxi estimate, and source. A null distance means “pending live calibration” and
must not be replaced with an inferred value.

After explicit area selection, the second-stage result adds one
`restaurant_groups` entry per selected area, preserving selection order:

```json
{
  "restaurant_groups": [
    {
      "area": "徐家汇",
      "provider_status": "success",
      "source": "amap",
      "fetched_at": "2026-08-21T18:30:00+08:00",
      "recommendations": [
        {
          "poi": {
            "name": "示例餐厅",
            "area": "徐家汇",
            "price_per_person": 98,
            "rating": 4.6,
            "distance_meters": 320
          },
          "source": "amap",
          "fetched_at": "2026-08-21T18:30:00+08:00",
          "caveats": ["8人接待能力待确认"]
        }
      ]
    }
  ]
}
```

The provider search must be radius-bounded around each selected area's anchor
(1500 m by default). No group may be produced for an area absent from the
preceding ranking or without explicit selection.
