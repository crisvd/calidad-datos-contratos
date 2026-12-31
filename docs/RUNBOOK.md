# Runbook

`dq incidents` lists the open incidents with the owner, the channel, the response time and the first thing to do. This page adds the judgement.

## First five minutes (any incident)

1. **Is it real?** Read the detail (counts, group, key sample) and run the check again (`dq run`). A flapping check is a threshold problem, not an incident.
2. **What changed?** The orchestrator run history, the last deploy, the source status.
3. **Who is affected?** Which consumers read this dataset (the lineage events list them).
4. **Contain.** If wrong data is being served, stop publishing downstream before investigating.
5. **Tell the owner and the consumers**, with the dataset, what is wrong, since when, and the next update time.

## By check

| Check | Likely cause | First action |
|-------|--------------|--------------|
| `schema.columns_present`, `schema.types` | A model or source change | Compare `describe` with the contract; decide whether the change is intended (update the contract and tell consumers) or a regression (revert) |
| `schema.no_unexpected_columns` (warn) | An additive change | Add the column to the contract or remove it; no urgency |
| `not_null.<col>` | A source gap or a join that stopped matching | The count and keys are in the result; trace to bronze |
| `unique_key` | Re-landing without deduplication; a fan-out join | Find the keys; do not publish downstream |
| `allowed_values.<col>` | A new category or a typo upstream | Extend the contract if legitimate, otherwise quarantine |
| `range.<col>` | A decimal slip or a unit change | Query the rows; check the rejected-values table |
| `relationship.*` | A dimension row deleted or arriving late | Restore the row or load the dimension first |
| `freshness` | The data stopped arriving (source, schedule, quarantine) | Orchestrator history, source status, the indicator's publication calendar. **A monthly series that is late can be normal: compare with its lag** |
| `volume` | Missing partitions (too few) or re-landing (too many) | Check failed or quarantined partitions; compare with holidays in the window |
| `distribution` (warn) | A real regime change or a broken transformation | Compare the window with the baseline; if the market really changed, re-baseline (a reviewed commit) |
| `volume.baseline`, `distribution.baseline` (warn) | A new group the baseline has never seen | Re-baseline (below) once it has enough history |
| `rule.*` | See the rule's description in the contract | Query the violating rows and follow them upstream |
| any `error` status | The check itself could not run (SQL, missing table) | Fix the contract or the table; a check that cannot run protects nothing |

## Closing

An incident closes by itself when the check runs and passes; if the check was removed from the contract, close it with `dq incidents --state FILE --resolve ID`. Write down: when it started, when it was detected, the cause, the fix and what would have detected it earlier. If it should have been caught and was not, add a fault to `dq/faults.py` so the evaluation keeps measuring it.

## Re-baselining

After a known regime change (or a deliberate change in volume), re-learn: `dq baseline --db ... --from ... --until ...`, review the diff of `baselines/baseline.json`, and commit it with the reason. Never re-baseline to silence an alert you do not understand.
