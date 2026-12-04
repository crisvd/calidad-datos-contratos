"""Baselines learned from a TRAINING period, so "normal" is measured, not guessed.

  volume        the range of the rows-in-window counts seen on the training as-of dates, widened by a slack
  distribution  bin edges (quantiles of the pooled training values) and a PSI threshold calibrated to the largest PSI the
                training period itself produced (so the training period raises no alarm by construction; what happens
                AFTER it is what dq evaluate measures)

A baseline is a committed JSON file: a change in what counts as normal shows up in a pull request.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from .contract import Contract
from .engine import proportions, psi, window_counts, window_values

SLACK_REL = 0.10          # widen the training range by 10% ...
SLACK_ABS = 1             # ... and by at least one row
PSI_MARGIN = 1.25         # threshold = 1.25 x the worst PSI of the training period
PSI_FLOOR = 0.10


def as_of_dates(start: date, end: date, step_days: int = 7) -> list[date]:
    out, d = [], start
    while d <= end:
        out.append(d)
        d += timedelta(days=step_days)
    return out


def learn(con, contracts: list[Contract], dates: list[date]) -> dict:
    base: dict = {"trained_from": str(dates[0]), "trained_until": str(dates[-1]), "as_of_samples": len(dates), "volume": {}, "distribution": {}}
    for c in contracts:
        if c.get("volume"):
            series: dict[str, list[int]] = {}
            for d in dates:
                for g, n in window_counts(con, c, d).items():
                    series.setdefault(g, []).append(n)
            base["volume"][c.dataset] = {}
            for g, counts in series.items():
                lo, hi = min(counts), max(counts)
                slack = max(SLACK_ABS, SLACK_REL * (hi - lo), SLACK_REL * hi)
                base["volume"][c.dataset][g] = {"min": lo, "max": hi, "lo": max(0, lo - slack), "hi": hi + slack, "samples": len(counts)}
        if c.get("distribution"):
            spec = c.raw["distribution"]
            pooled: dict[str, list[float]] = {}
            # pool the values of every training window (windows overlap; that is fine for estimating the bin edges)
            for d in dates:
                for g, vals in window_values(con, c, d, None).items():
                    pooled.setdefault(g, []).extend(vals)
            groups = spec.get("groups")
            base["distribution"][c.dataset] = {}
            nb = spec.get("bins", 5)
            for g, vals in pooled.items():
                if groups and g not in groups:
                    continue
                vs = sorted(set(vals)) if len(set(vals)) < 50 else sorted(vals)
                edges = [vs[min(len(vs) - 1, int(len(vs) * i / nb))] for i in range(1, nb)]
                edges = sorted(set(edges))
                expected = proportions(vals, edges)
                scores = []
                for d in dates:
                    cur = window_values(con, c, d, None).get(g, [])
                    if len(cur) >= 5:
                        scores.append(psi(expected, proportions(cur, edges)))
                worst = max(scores) if scores else 0.0
                base["distribution"][c.dataset][g] = {"edges": edges, "proportions": expected, "train_max_psi": round(worst, 4),
                                                      "threshold": round(max(PSI_FLOOR, worst * PSI_MARGIN), 4), "samples": len(scores)}
    return base


def save(base: dict, path: Path | str) -> None:
    Path(path).write_text(json.dumps(base, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


def load(path: Path | str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))
