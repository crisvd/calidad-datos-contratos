# Risk matrix

Scale: L × S (1–5); scores are my judgement.

| # | Risk | L | S | Inherent | Control | Evidence | Residual |
|---|------|--:|--:|---------:|---------|----------|---------:|
| Q1 | A consumer relies on something nobody promised | 4 | 3 | 12 | A contract per dataset with an owner | `contracts/` | 4 |
| Q2 | A check silently stops protecting (typo, missing baseline, failing rule) | 3 | 4 | 12 | Contract validation; missing baseline fails; rules that cannot run are errors | `test_invalid_contracts...`, `TestFreshnessAndVolume` | 2 |
| Q3 | Data stops arriving unnoticed | 4 | 4 | 16 | Freshness per group; found the real stalled CPI series | `test_it_finds_a_real_problem...` | 4 |
| Q4 | A slow drift goes undetected | 3 | 4 | 12 | **Not covered**: measured as a blind spot; needs an independent reference | `test_slow_drift_is_a_documented_blind_spot` | **12** |
| Q5 | Statistical checks cry wolf and get ignored | 4 | 3 | 12 | Calibration on training, evaluation on a later period, warn severity for distribution; measured 7% of weeks | `test_volume_never_cried_wolf...` | 6 |
| Q6 | Thresholds tuned on the data they are judged on | 3 | 4 | 12 | Train/test split in time | `dq evaluate` | 3 |
| Q7 | Alerts leak data | 2 | 4 | 8 | Counts and key samples only | `test_not_null_allowed_range_unique...` | 2 |
| Q8 | An incident is lost or duplicated | 3 | 3 | 9 | One incident per signature, auto-resolve, history | `TestStateAndIncidents` | 2 |
| Q9 | Nobody is told | 3 | 4 | 12 | Routing records owner and response time; **no paging integration** | README limits | **8** |
| Q10 | Severity mismatch between systems hides a real problem | 3 | 3 | 9 | Documented; per-group severity as next step | DECISIONS finding 7 | **6** |
| Q11 | Baseline goes stale after a regime change | 3 | 3 | 9 | Re-baselining procedure; baseline is a committed file | RUNBOOK | 4 |
| Q12 | Evaluation results generalised beyond this data | 4 | 2 | 8 | Limits stated: one warehouse, faults I thought of | README | 4 |

**Launch conditions:** a reference-comparison check for drift (Q4); paging integration (Q9); per-group severity (Q10).
