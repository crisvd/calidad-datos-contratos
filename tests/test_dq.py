import io
import json
import contextlib
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import warehouse  # noqa: E402
from dq import baseline as bl  # noqa: E402
from dq import engine, evaluate as ev, lineage  # noqa: E402
from dq.cli import main as cli  # noqa: E402
from dq.contract import Contract, ContractError, load_dir, validate  # noqa: E402
from dq.state import State  # noqa: E402

AS_OF = date(2026, 6, 30)


def contract(**over) -> Contract:
    raw = {"dataset": "t", "owner": "team@x.example", "columns": {"k": {"type": "VARCHAR", "nullable": False}, "d": {"type": "DATE"}, "v": {"type": "DOUBLE"}}, "keys": ["k", "d"]}
    raw.update(over)
    validate(raw)
    return Contract(raw)


def mem(rows):
    con = duckdb.connect()
    con.sql("create table t (k varchar, d date, v double)")
    for r in rows:
        con.execute("insert into t values (?,?,?)", list(r))
    return con


def status(results, check):
    return [r.status for r in results if r.check == check]


class TestContracts(unittest.TestCase):
    def test_the_shipped_contracts_are_valid(self):
        self.assertEqual(len(load_dir(ROOT / "contracts")), 5)

    def test_invalid_contracts_are_refused_with_a_reason(self):
        bad = [
            {"dataset": "T-1", "owner": "a@x.y", "columns": {"a": {"type": "VARCHAR"}}},
            {"dataset": "t", "owner": "a@x.y", "columns": {"a": {"type": "TEXT"}}},
            {"dataset": "t", "owner": "a@x.y", "columns": {"a b": {"type": "VARCHAR"}}},
            {"dataset": "t", "owner": "a@x.y", "columns": {"a": {"type": "VARCHAR"}}, "keys": ["zzz"]},
            {"dataset": "t", "owner": "a@x.y", "columns": {"a": {"type": "VARCHAR"}}, "freshness": {"date_column": "nope", "allowance_days": {"default": 1}}},
            {"dataset": "t", "owner": "a@x.y", "columns": {"a": {"type": "VARCHAR"}}, "relationships": [{"column": "a", "to": "no_dot"}]},
            {"dataset": "t", "owner": "a@x.y", "columns": {"a": {"type": "VARCHAR"}}, "rules": [{"name": "r", "sql": "select 1 as one from x"}, {"name": "r", "sql": "select 2 as two from y"}]},
            {"dataset": "t", "owner": "a@x.y", "columns": {"a": {"type": "VARCHAR"}}, "surprise": 1},
        ]
        for raw in bad:
            with self.assertRaises(ContractError, msg=str(raw)[:60]):
                validate(raw, "x")

    def test_duplicate_datasets_and_empty_folders(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ContractError):
                load_dir(d)
            raw = {"dataset": "t", "owner": "a@x.y", "columns": {"a": {"type": "VARCHAR"}}}
            for n in ("a", "b"):
                (Path(d) / f"{n}.yaml").write_text(yaml.dump(raw))
            with self.assertRaises(ContractError):
                load_dir(d)


class TestSchemaAndColumns(unittest.TestCase):
    def test_schema_drift_is_reported_per_kind(self):
        con = mem([("a", date(2026, 1, 1), 1.0)])
        c = contract()
        self.assertEqual(set(status(engine.check_schema(con, c), "schema.columns_present") + status(engine.check_schema(con, c), "schema.types")), {"pass"})
        con.sql("alter table t rename column v to val")
        self.assertEqual(status(engine.check_schema(con, c), "schema.columns_present"), ["fail"])
        con2 = mem([("a", date(2026, 1, 1), 1.0)])
        con2.sql("alter table t alter column v type varchar")
        r = engine.check_schema(con2, c)
        self.assertEqual(status(r, "schema.types"), ["fail"])
        self.assertIn("declared DOUBLE, found VARCHAR", [x.detail for x in r if x.check == "schema.types"][0])
        con3 = mem([])
        con3.sql("alter table t add column extra int")
        extra = [x for x in engine.check_schema(con3, c) if x.check == "schema.no_unexpected_columns"][0]
        self.assertEqual((extra.status, extra.severity), ("fail", "warn"))             # additive change: warn, not error
        self.assertEqual(engine.check_schema(con3, contract(allow_extra_columns=True)).__len__(), 2)

    def test_an_unreadable_dataset_is_an_error_and_stops_the_other_checks(self):
        con = duckdb.connect()
        res = engine.run(con, [contract()], AS_OF, None)
        self.assertEqual([(r.check, r.status) for r in res], [("schema", "error")])

    def test_not_null_allowed_range_unique_and_the_sample_shows_keys_not_rows(self):
        con = mem([("a", date(2026, 1, 1), 1.0), ("a", date(2026, 1, 1), 2.0), (None, date(2026, 1, 2), 500.0), ("b", date(2026, 1, 3), None)])
        c = contract(columns={"k": {"type": "VARCHAR", "nullable": False, "allowed": ["a", "b"]}, "d": {"type": "DATE"}, "v": {"type": "DOUBLE", "min": 0, "max": 100}})
        res = {r.check: r for r in engine.check_columns(con, c)}
        self.assertEqual(res["not_null.k"].observed, 1)
        self.assertEqual(res["range.v"].observed, 1)
        self.assertEqual(res["unique_key"].observed, 1)
        self.assertIn("('a'", res["unique_key"].detail)
        self.assertNotIn("1.0", res["unique_key"].detail)                            # no values leak into the message
        self.assertEqual(res["allowed_values.k"].status, "pass")                      # nulls are the not-null check's business

    def test_relationships_and_rules(self):
        con = mem([("a", date(2026, 1, 1), 1.0), ("zzz", date(2026, 1, 2), 2.0)])
        con.sql("create table dim (code varchar)")
        con.sql("insert into dim values ('a')")
        c = contract(relationships=[{"column": "k", "to": "dim.code"}],
                     rules=[{"name": "positive", "sql": "select * from t where v < 0"}, {"name": "broken", "sql": "select * from missing_table"},
                            {"name": "soft", "severity": "warn", "sql": "select * from t where v > 1"}])
        res = {r.check: r for r in engine.check_columns(con, c)}
        self.assertEqual(res["relationship.k->dim.code"].observed, 1)
        self.assertEqual(res["rule.positive"].status, "pass")
        self.assertEqual(res["rule.broken"].status, "error")                           # a rule that cannot run never passes silently
        self.assertEqual((res["rule.soft"].status, res["rule.soft"].severity), ("fail", "warn"))

    def test_a_check_that_cannot_run_is_an_error_and_the_others_still_run(self):
        c = contract(columns={"k": {"type": "VARCHAR", "nullable": False}, "d": {"type": "DATE"}, "v": {"type": "DOUBLE", "min": 0, "max": 9}},
                     relationships=[{"column": "k", "to": "gone.code"}], freshness={"date_column": "d", "allowance_days": {"default": 2}},
                     volume={"date_column": "d", "window_days": 10},
                     distribution={"column": "v", "date_column": "d", "window_days": 10})
        base = {"volume": {"t": {"": {"lo": 0, "hi": 9}}}, "distribution": {"t": {"": {"edges": [1.0], "proportions": [0.5, 0.5], "threshold": 1}}}}
        con = mem([("a", AS_OF - timedelta(days=i), 1.0) for i in range(6)])
        con.sql("alter table t alter column v type varchar using 'n/a'")
        con.sql("alter table t rename column d to day")
        res = {r.check: r.status for r in engine.run(con, [c], AS_OF, base)}
        self.assertEqual({k for k, v in res.items() if v == "error"}, {"range.v", "relationship.k->gone.code", "freshness", "volume", "distribution"})
        self.assertEqual(res["not_null.k"], "pass")


class TestFreshnessAndVolume(unittest.TestCase):
    def contract(self):
        return contract(columns={"k": {"type": "VARCHAR"}, "d": {"type": "DATE"}, "v": {"type": "DOUBLE"}},
                        freshness={"date_column": "d", "group_by": "k", "allowance_days": {"default": 2, "slow": 30, "ghost": 5}},
                        volume={"date_column": "d", "group_by": "k", "window_days": 10, "groups": ["a"]})

    def test_freshness_per_group_with_allowances_and_a_group_that_vanished(self):
        con = mem([("a", AS_OF - timedelta(days=3), 1), ("b", AS_OF, 1), ("slow", AS_OF - timedelta(days=20), 1)])
        r = engine.check_freshness(con, self.contract(), AS_OF)[0]
        self.assertEqual(r.status, "fail")
        self.assertEqual(set(r.observed), {"a", "ghost"})                              # 'ghost' has an allowance but no rows at all
        self.assertIsNone(r.observed["ghost"]["last"])

    def test_data_after_as_of_is_ignored(self):
        con = mem([("a", AS_OF + timedelta(days=5), 1)])
        self.assertEqual(engine.check_freshness(con, self.contract(), AS_OF)[0].status, "fail")

    def test_volume_without_a_baseline_is_a_visible_failure_not_a_silent_skip(self):
        r = engine.check_volume(mem([]), self.contract(), AS_OF, None)[0]
        self.assertEqual((r.status, r.severity), ("fail", "warn"))
        self.assertIn("no baseline", r.detail)

    def test_a_group_without_a_baseline_is_reported_and_does_not_hide_the_others(self):
        c = contract(volume={"date_column": "d", "group_by": "k", "window_days": 10},
                     distribution={"column": "v", "date_column": "d", "group_by": "k", "window_days": 10, "groups": ["a", "new"]})
        con = mem([(k, AS_OF - timedelta(days=i), 1.0) for k in ("a", "new", "other") for i in range(10)])
        base = {"volume": {"t": {"a": {"lo": 8, "hi": 12}}}, "distribution": {"t": {"a": {"edges": [1.0], "proportions": [1.0, 0.0], "threshold": 1}}}}
        res = {r.check: r for r in engine.check_volume(con, c, AS_OF, base) + engine.check_distribution(con, c, AS_OF, base)}
        self.assertEqual((res["volume"].status, res["distribution"].status), ("pass", "pass"))
        self.assertEqual([(res[k].status, res[k].severity, res[k].observed) for k in ("volume.baseline", "distribution.baseline")],
                         [("fail", "warn", ["new", "other"]), ("fail", "warn", ["new"])])

    def test_volume_bounds_and_window_edges(self):
        rows = [("a", AS_OF - timedelta(days=i), 1) for i in range(0, 10)]            # 10 days ending AS_OF: (AS_OF-10, AS_OF]
        rows.append(("a", AS_OF - timedelta(days=10), 1))                              # exactly 10 days back: outside the window
        con = mem(rows)
        counts = engine.window_counts(con, self.contract(), AS_OF)
        self.assertEqual(counts, {"a": 10})
        base = {"volume": {"t": {"a": {"lo": 8, "hi": 12}}}}
        self.assertEqual(engine.check_volume(con, self.contract(), AS_OF, base)[0].status, "pass")
        base["volume"]["t"]["a"] = {"lo": 11, "hi": 14}
        self.assertEqual(engine.check_volume(con, self.contract(), AS_OF, base)[0].status, "fail")


class TestDistribution(unittest.TestCase):
    def test_psi_known_values(self):
        self.assertAlmostEqual(engine.psi([0.5, 0.5], [0.5, 0.5]), 0.0)
        self.assertAlmostEqual(engine.psi([0.5, 0.5], [0.9, 0.1]), (0.9 - 0.5) * 0.5878 + (0.1 - 0.5) * (-1.6094), places=3)
        self.assertGreater(engine.psi([0.2] * 5, [0.7, 0.1, 0.1, 0.05, 0.05]), 0.25)    # the usual "large shift" line

    def test_proportions_have_open_outer_bins(self):
        self.assertEqual(engine.proportions([-100, 0, 1, 2, 100], [0, 1]), [0.4, 0.2, 0.4])
        self.assertEqual(engine.proportions([], [0, 1]), [0, 0, 0])

    def test_a_shift_is_detected_and_a_stable_window_is_not(self):
        rows = [("a", AS_OF - timedelta(days=i), float((i * 7) % 10)) for i in range(0, 60)]
        con = mem(rows)
        c = contract(distribution={"column": "v", "date_column": "d", "group_by": "k", "window_days": 60, "bins": 5})
        base = bl.learn(con, [c], [AS_OF])
        self.assertEqual(engine.check_distribution(con, c, AS_OF, base)[0].status, "pass")
        shifted = mem([("a", AS_OF - timedelta(days=i), 9.0) for i in range(0, 60)])
        self.assertEqual(engine.check_distribution(shifted, c, AS_OF, base)[0].status, "fail")

    def test_too_few_points_say_nothing_and_a_missing_baseline_is_visible(self):
        c = contract(distribution={"column": "v", "date_column": "d", "group_by": "k", "window_days": 60})
        r = engine.check_distribution(mem([]), c, AS_OF, None)[0]
        self.assertEqual((r.status, r.severity), ("fail", "warn"))


class TestBaseline(unittest.TestCase):
    def test_volume_bounds_contain_every_training_count_with_slack(self):
        rows = [("a", date(2024, 1, 1) + timedelta(days=i), 1.0) for i in range(0, 400) if i % 7 != 0]
        con = mem(rows)
        c = contract(volume={"date_column": "d", "group_by": "k", "window_days": 30})
        dates = bl.as_of_dates(date(2024, 3, 1), date(2024, 12, 1))
        base = bl.learn(con, [c], dates)
        counts = [engine.window_counts(con, c, d)["a"] for d in dates]
        b = base["volume"]["t"]["a"]
        self.assertEqual((b["min"], b["max"]), (min(counts), max(counts)))
        self.assertLess(b["lo"], min(counts))
        self.assertGreater(b["hi"], max(counts))
        self.assertGreaterEqual(b["lo"], 0)

    def test_distribution_threshold_is_at_least_the_worst_training_psi_and_never_below_the_floor(self):
        rows = [("a", date(2024, 1, 1) + timedelta(days=i), float((i * 13) % 17)) for i in range(0, 400)]
        con = mem(rows)
        c = contract(distribution={"column": "v", "date_column": "d", "group_by": "k", "window_days": 30, "bins": 5})
        base = bl.learn(con, [c], bl.as_of_dates(date(2024, 3, 1), date(2024, 12, 1)))
        d = base["distribution"]["t"]["a"]
        self.assertGreaterEqual(d["threshold"], d["train_max_psi"])
        self.assertGreaterEqual(d["threshold"], bl.PSI_FLOOR)
        self.assertEqual(len(d["proportions"]), len(d["edges"]) + 1)

    def test_save_load_roundtrip_and_determinism(self):
        con = mem([("a", date(2024, 1, 1) + timedelta(days=i), 1.0) for i in range(100)])
        c = contract(volume={"date_column": "d", "group_by": "k", "window_days": 10})
        dates = bl.as_of_dates(date(2024, 2, 1), date(2024, 4, 1))
        with tempfile.TemporaryDirectory() as t:
            bl.save(bl.learn(con, [c], dates), Path(t) / "b.json")
            self.assertEqual(bl.load(Path(t) / "b.json"), bl.learn(con, [c], dates))


class TestStateAndIncidents(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.st = State(Path(self._t.name) / "s.duckdb")

    def tearDown(self):
        self.st.close()
        self._t.cleanup()

    def R(self, status="fail", sev="error", check="unique_key", observed=None):
        return engine.Result("silver", check, status, sev, observed=observed, detail="d")

    def test_an_error_opens_one_incident_with_owner_channel_and_what_to_do(self):
        s = self.st.record([self.R()], {"silver": "ana@x.example"}, AS_OF, datetime(2026, 6, 30, 8))
        self.assertEqual((s["incidents_opened"], s["failing"]), (1, 1))
        inc = self.st.open_incidents()[0]
        self.assertEqual((inc["owner"], inc["response_minutes"]), ("ana@x.example", 60))
        self.assertIn("duplicated keys", inc["action"])
        self.assertIn("page", inc["channel"])

    def test_the_same_failure_is_one_incident_seen_again_and_closes_when_it_passes(self):
        t0 = datetime(2026, 6, 30, 8)
        self.st.record([self.R()], {}, AS_OF, t0)
        s2 = self.st.record([self.R()], {}, AS_OF, t0 + timedelta(hours=1))
        self.assertEqual(s2["incidents_opened"], 0)
        self.assertEqual(self.st.open_incidents()[0]["runs_failing"], 2)
        s3 = self.st.record([self.R(status="pass")], {}, AS_OF, t0 + timedelta(hours=2))
        self.assertEqual(s3["incidents_resolved"], 1)
        self.assertEqual(self.st.open_incidents(), [])
        s4 = self.st.record([self.R()], {}, AS_OF, t0 + timedelta(hours=3))        # it breaks again: a new incident
        self.assertEqual(s4["incidents_opened"], 1)

    def test_an_incident_stays_open_when_its_check_did_not_run_or_could_not(self):
        t0 = datetime(2026, 6, 30, 8)
        stale = self.R(check="freshness", observed={"ipc": {"age_days": 400}, "dolar": {"age_days": 9}})
        self.st.record([stale], {}, AS_OF, t0)
        lost = self.st.record([self.R(status="error", check="schema")], {}, AS_OF, t0 + timedelta(hours=1))          # the table is missing: nothing else ran
        self.assertEqual((lost["incidents_opened"], lost["incidents_resolved"]), (1, 0))
        broken = self.st.record([self.R(status="error", check="freshness")], {}, AS_OF, t0 + timedelta(hours=2))
        self.assertEqual(broken["incidents_resolved"], 0)
        back = self.st.record([self.R(status="pass", check="schema.types"), self.R(check="freshness", observed={"ipc": {"age_days": 400}})], {}, AS_OF, t0 + timedelta(hours=3))
        self.assertEqual(back["incidents_resolved"], 3)                                       # schema, the freshness error and dolar
        self.assertEqual([i["subject"] for i in self.st.open_incidents()], ["ipc"])
        self.assertTrue(self.st.resolve(self.st.open_incidents()[0]["incident_id"]))         # by hand: the check was removed from the contract
        self.assertEqual(self.st.open_incidents(), [])
        self.assertFalse(self.st.resolve("nope"))

    def test_warnings_do_not_page_but_a_check_that_could_not_run_does(self):
        self.st.record([self.R(sev="warn")], {}, AS_OF, datetime(2026, 6, 30))
        self.assertEqual(self.st.open_incidents(), [])
        self.st.record([self.R(status="error", sev="warn", check="rule.x")], {}, AS_OF, datetime(2026, 6, 30, 1))
        self.assertEqual(len(self.st.open_incidents()), 1)

    def test_group_level_incidents_are_separate_per_group(self):
        r = self.R(check="freshness", observed={"ipc": {"age_days": 400}, "dolar": {"age_days": 9}})
        self.st.record([r], {}, AS_OF, datetime(2026, 6, 30))
        self.assertEqual(sorted(i["subject"] for i in self.st.open_incidents()), ["dolar", "ipc"])

    def test_history_shows_the_flip(self):
        self.st.record([self.R(status="pass")], {}, AS_OF, datetime(2026, 6, 29))
        self.st.record([self.R()], {}, AS_OF, datetime(2026, 6, 30))
        self.assertEqual([s for _, s in self.st.history("silver", "unique_key")], ["pass", "fail"])


class TestLineage(unittest.TestCase):
    def test_validation_rejects_malformed_events(self):
        good = lineage.event("COMPLETE", "job", [], [lineage.dataset("t")])
        lineage.validate(good)
        for broken in ({**good, "eventType": "DONE"}, {**good, "run": {"runId": "not-a-uuid"}}, {**good, "job": {"namespace": "", "name": "x"}},
                       {k: v for k, v in good.items() if k != "producer"}, {**good, "eventTime": "yesterday"}):
            with self.assertRaises((lineage.LineageError, ValueError, KeyError)):
                lineage.validate(broken)

    def test_a_quality_run_becomes_events_with_schema_counts_and_assertions(self):
        res = [engine.Result("t", "unique_key", "pass", "error"), engine.Result("t", "freshness", "fail", "error"), engine.Result("u", "range.v", "pass", "error")]
        ev_ = lineage.from_quality_run(res, {"t": [("k", "VARCHAR")], "u": []}, {"t": 10, "u": 5})
        self.assertEqual([(e["job"]["name"], e["eventType"]) for e in ev_], [("dq.contract.t", "FAIL"), ("dq.contract.u", "COMPLETE")])
        facets = ev_[0]["inputs"][0]["facets"]
        self.assertEqual(facets["dataQualityMetrics"]["rowCount"], 10)
        self.assertEqual([(a["assertion"], a["success"]) for a in facets["dataQualityAssertions"]["assertions"]], [("unique_key", True), ("freshness", False)])

    def test_a_dbt_manifest_becomes_start_complete_pairs_with_parents_as_inputs(self):
        manifest = {"nodes": {"model.p.a": {"resource_type": "model", "name": "a", "columns": {}}, "model.p.b": {"resource_type": "model", "name": "b", "columns": {"x": {"data_type": "int"}}},
                             "seed.p.s": {"resource_type": "seed", "name": "s", "columns": {}}, "test.p.t": {"resource_type": "test", "name": "t"}},
                    "sources": {}, "parent_map": {"model.p.a": ["seed.p.s"], "model.p.b": ["model.p.a", "seed.p.s"], "seed.p.s": [], "test.p.t": ["model.p.b"]}}
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "m.json"
            p.write_text(json.dumps(manifest))
            events = lineage.from_dbt_manifest(p)
        self.assertEqual(len(events), 6)                                              # 3 nodes x START/COMPLETE; the test node is not a dataset
        b = [e for e in events if e["job"]["name"] == "dbt.b" and e["eventType"] == "COMPLETE"][0]
        self.assertEqual(sorted(i["name"] for i in b["inputs"]), ["a", "s"])
        self.assertEqual(b["outputs"][0]["facets"]["schema"]["fields"], [{"name": "x", "type": "int"}])

    def test_events_are_written_as_json_lines(self):
        with tempfile.TemporaryDirectory() as d:
            lineage.write([lineage.event("COMPLETE", "j", [], [])], Path(d) / "a" / "e.jsonl")
            self.assertEqual(json.loads((Path(d) / "a" / "e.jsonl").read_text().splitlines()[0])["job"]["name"], "j")


class TestOnTheRealWarehouse(unittest.TestCase):
    """The contracts against the warehouse built by the lakehouse-chile project from its committed snapshot."""

    @classmethod
    def setUpClass(cls):
        cls.db = warehouse.build()
        cls.contracts = load_dir(ROOT / "contracts")
        cls.base = bl.load(ROOT / "baselines" / "baseline.json")

    def results(self, as_of):
        con = duckdb.connect(str(self.db), read_only=True)
        try:
            return engine.run(con, self.contracts, as_of, self.base)
        finally:
            con.close()

    def test_every_contract_dataset_exists_and_matches_its_declared_schema(self):
        res = self.results(date(2025, 12, 31))
        self.assertEqual([r for r in res if r.check.startswith("schema") and r.status != "pass"], [])

    def test_a_healthy_day_passes_every_error_level_check(self):
        res = self.results(date(2025, 12, 31))
        self.assertEqual([(r.dataset, r.check, r.detail) for r in engine.failing(res, "error")], [])
        self.assertGreater(len(res), 60)

    def test_it_finds_a_real_problem_in_the_data_the_cpi_series_stopped_in_december_2025(self):
        res = engine.failing(self.results(date(2026, 12, 4)), "error")
        self.assertEqual([(r.dataset, r.check) for r in res], [("silver_indicator_values", "freshness")])
        self.assertEqual(set(res[0].observed), {"ipc"})
        self.assertEqual(res[0].observed["ipc"]["last"][:10], "2025-12-01")

    def test_the_baseline_matches_the_current_contracts(self):
        self.assertEqual(set(self.base["volume"]), {"silver_indicator_values"})
        self.assertEqual(set(self.base["distribution"]["fct_indicator_daily"]), {"dolar", "euro", "libra_cobre"})


class TestEvaluation(unittest.TestCase):
    """The measured claims in the README. If the contracts or the baseline change, these numbers change and so must the README."""

    @classmethod
    def setUpClass(cls):
        cls.db = warehouse.build()
        cls.contracts = load_dir(ROOT / "contracts")
        cls.base = bl.load(ROOT / "baselines" / "baseline.json")
        cls.matrix = ev.detection_matrix(cls.db, cls.contracts, cls.base, date(2025, 6, 30))
        cls.replay = ev.false_alarm_replay(cls.db, cls.contracts, cls.base, date(2024, 1, 7), date(2026, 11, 29))
        cls.minimum = ev.min_detected(cls.matrix)

    def test_the_clean_copy_has_no_failures_at_the_fault_date(self):
        self.assertEqual(self.matrix["clean_failures"], [])

    def test_deterministic_rules_catch_the_smallest_faults(self):
        m = self.minimum
        self.assertEqual(m["nulls_in_values"], "0.0005")
        self.assertEqual(m["duplicate_keys"], "1")
        self.assertEqual(m["value_out_of_range"], "1")
        for f in ("column_renamed", "column_type_changed", "column_dropped", "column_added", "broken_reference"):
            self.assertEqual(m[f], "1", f)

    def test_staleness_is_detected_exactly_when_the_allowance_is_exceeded(self):
        lv = self.matrix["faults"]["stale_usd_series"]["levels"]
        self.assertEqual({k: v["detected"] for k, v in lv.items()}, {"2": False, "5": False, "6": True, "10": True, "30": True})

    def test_volume_loss_is_only_caught_when_large_enough(self):
        lv = self.matrix["faults"]["usd_volume_drop"]["levels"]
        self.assertEqual({k: v["detected"] for k, v in lv.items()}, {"0.1": False, "0.25": False, "0.5": True, "0.75": True})

    def test_a_volatility_regime_change_is_caught_only_when_large(self):
        lv = self.matrix["faults"]["volatility_shift"]["levels"]
        self.assertEqual({k: v["detected"] for k, v in lv.items()}, {"1.5": False, "2": False, "3": False, "5": True})

    def test_slow_drift_is_a_documented_blind_spot(self):
        self.assertTrue(all(not v["detected"] for v in self.matrix["faults"]["slow_drift"]["levels"].values()))

    def test_volume_never_cried_wolf_on_clean_later_data_and_distribution_did_sometimes(self):
        by = self.replay["by_check"]
        self.assertEqual([k for k in by if ".volume" in k], [])
        dist = sum(n for k, n in by.items() if ".distribution" in k)
        self.assertGreater(dist, 0)                                                   # honest: regime changes trip it
        self.assertLess(dist / self.replay["as_of_dates"], 0.15)

    def test_the_largest_source_of_alarms_is_the_real_stalled_cpi_series_not_noise(self):
        by = self.replay["by_check"]
        top = max(by, key=by.get)
        self.assertEqual(top, "silver_indicator_values.freshness[ipc]")
        others = [k for k in by if k != top and ".distribution" not in k]
        self.assertEqual(others, [])


class TestCli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = str(warehouse.build())

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_run_exit_codes_state_and_lineage(self):
        with tempfile.TemporaryDirectory() as d:
            st, lin = str(Path(d) / "s.duckdb"), str(Path(d) / "l" / "e.jsonl")
            code, out, _ = self.run_cli("run", "--db", self.db, "--as-of", "2025-12-31", "--state", st, "--lineage", lin)
            self.assertEqual(code, 0, out)
            code, out, _ = self.run_cli("run", "--db", self.db, "--as-of", "2026-12-04", "--state", st)
            self.assertEqual(code, 1)
            self.assertIn("freshness", out)
            code, out, _ = self.run_cli("incidents", "--state", st)
            self.assertEqual(code, 1)
            self.assertIn("ipc", out)
            self.assertIn("do:", out)
            events = [json.loads(line) for line in Path(lin).read_text().splitlines()]
            self.assertEqual(len(events), 5)
            for e in events:
                lineage.validate(e)

    def test_a_missing_table_is_reported_recorded_and_still_writes_lineage(self):
        with tempfile.TemporaryDirectory() as d:
            db, st, lin = str(Path(d) / "w.duckdb"), str(Path(d) / "s.duckdb"), Path(d) / "e.jsonl"
            duckdb.connect(db).close()
            code, out, _ = self.run_cli("run", "--db", db, "--as-of", "2025-12-31", "--state", st, "--lineage", str(lin))
            self.assertEqual(code, 1)
            self.assertIn("cannot read the dataset", out)
            self.assertEqual(len(lin.read_text().splitlines()), 5)
            iid = self.run_cli("incidents", "--state", st)[1].split()[0]
            self.assertEqual(self.run_cli("incidents", "--state", st, "--resolve", iid)[0], 1)      # 4 of 5 still open
            self.assertIn("4 open", self.run_cli("incidents", "--state", st)[1])

    def test_contracts_and_dbt_lineage_commands(self):
        self.assertEqual(self.run_cli("contracts")[0], 0)
        with tempfile.TemporaryDirectory() as d:
            code, out, _ = self.run_cli("lineage-dbt", str(warehouse.manifest()), "--out", str(Path(d) / "x.jsonl"))
            self.assertEqual(code, 0)
            self.assertGreater(len((Path(d) / "x.jsonl").read_text().splitlines()), 20)

    def test_a_broken_contract_fails_loudly_with_exit_2(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "x.yaml").write_text("dataset: Bad-Name\nowner: a@x.y\ncolumns: {a: {type: VARCHAR}}\n")
            code, _, err = self.run_cli("--contracts", d, "run", "--db", self.db)
            self.assertEqual(code, 2)
            self.assertIn("contract error", err)

    def test_baseline_command_writes_a_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = str(Path(d) / "b.json")
            code, out, _ = self.run_cli("--baseline", p, "baseline", "--db", self.db, "--from", "2021-01-04", "--until", "2022-12-31")
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(Path(p).read_text())["trained_until"], "2022-12-26")


class TestDocs(unittest.TestCase):
    def test_every_fault_and_check_family_is_documented_in_the_runbook_and_readme(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        from dq.faults import FAULTS
        for name in FAULTS:
            self.assertIn(name, readme, f"fault {name} is not in the README table")
        routing = yaml.safe_load((ROOT / "config" / "routing.yaml").read_text(encoding="utf-8"))
        for prefix in ("schema", "not_null", "unique_key", "freshness", "volume", "distribution", "relationship", "rule", "range", "allowed_values", "default"):
            self.assertIn(prefix, routing["actions"])


if __name__ == "__main__":
    unittest.main()
