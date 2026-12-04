# What Companies Ask, Require and Need to Understand

| Question | Answer | Honest gap |
|----------|--------|------------|
| What can consumers rely on? | A contract per dataset: columns and types, keys, ranges, allowed values, freshness, owner | Contracts are enforced by checks, not by blocking publication (a failing contract does not stop consumers by itself) |
| How do you know the data is current? | Freshness per group with its own allowance; it found a real stalled series | Allowances come from the publication pattern and need tuning |
| What would you catch, and what would you miss? | Measured: deterministic faults at the smallest size; volume loss from 25–50%; volatility changes from ×3–×5; **slow drifts never** | Only the faults I injected; unknown unknowns are not measured |
| How often do you alert for nothing? | Volume: 0 of 152 clean weeks; distribution: 11 of 152 (7%, warnings) | One dataset and one period |
| Who is told, how fast, what do they do? | An incident with owner, channel, response time and first action, deduplicated and auto-resolved | No paging integration; routing is a record |
| Can we see lineage? | OpenLineage events (assertions, schema, row counts) and the dbt graph as events | No backend is run |
| What happens when the source breaks its format? | Quarantine upstream (lakehouse project) and schema drift checks here | |
| Does a check ever pass silently when it cannot run? | No: a missing baseline fails, a rule that cannot execute is an error, an unreadable table stops the rest | |
| How is "normal" defined? | Learned from a training period, committed, re-baselined by a reviewed change | Seasonality is not modelled |
| What does it cost? | $0: DuckDB and Python | Time to own the contracts |
| Do alerts expose data? | No: counts and key samples only | |
| How does this relate to dbt tests? | dbt tests protect how a table is built; contracts are the consumer-facing promise, plus freshness, volume and drift that dbt does not do | Some overlap by design |
