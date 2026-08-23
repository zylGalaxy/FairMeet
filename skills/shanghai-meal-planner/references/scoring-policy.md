# Scoring Policy

Apply hard constraints first:

- Candidate price floor must not exceed the per-person budget.
- At least one catalog cuisine must remain after cuisine exclusions.
- A route must exist and be available for every participant.
- The route mode must match the participant's explicit/default policy. Never
  replace default Metro with Taxi without an explicit fallback.
- Each route must satisfy that participant's maximum travel time.
- Known outdoor exposure must fit the request limit. The normal default is
  1000 meters; in adverse weather the effective limit is capped at 500 meters.
- Taxi routes require distance and fare estimates and must satisfy that
  participant's Taxi safety limits.

Score surviving areas from a base of 100. Penalize worst travel time, average
travel time, travel-time spread, transfers, total walking, and maximum known
outdoor exposure. Add
bonuses for requested-cuisine coverage, restaurant density, and sheltered
access. Sheltered access receives more weight in adverse weather.

Keep Taxi fare and distance as separate secondary burdens/tie breakers; never
convert yuan or kilometers into commute minutes. Explicit safety limits remain
hard constraints.

The default weights live in `fairmeet.ranker.RankingPolicy`. Keep them fixed
during model comparisons. A model may explain the scores but must not alter
weights between candidates or bypass hard constraints.

For evaluation, record hard-constraint violation rate, route/tool correctness,
worst commute, commute spread, preference coverage, unnecessary questions,
dialog turns, latency, cost, and final acceptance.
