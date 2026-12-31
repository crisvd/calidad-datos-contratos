"""The checks. Each takes a contract and a DuckDB connection and returns Results; nothing here modifies data.

Principles:
  * A check that cannot run says so (status `error`, or a failing `no baseline` result): it never silently passes.
  * Time is an INPUT (`as_of`), so history can be replayed and tests do not depend on today's date.
  * Failures carry counts and a few KEYS, never whole rows of data.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta

from .contract import Contract

SAMPLE = 5


@dataclass
class Result:
    dataset: str
    check: str
    status: str                  # pass | fail | error
    severity: str                # error | warn
    observed: object = None
    expected: object = None
    detail: str = ""

    def to_dict(self) -> dict:
        return {"dataset": self.dataset, "check": self.check, "status": self.status, "severity": self.severity,
                "observed": self.observed, "expected": self.expected, "detail": self.detail}


def q(name: str) -> str:
    if not name.replace("_", "").isalnum():
        raise ValueError(f"unsafe identifier {name!r}")
    return f'"{name}"'


def psi(expected: list[float], actual: list[float], eps: float = 1e-4) -> float:
    """Population stability index between two distributions over the same bins (0 = identical; > 0.25 is a large shift)."""
    total = 0.0
    for e, a in zip(expected, actual):
        e, a = max(e, eps), max(a, eps)
        total += (a - e) * math.log(a / e)
    return total


def proportions(values: list[float], edges: list[float]) -> list[float]:
    """Share of values per bin; the outer bins are open-ended so nothing falls outside."""
    counts = [0] * (len(edges) + 1)
    for v in values:
        i = 0
        while i < len(edges) and v > edges[i]:
            i += 1
        counts[i] += 1
    n = len(values) or 1
    return [c / n for c in counts]


def could_not_run(ds: str, check: str, severity: str, e: Exception) -> Result:
    return Result(ds, check, "error", severity, detail=f"the check could not run: {type(e).__name__}")


def count_check(con, ds: str, check: str, sql: str, params: list | None = None, severity: str = "error", detail: str = "") -> Result:
    """A check whose SQL counts violations: zero passes, more fails, and SQL that cannot run is an `error`."""
    try:
        n = con.sql(sql, params=params).fetchall()[0][0]
    except Exception as e:
        return could_not_run(ds, check, severity, e)
    return Result(ds, check, "fail" if n else "pass", severity, observed=n, expected=0, detail=detail)


# -- individual checks ---------------------------------------------------------------------------------------------
def check_schema(con, c: Contract) -> list[Result]:
    ds = c.dataset
    try:
        actual = {r[0]: r[1].upper() for r in con.sql(f"describe {q(ds)}").fetchall()}
    except Exception as e:
        return [Result(ds, "schema", "error", "error", detail=f"cannot read the dataset: {type(e).__name__}")]
    out, declared = [], c.raw["columns"]
    missing = [col for col in declared if col not in actual]
    wrong = {col: (declared[col]["type"], actual[col]) for col in declared if col in actual and actual[col] != declared[col]["type"]}
    extra = [col for col in actual if col not in declared]
    out.append(Result(ds, "schema.columns_present", "fail" if missing else "pass", "error", observed=missing or None, expected="all declared columns",
                      detail=f"missing: {missing}" if missing else ""))
    out.append(Result(ds, "schema.types", "fail" if wrong else "pass", "error", observed=wrong or None, expected="declared types",
                      detail="; ".join(f"{k}: declared {a}, found {b}" for k, (a, b) in wrong.items())))
    if not c.get("allow_extra_columns", False):
        out.append(Result(ds, "schema.no_unexpected_columns", "fail" if extra else "pass", "warn", observed=extra or None,
                          detail=f"undeclared columns: {extra}" if extra else ""))
    return out


def check_columns(con, c: Contract) -> list[Result]:
    ds, out = c.dataset, []
    present = {r[0] for r in con.sql(f"describe {q(ds)}").fetchall()}
    for col, spec in c.raw["columns"].items():
        if col not in present:
            continue                       # the schema check already reported it
        if not spec.get("nullable", True):
            out.append(count_check(con, ds, f"not_null.{col}", f"select count(*) from {q(ds)} where {q(col)} is null"))
        if "allowed" in spec:
            vals = ", ".join("'" + str(v).replace("'", "''") + "'" for v in spec["allowed"])
            out.append(count_check(con, ds, f"allowed_values.{col}", f"select count(*) from {q(ds)} where {q(col)} is not null and cast({q(col)} as varchar) not in ({vals})",
                                   detail=f"allowed: {spec['allowed']}"))
        if "min" in spec or "max" in spec:
            lo, hi = spec.get("min", -math.inf), spec.get("max", math.inf)
            out.append(count_check(con, ds, f"range.{col}", f"select count(*) from {q(ds)} where {q(col)} is not null and ({q(col)} < ? or {q(col)} > ?)", [lo, hi],
                                   detail=f"allowed range [{lo}, {hi}]"))
    keys = c.get("keys")
    if keys and all(k in present for k in keys):
        cols = ", ".join(q(k) for k in keys)
        n = con.sql(f"select count(*) from (select {cols} from {q(ds)} group by {cols} having count(*) > 1)").fetchall()[0][0]
        sample = con.sql(f"select {cols} from {q(ds)} group by {cols} having count(*) > 1 limit {SAMPLE}").fetchall() if n else []
        out.append(Result(ds, "unique_key", "fail" if n else "pass", "error", observed=n, expected=0, detail=f"key {keys}; sample {sample}" if n else ""))
    for rel in c.get("relationships", []):
        t, tc = rel["to"].split(".")
        out.append(count_check(con, ds, f"relationship.{rel['column']}->{rel['to']}",
                               f"select count(*) from {q(ds)} a left join {q(t)} b on a.{q(rel['column'])} = b.{q(tc)} where a.{q(rel['column'])} is not null and b.{q(tc)} is null"))
    for rule in c.get("rules", []):
        out.append(count_check(con, ds, f"rule.{rule['name']}", f"select count(*) from ({rule['sql']})", severity=rule.get("severity", "error"), detail=rule.get("description", "")))
    return out


def check_freshness(con, c: Contract, as_of: date) -> list[Result]:
    spec = c.get("freshness")
    if not spec:
        return []
    ds, dc, gb = c.dataset, q(spec["date_column"]), spec.get("group_by")
    allow = spec["allowance_days"]
    sev = spec.get("severity", "error")
    if gb:
        rows = dict(con.sql(f"select {q(gb)}, max({dc}) from {q(ds)} where {dc} <= ? group by 1", params=[as_of]).fetchall())
        groups = sorted(set(rows) | {g for g in allow if g != "default"})
    else:
        rows = {"": con.sql(f"select max({dc}) from {q(ds)} where {dc} <= ?", params=[as_of]).fetchall()[0][0]}
        groups = [""]
    stale = {}
    for g in groups:
        last = rows.get(g)
        limit = allow.get(g, allow["default"])
        age = None if last is None else (as_of - (last.date() if hasattr(last, "date") else last)).days
        if last is None or age > limit:
            stale[g or ds] = {"last": None if last is None else str(last), "age_days": age, "allowed_days": limit}
    return [Result(ds, "freshness", "fail" if stale else "pass", sev, observed=stale or None, expected="every group within its allowance",
                   detail=", ".join(f"{k}: {v['age_days']} d old (allowed {v['allowed_days']})" for k, v in stale.items()))]


def window_counts(con, c: Contract, as_of: date) -> dict[str, int]:
    spec = c["volume"] if isinstance(c, dict) else c.raw["volume"]
    dc, gb = q(spec["date_column"]), spec.get("group_by")
    start = as_of - timedelta(days=spec["window_days"])
    ds = c["dataset"] if isinstance(c, dict) else c.dataset
    if gb:
        rows = con.sql(f"select {q(gb)}, count(*) from {q(ds)} where {dc} > ? and {dc} <= ? group by 1", params=[start, as_of]).fetchall()
        got = dict(rows)
        return {g: got.get(g, 0) for g in (spec.get("groups") or sorted(got))}
    return {"": con.sql(f"select count(*) from {q(ds)} where {dc} > ? and {dc} <= ?", params=[start, as_of]).fetchall()[0][0]}


def no_baseline(ds: str, check: str, groups) -> list[Result]:
    """Groups the contract covers and the baseline does not know: visible, and separate from the groups that can be judged."""
    new = sorted(groups)
    return [Result(ds, f"{check}.baseline", "fail", "warn", observed=new, detail=f"no baseline for {', '.join(new)}: run `dq baseline`")] if new else []


def check_volume(con, c: Contract, as_of: date, baseline: dict | None) -> list[Result]:
    spec = c.get("volume")
    if not spec:
        return []
    ds, sev = c.dataset, spec.get("severity", "error")
    base = ((baseline or {}).get("volume") or {}).get(ds)
    if not base:
        return [Result(ds, "volume", "fail", "warn", detail="no baseline for this dataset: run `dq baseline` (a check without a baseline is not silently skipped)")]
    counts = window_counts(con, c, as_of)
    bad = {g: {"count": n, "expected_range": [base[g]["lo"], base[g]["hi"]]} for g, n in counts.items() if g in base and not (base[g]["lo"] <= n <= base[g]["hi"])}
    return [Result(ds, "volume", "fail" if bad else "pass", sev, observed=bad or None, expected="inside the range seen in training, with slack",
                   detail=", ".join(f"{g}: {v['count']} rows in {spec['window_days']} d (expected {v['expected_range'][0]:.0f} to {v['expected_range'][1]:.0f})" for g, v in bad.items()))] + no_baseline(ds, "volume", set(counts) - set(base))


def window_values(con, c: Contract | dict, as_of: date, group: str | None, until_only: bool = True) -> dict[str, list[float]]:
    spec = c["distribution"] if isinstance(c, dict) else c.raw["distribution"]
    ds = c["dataset"] if isinstance(c, dict) else c.dataset
    dc, col, gb = q(spec["date_column"]), q(spec["column"]), spec.get("group_by")
    start = as_of - timedelta(days=spec["window_days"])
    sql = f"select {q(gb) if gb else chr(39) + chr(39)}, {col} from {q(ds)} where {dc} > ? and {dc} <= ? and {col} is not null"
    out: dict[str, list[float]] = {}
    for g, v in con.sql(sql, params=[start, as_of]).fetchall():
        out.setdefault(g, []).append(v)
    return out


def check_distribution(con, c: Contract, as_of: date, baseline: dict | None) -> list[Result]:
    spec = c.get("distribution")
    if not spec:
        return []
    ds, sev = c.dataset, spec.get("severity", "warn")
    base = ((baseline or {}).get("distribution") or {}).get(ds)
    if not base:
        return [Result(ds, "distribution", "fail", "warn", detail="no baseline for this dataset: run `dq baseline`")]
    vals = window_values(con, c, as_of, None)
    bad, scores = {}, {}
    for g, b in base.items():
        cur = vals.get(g, [])
        if len(cur) < 5:
            continue                      # too few points to say anything: that is the volume check's job
        score = psi(b["proportions"], proportions(cur, b["edges"]))
        scores[g] = round(score, 4)
        if score > b["threshold"]:
            bad[g] = {"psi": round(score, 4), "threshold": round(b["threshold"], 4)}
    return [Result(ds, "distribution", "fail" if bad else "pass", sev, observed=bad or scores, expected="PSI under the calibrated threshold",
                   detail=", ".join(f"{g}: PSI {v['psi']} > {v['threshold']}" for g, v in bad.items()))] + no_baseline(ds, "distribution", set(spec.get("groups") or vals) - set(base))


def run(con, contracts: list[Contract], as_of: date, baseline: dict | None = None) -> list[Result]:
    out: list[Result] = []
    for c in contracts:
        schema = check_schema(con, c)
        out += schema
        if any(r.status == "error" for r in schema):
            continue                     # nothing else can run on a dataset we cannot read
        out += check_columns(con, c)
        for name, check, args, sev in (("freshness", check_freshness, (), "error"), ("volume", check_volume, (baseline,), "error"),
                                       ("distribution", check_distribution, (baseline,), "warn")):
            try:
                out += check(con, c, as_of, *args)
            except Exception as e:           # a missing or retyped column: say so, and let the other checks run
                out.append(could_not_run(c.dataset, name, c.raw[name].get("severity", sev), e))
    return out


def failing(results: list[Result], severity: str | None = None) -> list[Result]:
    return [r for r in results if r.status != "pass" and (severity is None or r.severity == severity)]
