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

## Planned adapters

1. Amap geocoding, public-transit route planning, POI search, and weather.
2. Cached route matrices with provider timestamps and failure handling.
3. Restaurant selection inside the chosen area.
4. QQ shadow mode that drafts replies without sending automatically.
5. Model and reasoning-effort evaluation on a fixed scenario set.

Secrets belong in environment variables or a local `.env` file that is never
committed. Do not send QQ passwords, verification codes, or API keys in chat.
