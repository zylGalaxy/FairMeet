# Scoring Policy

Apply hard constraints first:

- Candidate price floor must not exceed the per-person budget.
- At least one catalog cuisine must remain after cuisine exclusions.
- A route must exist and be available for every participant.
- Each route must satisfy that participant's maximum travel time.
- Total outdoor walking must fit the request limit. In adverse weather the
  effective limit is capped at 400 meters.

Score surviving areas from a base of 100. Penalize worst travel time, average
travel time, travel-time spread, transfers, and maximum outdoor exposure. Add
bonuses for requested-cuisine coverage, restaurant density, and sheltered
access. Sheltered access receives more weight in adverse weather.

The default weights live in `fairmeet.ranker.RankingPolicy`. Keep them fixed
during model comparisons. A model may explain the scores but must not alter
weights between candidates or bypass hard constraints.

For evaluation, record hard-constraint violation rate, route/tool correctness,
worst commute, commute spread, preference coverage, unnecessary questions,
dialog turns, latency, cost, and final acceptance.

