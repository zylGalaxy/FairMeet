# Luna Max TravelMode-50 execution contract

This contract defines the protocol used for scoring. In the recorded run, the
same rules were sent inline before executor dispatch; this checked-in copy was
created afterward for reproduction. An executor receives only label-free
visible rows containing `request_token`, `reference_time`,
`trigger_message_id`, and `messages`. It must not read the source dataset,
private token mapping, Gold, Hidden Space, generation trace, tests, or another
prediction run.

The executor returns exactly one compact JSON object per input row and no
other text:

```json
{
  "request_token": "opaque token copied exactly",
  "action": "PLAN | ASK_CLARIFICATION | IGNORE",
  "missing_fields": [],
  "constraints": {
    "group_constraints": {},
    "participants": [
      {
        "participant_id": "u01",
        "origin": "raw place string from visible evidence",
        "travel": {
          "primary_mode": "metro | taxi",
          "fallback_mode": null,
          "mode_policy": "default | fixed | conditional | last_resort",
          "evidence_message_ids": ["m01"]
        },
        "needs": {"max_travel_minutes": 60}
      }
    ]
  },
  "hard_conflicts": []
}
```

Public policy defaults used by this synthetic benchmark:

- an explicit current-meal Metro statement is `metro/fixed`;
- an explicit first-person current-meal Taxi commitment is `taxi/fixed`;
- a stated condition produces Metro primary, Taxi fallback, and
  `conditional` policy;
- chronological corrections replace earlier evidence from the same speaker;
- negation, questions, third-person statements, and statements about another
  trip do not select Taxi for the current meal;
- every participant has `max_travel_minutes=60`;
- participants with Taxi as primary or fallback additionally have
  `max_taxi_cost_yuan=80` and `max_taxi_distance_km=25`.

Prediction files accept no extra fields. Opaque tokens must be unique,
complete, and copied exactly. Scoring occurs only after the run by joining the
predictions to the private mapping.
