"""Tests for cca_agg: prices, merge, snapshot. Unit tests use plain normalized dicts."""
import copy
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL / "scripts"))
sys.path.insert(0, str(SKILL))

import cca_agg  # noqa: E402
import cca_parse  # noqa: E402
import cca_schema  # noqa: E402
from tests import synth  # noqa: E402

NOW = "2026-12-05T08:00:00Z"
PRICES = cca_agg.load_prices(SKILL / "data" / "prices.json")
CWD = "/work/demo-api"
PID = cca_parse.project_id_of(CWD)
CWD2 = "/work/demo-web"
PID2 = cca_parse.project_id_of(CWD2)


def rec(session="s1", key="k1", ts="2026-12-04T10:00:00Z", cwd=CWD, branch="feature/demo",
        model="claude-sample-1", inp=1000, out=200, cr=3000, cc=500, sidechain=False,
        tools=(), tool_use_ids=(), version="2.1.0", agent_id=None, source="transcript"):
    return {"session_id": session, "key": key, "ts": ts, "cwd": cwd, "branch": branch,
            "model": model, "input": inp, "output": out, "cache_read": cr, "cache_creation": cc,
            "sidechain": sidechain, "tools": list(tools), "version": version, "source": source,
            "tool_use_ids": list(tool_use_ids), "agent_id": agent_id}


def build(recs, meta=None, **kw):
    index = cca_agg.new_index()
    cca_agg.merge_records(index, recs)
    if meta:
        cca_agg.merge_meta(index, meta)
    return index, snap(index, **kw)


def snap(index, **kw):
    args = dict(scope="all", project=None, session=None, date_from=None, date_to=None,
                model=None, now=NOW, redact=False, prices=PRICES, provenance={})
    args.update(kw)
    return cca_agg.build_snapshot(index, **args)


class PricesTests(unittest.TestCase):
    def test_shipped_prices(self):
        self.assertRegex(PRICES["as_of"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(PRICES["note"], "list price, not billed; no 5-minute versus 1-hour "
                         "cache-write pricing, no long-context tiers")
        self.assertIn("claude-sample", PRICES["models"])

    def test_bad_prices_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "p.json"
            synth.put(bad, '{"as_of":"x","note":"y","models":{"m":{"input":1}}}')
            with self.assertRaises(ValueError):
                cca_agg.load_prices(bad)
            synth.put(bad, "[]")
            with self.assertRaises(ValueError):
                cca_agg.load_prices(bad)

    def test_estimate_math(self):
        cost = cca_agg.estimate_cost("claude-sample-1", rec(), PRICES)
        self.assertAlmostEqual(cost, (1000 * 3 + 200 * 15 + 3000 * 0.3 + 500 * 3.75) / 1e6)

    def test_longest_prefix_wins(self):
        prices = {"models": {
            "claude-a": {"input": 1, "output": 1, "cache_read": 1, "cache_creation": 1},
            "claude-a-b": {"input": 2, "output": 2, "cache_read": 2, "cache_creation": 2}}}
        r = rec(inp=1000000, out=0, cr=0, cc=0)
        self.assertAlmostEqual(cca_agg.estimate_cost("claude-a-b-9", r, prices), 2.0)
        self.assertAlmostEqual(cca_agg.estimate_cost("claude-a-c", r, prices), 1.0)

    def test_unknown_or_missing_model_is_none(self):
        self.assertIsNone(cca_agg.estimate_cost("mystery-1", rec(), PRICES))
        self.assertIsNone(cca_agg.estimate_cost(None, rec(), PRICES))

    def test_limits_load(self):
        self.assertEqual(cca_agg.load_limits(), cca_agg.DEFAULT_LIMITS)
        shipped = cca_agg.load_limits(SKILL / "data" / "limits.json")
        self.assertEqual(set(shipped), set(cca_agg.DEFAULT_LIMITS))
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "l.json"
            synth.put(bad, '{"max_files": 0}')
            with self.assertRaises(ValueError):
                cca_agg.load_limits(bad)


class MergeTests(unittest.TestCase):
    def test_new_index_shape(self):
        self.assertEqual(cca_agg.new_index(), {
            "version": 1, "files": {}, "records": {}, "vendor_cost": {}, "statusline_latest": {},
            "hook_tool_counts": {}, "tool_error_ids": {}, "adapters": {}, "unknown_types": {},
            "parse_errors": 0})

    def test_idempotent(self):
        index = cca_agg.new_index()
        recs = [rec(key="a"), rec(key="b", tools=["Read"], tool_use_ids=["t1"])]
        self.assertEqual(cca_agg.merge_records(index, recs), 2)
        first = copy.deepcopy(index)
        self.assertEqual(cca_agg.merge_records(index, recs), 0)
        self.assertEqual(index, first)
        self.assertEqual(snap(index), snap(first))

    def test_last_usage_wins_and_counts_once(self):
        _, s = build([rec(key="m1", inp=10, out=5, cr=0, cc=0),
                      rec(key="m1", inp=100, out=50, cr=7, cc=3)])
        self.assertEqual(s["totals"]["input_tokens"], 100)
        self.assertEqual(s["totals"]["output_tokens"], 50)
        self.assertEqual(s["totals"]["cache_read_tokens"], 7)

    def test_same_key_other_session_is_separate(self):
        _, s = build([rec(session="a", key="m1"), rec(session="b", key="m1")])
        self.assertEqual(s["totals"]["sessions"], 2)
        self.assertEqual(s["totals"]["input_tokens"], 2000)

    def test_tool_union_across_records_of_one_key(self):
        recs = [rec(key="m1", tools=["Read"], tool_use_ids=["t1"]),
                rec(key="m1", tools=["Edit"], tool_use_ids=["t2"]),
                rec(key="m1", tools=["Read", "Edit"], tool_use_ids=["t1", "t2"])]
        _, s = build(recs)
        self.assertEqual(s["totals"]["tool_calls"], 2)
        self.assertEqual(s["tool_counts"], {"Edit": 1, "Read": 1})
        self.assertEqual(s["totals"]["input_tokens"], 1000)

    def test_split_across_incremental_runs(self):
        full = cca_agg.new_index()
        cca_agg.merge_records(full, [rec(key="m", tools=["Read", "Edit"], tool_use_ids=["t1", "t2"])])
        part = cca_agg.new_index()
        cca_agg.merge_records(part, [rec(key="m", tools=["Read"], tool_use_ids=["t1"])])
        cca_agg.merge_records(part, [rec(key="m", tools=["Edit"], tool_use_ids=["t2"])])
        cca_agg.merge_records(part, [rec(key="m", tools=["Edit"], tool_use_ids=["t2"])])
        self.assertEqual(snap(full)["totals"]["tool_calls"], snap(part)["totals"]["tool_calls"])
        self.assertEqual(snap(full)["tool_counts"], snap(part)["tool_counts"])

    def test_tools_without_ids_use_synthetic_ids(self):
        index = cca_agg.new_index()
        r = rec(key="m", tools=["Read", "Read", "Edit"])
        cca_agg.merge_records(index, [r])
        cca_agg.merge_records(index, [r])
        s = snap(index)
        self.assertEqual(s["totals"]["tool_calls"], 3)
        self.assertEqual(s["tool_counts"], {"Edit": 1, "Read": 2})

    def test_three_records_one_message_two_tool_blocks(self):
        recs = [rec(key="msg_1", tools=["Read"], tool_use_ids=["t1"]),
                rec(key="msg_1", tools=[], tool_use_ids=[]),
                rec(key="msg_1", tools=["Edit"], tool_use_ids=["t2"])]
        _, s = build(recs)
        self.assertEqual(s["totals"]["tool_calls"], 2)
        self.assertEqual(s["totals"]["input_tokens"], 1000)

    def test_cwd_replaced_before_storing(self):
        home_win = "C:\\Users\\" + "canary-user" + "\\proj\\demo-api"
        home_posix = "/home/" + "canary-user" + "/proj/demo-api"
        index = cca_agg.new_index()
        cca_agg.merge_records(index, [rec(key="a", cwd=home_win), rec(key="b", cwd=home_posix)])
        dump = json.dumps(index)
        self.assertNotIn("canary-user", dump)
        self.assertNotIn('"cwd"', dump)
        entry = index["records"]["s1"]["a"]
        self.assertEqual(entry["project_id"], cca_parse.project_id_of(home_win))
        self.assertEqual(entry["project_label"], cca_parse.project_label_of(home_win))
        s = snap(index)
        self.assertNotIn("canary-user", json.dumps(s))

    def test_synthetic_model_and_ledger_sources_ignored(self):
        index = cca_agg.new_index()
        n = cca_agg.merge_records(index, [rec(model="<synthetic>"), rec(key="x", source="hooks"),
                                          rec(key="y", source="statusline")])
        self.assertEqual(n, 0)
        s = snap(index)
        self.assertEqual(s["totals"]["sessions"], 0)
        self.assertEqual(s["source_provenance"]["completeness"], "complete")
        self.assertNotIn("<synthetic>", json.dumps(s))

    def test_bad_values_are_sanitized(self):
        r = rec(inp=-5, out="7", cr=True, cc=10 ** 30)
        _, s = build([r])
        self.assertEqual(s["totals"]["input_tokens"], 0)
        self.assertEqual(s["totals"]["output_tokens"], 0)
        self.assertEqual(s["totals"]["cache_read_tokens"], 0)
        self.assertEqual(s["totals"]["cache_creation_tokens"], cca_agg.MAX_TOKEN_VALUE)

    def test_non_records_skipped(self):
        index = cca_agg.new_index()
        n = cca_agg.merge_records(index, ["x", None, {"session_id": "a"}, {"key": "k"}])
        self.assertEqual(n, 0)

    def test_deleted_file_history_kept(self):
        index = cca_agg.new_index()
        cca_agg.merge_records(index, [rec()])
        cca_agg.record_file_state(index, "projects/p/s1.jsonl", 100, 100, 5)
        del index["files"][cca_agg.file_key("projects/p/s1.jsonl")]
        self.assertEqual(snap(index)["totals"]["input_tokens"], 1000)

    def test_file_state_restart_rules(self):
        index = cca_agg.new_index()
        rel = "projects/p/s1.jsonl"
        self.assertEqual(cca_agg.start_offset_for(index, rel, 100, 1), 0)
        cca_agg.record_file_state(index, rel, 90, 100, 7)
        self.assertEqual(cca_agg.start_offset_for(index, rel, 100, 7), 90)
        self.assertEqual(cca_agg.start_offset_for(index, rel, 150, 9), 90)
        self.assertEqual(cca_agg.start_offset_for(index, rel, 80, 9), 0)
        self.assertEqual(cca_agg.start_offset_for(index, rel, 100, 8), 0)
        for bad in ("/abs/x.jsonl", "C:/x.jsonl", "a\\b.jsonl", "../x.jsonl", ""):
            with self.assertRaises(ValueError):
                cca_agg.record_file_state(index, bad, 1, 1, 1)

    def test_rewritten_file_remerge_keeps_totals_equal(self):
        index = cca_agg.new_index()
        recs = [rec(key="a"), rec(key="b", inp=5)]
        cca_agg.merge_records(index, recs)
        before = snap(index)["totals"]
        cca_agg.merge_records(index, recs)
        self.assertEqual(snap(index)["totals"], before)
        meta = {"unknown_types": {"weird": 2}, "parse_errors": 1, "adapter": "cc-2.x"}
        cca_agg.merge_meta(index, meta, file="projects/enc/a.jsonl", restart=True)
        whole = snap(index)
        cca_agg.merge_records(index, recs)
        cca_agg.merge_meta(index, meta, file="projects/enc/a.jsonl", restart=True)
        again = snap(index)
        for key in ("totals", "unknown_record_types", "parse_errors", "series", "notes"):
            self.assertEqual(again[key], whole[key], key)

    def test_merge_meta(self):
        index = cca_agg.new_index()
        cca_agg.merge_meta(index, {
            "unknown_types": {"weird": 2},
            "vendor_cost": [{"session_id": "s1", "total_cost_usd": 1.0, "lines_added": 1,
                             "lines_removed": 0, "duration_ms": 10},
                            {"session_id": "s1", "total_cost_usd": 2.5, "lines_added": 4,
                             "lines_removed": 1, "duration_ms": 20}],
            "statusline_latest": {"s1": {"cost_usd": 0.5}},
            "hook_tool_counts": {"Read": 2},
            "tool_error_ids": {"s1": ["e1", "e2"]},
            "adapter": "cc-2.x"})
        cca_agg.merge_meta(index, {"unknown_types": {"weird": 1}, "statusline_latest": {"s1": {"cost_usd": 0.9}},
                                   "hook_tool_counts": {"Read": 1}, "tool_error_ids": {"s1": ["e2", "e3"]},
                                   "adapter": "unknown"})
        self.assertEqual(index["unknown_types"], {"weird": 3})
        self.assertEqual(index["vendor_cost"]["s1"]["total_cost_usd"], 2.5)
        self.assertEqual(index["statusline_latest"]["s1"], {"cost_usd": 0.9})
        self.assertEqual(index["hook_tool_counts"], {"Read": 3})
        self.assertEqual(index["tool_error_ids"]["s1"], ["e1", "e2", "e3"])
        self.assertEqual(index["adapters"], {"cc-2.x": 1, "unknown": 1})
        cca_agg.merge_meta(index, None)


class TotalsTests(unittest.TestCase):
    def test_totals_math(self):
        recs = [rec(key="a", inp=1000, out=100, cr=3000, cc=10),
                rec(key="b", inp=3000, out=300, cr=1000, cc=20, session="s2")]
        _, s = build(recs)
        t = s["totals"]
        self.assertEqual((t["sessions"], t["input_tokens"], t["output_tokens"]), (2, 4000, 400))
        self.assertEqual((t["cache_read_tokens"], t["cache_creation_tokens"]), (4000, 30))
        self.assertEqual(t["cache_hit_ratio"], 0.5)
        self.assertEqual(t["estimated_cost_basis"], "client-side-list-price")
        for name in ("active_time_seconds", "lines_added", "lines_removed", "tool_rejections", "compactions"):
            self.assertIsNone(t[name])

    def test_cache_hit_ratio(self):
        _, s = build([rec(inp=300, cr=100, cc=0)])
        self.assertEqual(s["totals"]["cache_hit_ratio"], 0.25)
        _, s = build([rec(inp=0, cr=0)])
        self.assertIsNone(s["totals"]["cache_hit_ratio"])
        _, s = build([rec(inp=0, cr=50)])
        self.assertEqual(s["totals"]["cache_hit_ratio"], 1.0)

    def test_rounding_is_half_even_two_decimals(self):
        self.assertEqual(cca_agg._r2(0.125), 0.12)
        self.assertEqual(cca_agg._r2(0.135), 0.14)
        self.assertEqual(cca_agg._r2(1.5), 1.5)
        _, s = build([rec(inp=1000000, out=0, cr=0, cc=0)])
        self.assertEqual(s["totals"]["estimated_cost_usd"], 3.0)

    def test_cost_estimate_and_series_cost(self):
        _, s = build([rec(inp=1000000, out=1000000, cr=0, cc=0)])
        self.assertEqual(s["totals"]["estimated_cost_usd"], 18.0)
        self.assertEqual(s["series"][0]["estimated_cost_usd"], 18.0)

    def test_unknown_model_partial(self):
        _, s = build([rec(key="a", inp=1000000, out=0, cr=0, cc=0),
                      rec(key="b", model="mystery-9", inp=1000000, out=0, cr=0, cc=0)])
        self.assertEqual(s["totals"]["estimated_cost_usd"], 3.0)
        self.assertEqual(s["source_provenance"]["completeness"], "partial")
        self.assertTrue(any("mystery-9" in n for n in s["notes"]))
        rows = {r["model"]: r for r in s["series"]}
        self.assertIsNone(rows["mystery-9"]["estimated_cost_usd"])

    def test_only_unknown_model_cost_null(self):
        _, s = build([rec(model="mystery-9")])
        self.assertIsNone(s["totals"]["estimated_cost_usd"])
        self.assertEqual(s["source_provenance"]["completeness"], "partial")

    def test_missing_model_is_unknown(self):
        _, s = build([rec(model=None)])
        self.assertIsNone(s["totals"]["estimated_cost_usd"])
        self.assertEqual(s["source_provenance"]["completeness"], "partial")

    def test_unknown_adapter_partial_with_note(self):
        _, s = build([rec(version="9.9.9")])
        self.assertEqual(s["source_provenance"]["transcript_adapter"], "unknown")
        self.assertEqual(s["source_provenance"]["completeness"], "partial")
        self.assertTrue(any("not recognised" in n for n in s["notes"]))
        _, s = build([rec()], provenance={"transcript_adapter": "unknown"})
        self.assertEqual(s["source_provenance"]["completeness"], "partial")
        index = cca_agg.new_index()
        cca_agg.merge_records(index, [rec()])
        cca_agg.merge_meta(index, {"adapter": "unknown"})
        self.assertEqual(snap(index)["source_provenance"]["completeness"], "partial")

    def test_known_adapter_complete(self):
        _, s = build([rec()])
        self.assertEqual(s["source_provenance"]["transcript_adapter"], "cc-2.x")
        self.assertEqual(s["source_provenance"]["completeness"], "complete")
        self.assertIs(s["source_provenance"]["transcript"], True)
        self.assertIs(s["source_provenance"]["otel"], False)

    def test_empty_index(self):
        s = snap(cca_agg.new_index())
        self.assertEqual(s["totals"]["sessions"], 0)
        self.assertEqual(s["series"], [])
        self.assertIsNone(s["current_session"])
        self.assertEqual(cca_schema.validate_snapshot(s), [])
        self.assertIs(s["source_provenance"]["transcript"], False)

    def test_provenance_notes_and_partial(self):
        _, s = build([rec()], provenance={"notes": ["file limit reached"], "partial": True})
        self.assertIn("file limit reached", s["notes"])
        self.assertEqual(s["source_provenance"]["completeness"], "partial")

    def test_labels(self):
        _, s = build([rec()])
        self.assertEqual(s["labels"]["tokens"], "derived")
        self.assertEqual(s["labels"]["cost"], "estimated")
        self.assertEqual(s["labels"]["vendor_reported"], "reported")

    def test_model_totals_uncapped(self):
        _, s = build([rec(key="a"), rec(key="b", model="mystery-9", inp=7, out=0, cr=0, cc=0)],
                     limits={"max_series_rows": 1})
        self.assertEqual(set(s["model_totals"]), {"claude-sample-1", "mystery-9"})
        self.assertEqual(s["model_totals"]["mystery-9"]["input"], 7)
        self.assertIsNone(s["model_totals"]["mystery-9"]["estimated_cost_usd"])
        self.assertEqual(s["model_totals"]["claude-sample-1"]["input"], 1000)


class ScopeFilterTests(unittest.TestCase):
    def setUp(self):
        self.recs = [
            rec(session="s1", key="a", ts="2026-12-01T10:00:00Z", cwd=CWD, inp=100),
            rec(session="s2", key="b", ts="2026-12-03T10:00:00Z", cwd=CWD, inp=200),
            rec(session="s3", key="c", ts="2026-12-04T10:00:00Z", cwd=CWD2, inp=400,
                model="claude-sample-2"),
        ]
        self.index, _ = build(self.recs)

    def test_scope_all(self):
        s = snap(self.index, scope="all", project=PID)
        self.assertEqual(s["totals"]["input_tokens"], 700)
        self.assertEqual(s["totals"]["sessions"], 3)
        self.assertIsNone(s["filters"]["project"])
        self.assertIsNone(s["current_session"])

    def test_scope_project_by_id_and_by_path(self):
        by_id = snap(self.index, scope="project", project=PID)
        by_path = snap(self.index, scope="project", project=CWD)
        self.assertEqual(by_id, by_path)
        self.assertEqual(by_id["totals"]["input_tokens"], 300)
        self.assertEqual(by_id["filters"]["project"], {"id": PID, "label": "demo-api"})
        self.assertNotIn("/work", json.dumps(by_id))

    def test_scope_project_without_project_includes_all_with_note(self):
        s = snap(self.index, scope="project", project=None)
        self.assertEqual(s["totals"]["input_tokens"], 700)
        self.assertTrue(any("no project" in n for n in s["notes"]))

    def test_scope_current_is_latest_session(self):
        s = snap(self.index, scope="current")
        self.assertEqual(s["current_session"]["session_id"], "s3")
        self.assertEqual(s["totals"]["sessions"], 1)
        self.assertEqual(s["totals"]["input_tokens"], 400)

    def test_scope_current_within_project(self):
        s = snap(self.index, scope="current", project=PID)
        self.assertEqual(s["current_session"]["session_id"], "s2")
        self.assertEqual(s["current_session"]["project_label"], "demo-api")

    def test_scope_current_with_session(self):
        s = snap(self.index, scope="current", session="s1")
        self.assertEqual(s["current_session"]["session_id"], "s1")
        self.assertEqual(s["filters"]["session"], "s1")

    def test_session_gives_current_block_in_any_scope(self):
        s = snap(self.index, scope="all", session="s2")
        self.assertEqual(s["current_session"]["session_id"], "s2")
        self.assertEqual(s["totals"]["input_tokens"], 200)

    def test_current_no_match(self):
        s = snap(self.index, scope="current", session="unknown")
        self.assertIsNone(s["current_session"])
        self.assertEqual(s["totals"]["sessions"], 0)
        self.assertEqual(cca_schema.validate_snapshot(s), [])
        s = snap(self.index, scope="current", project=cca_parse.project_id_of("/work/other"))
        self.assertIsNone(s["current_session"])

    def test_current_session_block_keys(self):
        s = snap(self.index, scope="current")
        self.assertEqual(set(s["current_session"]), {
            "session_id", "project_id", "project_label", "branch", "model", "started_at", "last_at",
            "input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens",
            "cache_hit_ratio", "estimated_cost_usd", "tool_calls", "errors", "subagent_runs",
            "context_used_pct", "context_window_size"})

    def test_model_filter(self):
        s = snap(self.index, model="claude-sample-2")
        self.assertEqual(s["totals"]["input_tokens"], 400)
        self.assertEqual(s["filters"]["model"], "claude-sample-2")

    def test_date_filters_inclusive(self):
        s = snap(self.index, date_from="2026-12-03", date_to="2026-12-04")
        self.assertEqual(s["totals"]["input_tokens"], 600)
        s = snap(self.index, date_from="2026-12-04", date_to="2026-12-04")
        self.assertEqual(s["totals"]["input_tokens"], 400)
        s = snap(self.index, date_to="2026-12-01")
        self.assertEqual(s["totals"]["input_tokens"], 100)
        self.assertEqual((s["filters"]["date_from"], s["filters"]["date_to"]), (None, "2026-12-01"))

    def test_bad_dates_and_scope(self):
        with self.assertRaises(ValueError):
            snap(self.index, date_from="2026-12-05", date_to="2026-12-04")
        for bad in ("2026/12/01", "2026-13-01", "2026-02-30", "x", 5):
            with self.assertRaises(ValueError):
                snap(self.index, date_from=bad)
        with self.assertRaises(ValueError):
            snap(self.index, scope="galaxy")


class DateBucketTests(unittest.TestCase):
    def test_utc_bucketing_across_offsets(self):
        recs = [rec(key="a", ts="2026-12-04T23:30:00-05:00"),
                rec(key="b", ts="2026-12-05T00:30:00+02:00"),
                rec(key="c", ts="2026-12-04T23:59:59.999Z"),
                rec(key="d", ts="2026-12-05T00:00:00Z")]
        _, s = build(recs)
        days = {r["date"]: r["input_tokens"] for r in s["series"]}
        self.assertEqual(days, {"2026-12-04": 2000, "2026-12-05": 2000})

    def test_boundary_inclusive_with_offsets(self):
        index, _ = build([rec(key="a", ts="2026-12-04T23:30:00-05:00")])
        self.assertEqual(snap(index, date_from="2026-12-05", date_to="2026-12-05")["totals"]["input_tokens"], 1000)
        self.assertEqual(snap(index, date_to="2026-12-04")["totals"]["input_tokens"], 0)

    def test_parse_ts_forms(self):
        self.assertEqual(cca_agg.parse_ts("2026-12-04T10:00:00Z").hour, 10)
        self.assertEqual(cca_agg.parse_ts("2026-12-04T10:00:00+0530").hour, 4)
        self.assertEqual(cca_agg.parse_ts("2026-12-04T10:00:00.123456789Z").microsecond, 123456)
        self.assertEqual(cca_agg.parse_ts("2026-12-04").day, 4)
        self.assertEqual(cca_agg.parse_ts("2026-12-04 10:00").minute, 0)
        for bad in (None, "", "yesterday", "2026-13-40T00:00:00Z", "2026-12-04T10:00:00+25:00", 5):
            self.assertIsNone(cca_agg.parse_ts(bad))

    def test_null_date_bucket_and_note(self):
        _, s = build([rec(key="a", ts=None), rec(key="b", ts="garbage"), rec(key="c")])
        dates = [r["date"] for r in s["series"]]
        self.assertEqual(dates, ["2026-12-04", None])
        self.assertEqual(s["series"][-1]["input_tokens"], 2000)
        self.assertTrue(any(n.startswith("2 record(s) have no usable timestamp") for n in s["notes"]))
        self.assertEqual(s["totals"]["input_tokens"], 3000)
        self.assertEqual(cca_schema.validate_snapshot(s), [])

    def test_date_filter_excludes_null_with_note(self):
        index, _ = build([rec(key="a", ts=None), rec(key="c")])
        s = snap(index, date_from="2026-12-01")
        self.assertEqual(s["totals"]["input_tokens"], 1000)
        self.assertTrue(any("left out by the date filter" in n for n in s["notes"]))

    def test_series_sorted_ascending(self):
        recs = [rec(key="a", ts="2026-12-04T10:00:00Z", cwd=CWD2),
                rec(key="b", ts="2026-12-02T10:00:00Z"),
                rec(key="c", ts="2026-12-04T10:00:00Z", cwd=CWD),
                rec(key="d", ts="2026-12-03T10:00:00Z", model="claude-sample-0")]
        _, s = build(recs)
        order = [(r["date"], r["project_id"], r["model"]) for r in s["series"]]
        self.assertEqual(order, sorted(order))
        for row in s["series"]:
            self.assertIn(row["project_label"], ("demo-api", "demo-web"))
            for value in row.values():
                self.assertNotIsInstance(value, (dict, list))

    def test_series_sessions_distinct_per_row(self):
        _, s = build([rec(session="a", key="1"), rec(session="a", key="2"), rec(session="b", key="3")])
        self.assertEqual(len(s["series"]), 1)
        self.assertEqual(s["series"][0]["sessions"], 2)

    def test_series_cap_keeps_newest_with_note(self):
        recs = [rec(key=str(i), ts="2026-12-%02dT10:00:00Z" % (i + 1)) for i in range(6)]
        recs.append(rec(key="n", ts=None))
        _, s = build(recs, limits={"max_series_rows": 3})
        self.assertEqual([r["date"] for r in s["series"]], ["2026-12-05", "2026-12-06", None])
        self.assertTrue(any("series truncated" in n for n in s["notes"]))
        self.assertEqual(s["totals"]["input_tokens"], 7000)
        _, s = build(recs, limits={"max_series_rows": 4})
        self.assertEqual(len(s["series"]), 4)

    def test_series_csv_rendering(self):
        _, s = build([rec(key="a"), rec(key="b", ts="2026-12-03T10:00:00Z")])
        header = list(s["series"][0])
        lines = [",".join(header)] + [",".join("" if r[h] is None else str(r[h]) for h in header)
                                      for r in s["series"]]
        self.assertEqual(len(lines), 3)
        self.assertTrue(all(line.count(",") == len(header) - 1 for line in lines))


class RollupTests(unittest.TestCase):
    def test_tool_counts(self):
        _, s = build([rec(key="a", tools=["Read", "Edit"], tool_use_ids=["1", "2"]),
                      rec(key="b", tools=["Read"], tool_use_ids=["3"])])
        self.assertEqual(s["tool_counts"], {"Edit": 1, "Read": 2})
        self.assertEqual(s["totals"]["tool_calls"], 3)

    def test_subagent_runs_by_agent_id(self):
        recs = [rec(key="a", sidechain=True, agent_id="ag1"), rec(key="b", sidechain=True, agent_id="ag1"),
                rec(key="c", sidechain=True, agent_id="ag2"), rec(key="d"),
                rec(key="e", sidechain=False, agent_id="ag9")]
        _, s = build(recs)
        self.assertEqual(s["totals"]["subagent_runs"], 2)

    def test_sidechain_without_agent_id_counts_per_session(self):
        _, s = build([rec(key="a", sidechain=True), rec(key="b", sidechain=True),
                      rec(session="s2", key="c", sidechain=True)])
        self.assertEqual(s["totals"]["subagent_runs"], 2)

    def test_errors_are_distinct_ids_per_session_in_scope(self):
        index, _ = build([rec(session="s1"), rec(session="s2", key="b")],
                         meta={"tool_error_ids": {"s1": ["e1", "e2"], "s2": ["e3"], "gone": ["e9"]}})
        cca_agg.merge_meta(index, {"tool_error_ids": {"s1": ["e1"]}})
        self.assertEqual(snap(index)["totals"]["errors"], 3)
        self.assertEqual(snap(index, scope="current", session="s1")["totals"]["errors"], 2)
        self.assertEqual(snap(index, scope="current", session="s1")["current_session"]["errors"], 2)


class LedgerTests(unittest.TestCase):
    def test_vendor_reported_separate_and_last_per_session(self):
        meta = {"vendor_cost": [
            {"session_id": "s1", "total_cost_usd": 1.0, "lines_added": 2, "lines_removed": 1, "duration_ms": 5},
            {"session_id": "s1", "total_cost_usd": 4.0, "lines_added": 9, "lines_removed": 3, "duration_ms": 50},
            {"session_id": "s2", "total_cost_usd": 1.5, "lines_added": 1, "lines_removed": 0, "duration_ms": 7}]}
        _, s = build([rec(session="s1"), rec(session="s2", key="b")], meta=meta)
        self.assertEqual(s["vendor_reported"], {"cost_usd": 5.5, "lines_added": 10, "lines_removed": 3,
                                                "duration_ms": 57, "sessions": 2, "source": "cost-state"})
        self.assertNotEqual(s["totals"]["estimated_cost_usd"], 5.5)
        self.assertIsNone(s["totals"]["lines_added"])
        self.assertIsNone(s["totals"]["lines_removed"])

    def test_vendor_only_for_sessions_in_scope(self):
        meta = {"vendor_cost": [{"session_id": "s1", "total_cost_usd": 1.0},
                                {"session_id": "s2", "total_cost_usd": 2.0}]}
        index, _ = build([rec(session="s1"), rec(session="s2", key="b")], meta=meta)
        s = snap(index, scope="current", session="s2")
        self.assertEqual(s["vendor_reported"]["cost_usd"], 2.0)
        self.assertEqual(s["vendor_reported"]["sessions"], 1)

    def test_vendor_null_when_absent(self):
        _, s = build([rec()])
        self.assertIsNone(s["vendor_reported"])
        self.assertIsNone(s["hook_tool_counts"])

    def test_statusline_preferred_and_not_summed(self):
        index, _ = build([rec()], meta={
            "statusline_latest": {"s1": {"cost_usd": 2.0, "lines_added": 3}},
            "vendor_cost": [{"session_id": "s1", "total_cost_usd": 9.0, "lines_added": 9,
                             "lines_removed": 4, "duration_ms": 100}]})
        for value in (2.5, 3.0, 4.0):
            cca_agg.merge_meta(index, {"statusline_latest": {"s1": {"cost_usd": value, "lines_added": 3}}})
        v = snap(index)["vendor_reported"]
        self.assertEqual(v["cost_usd"], 4.0)
        self.assertEqual(v["lines_added"], 3)
        self.assertEqual(v["lines_removed"], 4)
        self.assertEqual(v["source"], "mixed")
        self.assertTrue(snap(index)["source_provenance"]["status_line"])

    def test_repeated_cost_state_uses_last_value(self):
        meta = {"vendor_cost": [{"session_id": "s1", "total_cost_usd": 1.0},
                                {"session_id": "s1", "total_cost_usd": 3.0}]}
        _, s = build([rec()], meta=meta)
        self.assertEqual(s["vendor_reported"]["cost_usd"], 3.0)

    def test_current_session_context_from_statusline(self):
        _, s = build([rec()], scope="current", meta={"statusline_latest": {"s1": {
            "context_used_pct": 42.5, "context_window_size": 200000}}})
        self.assertEqual(s["current_session"]["context_used_pct"], 42.5)
        self.assertEqual(s["current_session"]["context_window_size"], 200000)
        _, s = build([rec()], scope="current")
        self.assertIsNone(s["current_session"]["context_used_pct"])
        self.assertIsNone(s["current_session"]["context_window_size"])

    def test_hook_counts_not_added_to_tool_counts(self):
        _, s = build([rec(tools=["Read"], tool_use_ids=["t1"])],
                     meta={"hook_tool_counts": {"Read": 5, "Bash": 2}})
        self.assertEqual(s["tool_counts"], {"Read": 1})
        self.assertEqual(s["totals"]["tool_calls"], 1)
        self.assertEqual(s["hook_tool_counts"], {"Bash": 2, "Read": 5})
        self.assertTrue(s["source_provenance"]["hooks"])

    def test_unknown_types_and_parse_errors_passthrough(self):
        _, s = build([rec()], meta={"unknown_types": {"weird": 4}, "parse_errors": 2})
        self.assertEqual(s["unknown_record_types"], {"weird": 4})
        self.assertEqual(s["parse_errors"], 2)
        self.assertTrue(any("could not be parsed" in n for n in s["notes"]))


class AnomalyTests(unittest.TestCase):
    def kinds(self, s, kind):
        return [a["session_id"] for a in s["anomalies"] if a["kind"] == kind]

    def test_cost_p90_with_five_sessions(self):
        recs = [rec(session="s%d" % i, key="k", inp=100, out=i * 1000000, cr=900, cc=0)
                for i in range(1, 6)]
        _, s = build(recs)
        self.assertEqual(self.kinds(s, "cost"), ["s5"])
        item = [a for a in s["anomalies"] if a["kind"] == "cost"][0]
        self.assertEqual(item["value"], 75.0)
        self.assertEqual(item["threshold"], 75.0)
        self.assertEqual(set(item), {"session_id", "project_id", "kind", "value", "threshold"})
        self.assertEqual(item["project_id"], PID)

    def test_cost_needs_five_sessions(self):
        recs = [rec(session="s%d" % i, key="k", inp=100, out=i * 1000000, cr=900, cc=0)
                for i in range(1, 5)]
        _, s = build(recs)
        self.assertEqual(self.kinds(s, "cost"), [])

    def test_cost_ignores_unpriced_sessions(self):
        recs = [rec(session="s%d" % i, key="k", model="mystery-9") for i in range(6)]
        _, s = build(recs)
        self.assertEqual(self.kinds(s, "cost"), [])

    def test_cache_anomaly(self):
        _, s = build([rec(session="low", key="a", inp=60000, cr=1000, cc=0),
                      rec(session="small", key="b", inp=1000, cr=0, cc=0),
                      rec(session="good", key="c", inp=40000, cr=60000, cc=0),
                      rec(session="edge", key="d", inp=70000, cr=30000, cc=0),
                      rec(session="none", key="e", inp=0, cr=0, cc=0),
                      rec(session="prompt49", key="f", inp=49000, cr=0, cc=0)])
        self.assertEqual(self.kinds(s, "cache"), ["low"])
        item = [a for a in s["anomalies"] if a["kind"] == "cache"][0]
        self.assertEqual(item["threshold"], 0.3)
        self.assertEqual(item["value"], 0.02)

    def test_cache_prompt_includes_cache_creation(self):
        _, s = build([rec(inp=10000, cr=1000, cc=45000)])
        self.assertEqual(self.kinds(s, "cache"), ["s1"])

    def test_tool_error_anomaly(self):
        ids = ["t%d" % i for i in range(20)]
        recs = [rec(session="hot", key="a", tools=["Bash"] * 20, tool_use_ids=ids),
                rec(session="few", key="b", tools=["Bash"] * 19, tool_use_ids=ids[:19]),
                rec(session="calm", key="c", tools=["Bash"] * 20, tool_use_ids=ids)]
        meta = {"tool_error_ids": {"hot": ["e%d" % i for i in range(5)],
                                   "few": ["e%d" % i for i in range(19)],
                                   "calm": ["e%d" % i for i in range(4)]}}
        _, s = build(recs, meta=meta)
        self.assertEqual(self.kinds(s, "tool_errors"), ["hot"])
        item = [a for a in s["anomalies"] if a["kind"] == "tool_errors"][0]
        self.assertEqual((item["value"], item["threshold"]), (0.25, 0.25))

    def test_no_anomalies_for_ordinary_data(self):
        _, s = build([rec()])
        self.assertEqual(s["anomalies"], [])


class PrivacyTests(unittest.TestCase):
    def test_redact_labels_and_branch(self):
        index, plain = build([rec(), rec(key="b", cwd=CWD2, ts="2026-12-03T10:00:00Z")], scope="current")
        s = snap(index, scope="current", project=PID, redact=True)
        text = json.dumps(s)
        self.assertNotIn("demo-api", text)
        self.assertNotIn("feature/demo", text)
        self.assertEqual(s["current_session"]["project_label"], "project-" + PID[:6])
        self.assertRegex(s["current_session"]["branch"], r"^branch-[0-9a-f]{6}$")
        self.assertEqual(s["filters"]["project"], {"id": PID, "label": "project-" + PID[:6]})
        self.assertEqual(s["series"][0]["project_label"], "project-" + PID[:6])
        self.assertTrue(any("redacted" in n for n in s["notes"]))
        raw = snap(index, scope="current", project=PID, redact=False)
        self.assertEqual(raw["current_session"]["branch"], "feature/demo")

    def test_redact_all_scope(self):
        index, _ = build([rec(), rec(key="b", cwd=CWD2)])
        text = json.dumps(snap(index, scope="all", redact=True))
        self.assertNotIn("demo-web", text)
        self.assertNotIn("demo-api", text)

    def test_non_ascii_label(self):
        label = "caf" + chr(233) + chr(0x4e2d)
        index, _ = build([rec(cwd="/work/" + label)])
        s = snap(index)
        self.assertEqual(s["series"][0]["project_label"], label)
        self.assertEqual(json.loads(json.dumps(s)), s)

    def test_hostile_names_pass_through_unaltered_but_capped(self):
        names = synth.hostile_names()
        recs = [rec(key=str(i), cwd="/work/" + n, branch=n, model="claude-sample-" + n)
                for i, n in enumerate(names)]
        recs.append(rec(key="long", branch="B" * 5000, cwd="/work/" + "L" * 5000))
        index, s = build(recs)
        self.assertEqual(cca_schema.validate_snapshot(s), [])
        for entry in index["records"]["s1"].values():
            self.assertLessEqual(len(entry["branch"]), cca_agg.MAX_TEXT)
            self.assertLessEqual(len(entry["project_label"]), cca_agg.MAX_TEXT)
        for row in s["series"]:
            self.assertLessEqual(len(row["project_label"]), cca_agg.MAX_TEXT)

    def test_index_holds_no_content_keys(self):
        r = rec()
        r["text"] = "SECRET" + "-CANARY"
        r["content"] = "SECRET" + "-CANARY"
        index, s = build([r])
        self.assertNotIn("SECRET-CANARY", json.dumps(index))
        self.assertNotIn("SECRET-CANARY", json.dumps(s))


class SnapshotContractTests(unittest.TestCase):
    def full(self):
        recs = [rec(session="s1", key="a", tools=["Read"], tool_use_ids=["t1"], sidechain=True, agent_id="x"),
                rec(session="s2", key="b", cwd=CWD2, model="mystery-9", ts=None)]
        meta = {"vendor_cost": [{"session_id": "s1", "total_cost_usd": 1.0}],
                "tool_error_ids": {"s1": ["e1"]}, "hook_tool_counts": {"Read": 1},
                "unknown_types": {"weird": 1}, "adapter": "cc-2.x",
                "statusline_latest": {"s1": {"context_used_pct": 10, "context_window_size": 1000}}}
        return build(recs, meta=meta)[0]

    def test_validates_for_every_scope(self):
        index = self.full()
        for scope in cca_agg.SCOPES:
            s = snap(index, scope=scope, project=PID, redact=(scope == "project"))
            self.assertEqual(cca_schema.validate_snapshot(s), [], scope)
            self.assertEqual(s["schema_version"], "1.0.0")
            self.assertEqual(s["generated_at"], NOW)
            self.assertEqual(s["scope"], scope)

    def test_deterministic(self):
        a = json.dumps(snap(self.full(), scope="all"), sort_keys=False)
        b = json.dumps(snap(self.full(), scope="all"), sort_keys=False)
        self.assertEqual(a, b)

    def test_build_does_not_mutate_index(self):
        index = self.full()
        before = copy.deepcopy(index)
        snap(index, scope="current")
        self.assertEqual(index, before)

    def test_json_serializable_ascii_text(self):
        text = json.dumps(snap(self.full()))
        text.encode("ascii")

    def test_series_limits_from_file(self):
        limits = cca_agg.load_limits(SKILL / "data" / "limits.json")
        s = snap(self.full(), limits=limits)
        self.assertNotIn("series truncated", " ".join(s["notes"]))

    def test_cca_agg_source_policy(self):
        text = (SKILL / "scripts" / "cca_agg.py").read_text(encoding="utf-8")
        text.encode("ascii")
        banned = ["ev" + "al(", "ex" + "ec(", "comp" + "ile(", "sub" + "process", "soc" + "ket",
                  "__imp" + "ort__", "os.env" + "iron", "get" + "env", "ur" + "llib", "re" + "quests"]
        for word in banned:
            self.assertNotIn(word, text)
        self.assertNotRegex(text, "\u2014")
        self.assertIsNone(re.search(r"\bopen\(", text))


class IntegrationTests(unittest.TestCase):
    def test_synth_transcript_through_parser(self):
        records = [
            synth.assistant_rec("sess1", "req1", "u1", "claude-sample-1", 1000, 100, 2000, 50,
                                "2026-12-04T10:00:00.000Z", CWD, "feature/demo", tools=["Read"]),
            synth.assistant_rec("sess1", "req1", "u2", "claude-sample-1", 1000, 100, 2000, 50,
                                "2026-12-04T10:00:01.000Z", CWD, "feature/demo", tools=["Edit"]),
            synth.assistant_rec("sess1", "req1", "u3", "claude-sample-1", 1000, 250, 2000, 50,
                                "2026-12-04T10:00:02.000Z", CWD, "feature/demo"),
            synth.assistant_rec("sess1", "req2", "u4", "claude-sample-1", 10, 5, 0, 0,
                                "2026-12-04T11:00:00.000Z", CWD, "feature/demo"),
        ]
        normalized, meta = cca_parse.parse_transcript_records(records)
        index = cca_agg.new_index()
        cca_agg.merge_records(index, normalized)
        cca_agg.merge_meta(index, meta)
        s = snap(index, scope="project", project=CWD)
        self.assertEqual(s["totals"]["input_tokens"], 1010)
        self.assertEqual(s["totals"]["output_tokens"], 255)
        self.assertEqual(s["totals"]["cache_read_tokens"], 2000)
        self.assertEqual(s["totals"]["tool_calls"], 2)
        self.assertEqual(s["totals"]["sessions"], 1)
        self.assertEqual(cca_schema.validate_snapshot(s), [])
        again = cca_agg.new_index()
        cca_agg.merge_records(again, normalized)
        cca_agg.merge_records(again, normalized)
        self.assertEqual(snap(again, scope="all")["totals"], snap(index, scope="all")["totals"])

    def test_subagent_records_counted_once(self):
        main = synth.assistant_rec("sess1", "r1", "u1", "claude-sample-1", 100, 10, 0, 0,
                                   "2026-12-04T10:00:00.000Z", CWD, "b")
        side = synth.assistant_rec("sess1", "r2", "u2", "claude-sample-1", 50, 5, 0, 0,
                                   "2026-12-04T10:01:00.000Z", CWD, "b", sidechain=True)
        n1, _ = cca_parse.parse_transcript_records([main])
        n2, _ = cca_parse.parse_transcript_records([side], agent_hint="agent-a1")
        index = cca_agg.new_index()
        cca_agg.merge_records(index, n1 + n2)
        s = snap(index)
        self.assertEqual(s["totals"]["input_tokens"], 150)
        self.assertEqual(s["totals"]["subagent_runs"], 1)

    def test_ledger_parser_output_folds_in(self):
        lines = [synth.status_line("sess1", context_used_pct=12.5, context_window_size=200000,
                                   cost_usd=0.5),
                 synth.status_line("sess1", context_used_pct=20.0, context_window_size=200000,
                                   cost_usd=0.9),
                 synth.hook_line("sess1", tool_name="Read")]
        _, smeta = cca_parse.parse_ledger_records(lines[:2], "statusline")
        _, hmeta = cca_parse.parse_ledger_records(lines[2:], "hooks")
        main = synth.assistant_rec("sess1", "r1", "u1", "claude-sample-1", 100, 10, 0, 0,
                                   "2026-12-04T10:00:00.000Z", CWD, "b")
        norm, _ = cca_parse.parse_transcript_records([main])
        index = cca_agg.new_index()
        cca_agg.merge_records(index, norm)
        cca_agg.merge_meta(index, smeta)
        cca_agg.merge_meta(index, hmeta)
        s = snap(index, scope="current", session="sess1")
        self.assertEqual(s["current_session"]["context_used_pct"], 20.0)
        self.assertEqual(s["vendor_reported"]["cost_usd"], 0.9)
        self.assertEqual(s["totals"]["tool_calls"], 0)
        self.assertEqual(cca_schema.validate_snapshot(s), [])


class FileKeyAndMetaTests(unittest.TestCase):
    def test_file_key_hides_project_folder(self):
        user = "canary-" + "user"
        rel = "projects/C--Users-%s-demo-api/s1.jsonl" % user
        key = cca_agg.file_key(rel)
        self.assertNotIn(user, key)
        self.assertRegex(key, r"^projects/[0-9a-f]{10}/s1\.jsonl$")
        self.assertEqual(key, cca_agg.file_key(rel))
        nested = cca_agg.file_key("projects/C--Users-%s-x/sess/subagents/agent-a1.jsonl" % user)
        self.assertTrue(nested.endswith("/sess/subagents/agent-a1.jsonl"))
        self.assertNotIn(user, nested)
        self.assertEqual(cca_agg.file_key("other/x.jsonl"), "other/x.jsonl")
        with self.assertRaises(ValueError):
            cca_agg.file_key("/abs/x.jsonl")

    def test_file_state_keyed_by_hashed_folder(self):
        user = "canary-" + "user"
        rel = "projects/C--Users-%s-demo-api/s1.jsonl" % user
        index = cca_agg.new_index()
        cca_agg.merge_records(index, [rec()])
        cca_agg.record_file_state(index, rel, 90, 100, 7)
        self.assertEqual(cca_agg.start_offset_for(index, rel, 100, 7), 90)
        self.assertEqual(cca_agg.start_offset_for(index, rel, 50, 7), 0)
        self.assertNotIn(user, json.dumps(index))
        self.assertNotIn(user, json.dumps(snap(index)))
        self.assertEqual(list(index["files"]), [cca_agg.file_key(rel)])

    def test_meta_per_file_is_idempotent_on_restart(self):
        rel = "projects/enc/s1.jsonl"
        meta = {"unknown_types": {"weird": 2}, "parse_errors": 3, "adapter": "unknown"}
        index, _ = build([rec()])
        cca_agg.merge_meta(index, meta, file=rel, restart=True)
        first = snap(index)
        self.assertEqual(first["unknown_record_types"], {"weird": 2})
        self.assertEqual(first["parse_errors"], 3)
        self.assertEqual(first["source_provenance"]["completeness"], "partial")
        cca_agg.merge_meta(index, meta, file=rel, restart=True)
        again = snap(index)
        self.assertEqual(again["unknown_record_types"], {"weird": 2})
        self.assertEqual(again["parse_errors"], 3)
        cca_agg.merge_meta(index, {"unknown_types": {"weird": 1}, "parse_errors": 1,
                                   "adapter": "cc-2.x"}, file=rel)
        more = snap(index)
        self.assertEqual(more["unknown_record_types"], {"weird": 3})
        self.assertEqual(more["parse_errors"], 4)
        other = "projects/enc/s2.jsonl"
        cca_agg.merge_meta(index, {"unknown_types": {"weird": 5}}, file=other, restart=True)
        self.assertEqual(snap(index)["unknown_record_types"], {"weird": 8})
        self.assertNotIn("projects/enc", json.dumps(index))

    def test_filter_text_capped(self):
        index, _ = build([rec()])
        s = snap(index, scope="current", session="S" * 500, model="M" * 500)
        self.assertEqual(len(s["filters"]["session"]), cca_agg.MAX_TEXT)
        self.assertEqual(len(s["filters"]["model"]), cca_agg.MAX_TEXT)

    def test_duration_is_integer(self):
        _, s = build([rec()], meta={"vendor_cost": [{"session_id": "s1", "total_cost_usd": 1.0,
                                                    "duration_ms": 12345.0}]})
        self.assertIsInstance(s["vendor_reported"]["duration_ms"], int)
        self.assertEqual(s["vendor_reported"]["duration_ms"], 12345)
        self.assertEqual(cca_schema.validate_snapshot(s), [])


class CurrentPricesTests(unittest.TestCase):
    def cost(self, model):
        r = rec(inp=1000000, out=1000000, cr=0, cc=0)
        return cca_agg.estimate_cost(model, r, PRICES)

    def test_broad_opus_4_prefix_removed(self):
        self.assertNotIn("claude-opus-4", PRICES["models"])
        self.assertIsNone(self.cost("claude-opus-4-9"))
        self.assertAlmostEqual(self.cost("claude-opus-4-20250514"), 90.0)

    def test_current_families(self):
        self.assertAlmostEqual(self.cost("claude-opus-5-5"), 24.0)
        self.assertAlmostEqual(self.cost("claude-opus-5"), 30.0)
        self.assertAlmostEqual(self.cost("claude-sonnet-5-5"), 12.0)
        self.assertAlmostEqual(self.cost("claude-haiku-5-5"), 0.6)
        self.assertAlmostEqual(self.cost("claude-fable-5-2"), 48.0)
        self.assertAlmostEqual(self.cost("claude-fable-5-1"), 60.0)
        self.assertAlmostEqual(self.cost("claude-opus-4-8"), 30.0)
        self.assertAlmostEqual(self.cost("claude-haiku-4-5"), 6.0)

    def test_cache_read_verified_values(self):
        r = rec(inp=0, out=0, cr=1000000, cc=0)
        self.assertAlmostEqual(cca_agg.estimate_cost("claude-fable-5-2", r, PRICES), 0.2)
        self.assertAlmostEqual(cca_agg.estimate_cost("claude-opus-5-5", r, PRICES), 0.2)
        self.assertAlmostEqual(cca_agg.estimate_cost("claude-sonnet-5-5", r, PRICES), 0.1)

    def test_unlisted_future_model_unknown(self):
        self.assertIsNone(self.cost("claude-opus-9-9"))
        self.assertIsNone(self.cost("claude-sonnet-6"))
        self.assertIn("approximate", PRICES["details"])


if __name__ == "__main__":
    unittest.main()
