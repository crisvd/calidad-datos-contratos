"""Measuring the contracts themselves: what do they catch, and how often do they cry wolf?

DETECTION. For each fault and intensity the clean warehouse is copied, broken, and the contracts run again at the same
`as_of`. A fault is DETECTED if it makes a (dataset, check, subject) fail that did not fail on the clean copy.
FALSE ALARMS. The baselines are learned on a TRAINING period; the contracts are then replayed week by week over a LATER test
period on clean data. Every failing signature there is a false alarm unless it is a real problem of the data (those are
listed separately, never hidden inside a good-looking rate).
"""
from __future__ import annotations

import shutil
import tempfile
from datetime import date
from pathlib import Path

import duckdb

from . import baseline as bl
from .contract import Contract
from .engine import Result, run
from .faults import FAULTS


def signature(results: list[Result]) -> set[tuple]:
    sig = set()
    for r in results:
        if r.status == "pass":
            continue
        subjects = list(r.observed) if isinstance(r.observed, dict) and r.check in ("freshness", "volume", "distribution") else [None]
        for s in subjects:
            sig.add((r.dataset, r.check, s, r.severity))
    return sig


def detection_matrix(source_db: Path, contracts: list[Contract], base: dict, as_of: date) -> dict:
    """{fault: {intensity: {"detected": bool, "by": [checks...]}}}"""
    con = duckdb.connect(str(source_db), read_only=True)
    clean = signature(run(con, contracts, as_of, base))
    con.close()
    out: dict = {"as_of": str(as_of), "clean_failures": sorted(map(str, clean)), "faults": {}}
    for name, (fn, levels, unit) in FAULTS.items():
        out["faults"][name] = {"unit": unit, "levels": {}}
        for level in levels:
            with tempfile.TemporaryDirectory() as d:
                copy = Path(d) / "w.duckdb"
                shutil.copy(source_db, copy)
                con = duckdb.connect(str(copy))
                try:
                    fn(con, level, as_of)
                    new = signature(run(con, contracts, as_of, base)) - clean
                finally:
                    con.close()
            out["faults"][name]["levels"][str(level)] = {"detected": bool(new), "by": sorted({f"{c}" if s is None else f"{c}[{s}]" for (_, c, s, _) in new})}
    return out


def false_alarm_replay(source_db: Path, contracts: list[Contract], base: dict, start: date, end: date, step_days: int = 7) -> dict:
    con = duckdb.connect(str(source_db), read_only=True)
    dates = bl.as_of_dates(start, end, step_days)
    by_check: dict[str, int] = {}
    days_with_alarm = 0
    detail: dict[str, list[str]] = {}
    for d in dates:
        sig = {s for s in signature(run(con, contracts, d, base)) if s[3] == "error" or s[1] in ("volume", "distribution")}
        if sig:
            days_with_alarm += 1
        for (ds, check, subject, sev) in sig:
            key = f"{ds}.{check}" + (f"[{subject}]" if subject else "")
            by_check[key] = by_check.get(key, 0) + 1
            detail.setdefault(key, []).append(str(d))
    con.close()
    return {"as_of_dates": len(dates), "days_with_any_alarm": days_with_alarm, "by_check": dict(sorted(by_check.items(), key=lambda kv: -kv[1])),
            "first_dates": {k: v[:3] for k, v in detail.items()}}


def min_detected(matrix: dict) -> dict:
    """The smallest intensity detected for each fault (None if none was)."""
    out = {}
    for name, f in matrix["faults"].items():
        hit = [lvl for lvl, v in f["levels"].items() if v["detected"]]
        out[name] = hit[0] if hit else None
    return out


def render(matrix: dict, replay: dict, train: tuple[date, date], test: tuple[date, date]) -> str:
    L = ["# Contract evaluation", "",
         f"Baselines learned on **{train[0]} to {train[1]}**; false alarms replayed weekly on **{test[0]} to {test[1]}** (clean data, later period); "
         f"fault detection measured as of **{matrix['as_of']}**.", "",
         "## What the contracts catch", "", "| Fault | Unit | Level | Detected | By |", "|---|---|---:|:--:|---|"]
    for name, f in matrix["faults"].items():
        for lvl, v in f["levels"].items():
            L.append(f"| {name} | {f['unit']} | {lvl} | {'**yes**' if v['detected'] else 'no'} | {', '.join(v['by']) or '-'} |")
    L += ["", "Smallest level detected per fault: " + "; ".join(f"{k}: {v if v is not None else 'never'}" for k, v in min_detected(matrix).items()) + ".", "",
          "## False alarms on clean data (test period)", "",
          f"{replay['days_with_any_alarm']} of {replay['as_of_dates']} weekly as-of dates raised at least one error-level or volume/distribution alarm.", "",
          "| Check | Alarms | First dates |", "|---|---:|---|"]
    for k, n in replay["by_check"].items():
        L.append(f"| {k} | {n} | {', '.join(replay['first_dates'][k])} |")
    if not replay["by_check"]:
        L.append("| (none) | 0 | |")
    return "\n".join(L) + "\n"
