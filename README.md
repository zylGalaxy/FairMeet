# FairMeet

FairMeet is a weather-aware and transit-constrained group dining planner for
Shanghai. It turns a group chat into structured constraints, chooses a fair
commercial area first, and only then searches for restaurants in that area.

The first milestone is intentionally offline and deterministic. Route and
weather providers are represented by structured input so ranking behavior can
be tested before connecting live APIs or a chat platform.

## Current scope

- Support groups of 3 to 10 people.
- Enforce budget, route availability, maximum travel time, excluded cuisine,
  and bad-weather outdoor-walking limits.
- Rank surviving areas by worst commute, average commute, commute spread,
  transfers, outdoor exposure, cuisine coverage, restaurant density, and
  sheltered access.
- Return score components and rejection reasons for interview-friendly
  explainability.
- Provide a project-local Codex Skill in `skills/shanghai-meal-planner`.

The data in `fairmeet.catalog` is a seed catalog for development. It is not a
live statement about station exits, mall connections, restaurant availability,
or current transit conditions.

## Run

With Python 3.11 or newer:

```powershell
python -m unittest discover -s tests -v
python -m fairmeet.demo
python -m fairmeet.cli examples/demo_request.json
```

The CLI accepts a JSON file or `-` for standard input. Its schema is documented
in `skills/shanghai-meal-planner/references/schemas.md`.

## Planned adapters

1. Amap geocoding, public-transit route planning, POI search, and weather.
2. Cached route matrices with provider timestamps and failure handling.
3. Restaurant selection inside the chosen area.
4. QQ shadow mode that drafts replies without sending automatically.
5. Model and reasoning-effort evaluation on a fixed scenario set.

Secrets belong in environment variables or a local `.env` file that is never
committed. Do not send QQ passwords, verification codes, or API keys in chat.

