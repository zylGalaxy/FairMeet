# Ranking Input Schema

Pass one JSON object to `python -m fairmeet.cli <file>`.

```json
{
  "request": {
    "participants": [
      {"name": "alice", "origin": "Hongqiao", "max_travel_minutes": 70}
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
          "available": true,
          "source": "amap"
        }
      }
    }
  ]
}
```

Every participant must have one route entry for every candidate. A missing or
unavailable route causes that area to fail hard constraints. `outdoor_walk_meters`
is the route provider's outdoor component; the ranker adds the seed catalog's
station-to-indoor walking estimate.

Provider adapters should add retrieval timestamps to their own raw records.
The current ranking input is deliberately small and provider-independent.

