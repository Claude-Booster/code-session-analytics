"""Tests for the bounded index: pruning of vanished files, age and count caps.

Standard library only. Synthetic trees come from tests/synth.py and the Base
class of test_cli.py; limits are lowered with a patched load_limits so the
tests stay small.
"""

import datetime
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
sys.path.insert(0, str(SKILL / "scripts"))
sys.path.insert(0, str(HERE))

import cca_agg  # noqa: E402
import synth  # noqa: E402
from test_cli import Base, fkey, MODEL, PROJ  # noqa: E402

BASE_LIMITS = cca_agg.load_limits(SKILL / "data" / "limits.json")
STAMP = "2026-12-05T08:00:00Z"


def rec(sid, n, ts):
    return synth.assistant_rec(sid, "q%s%d" % (sid, n), "v%s%d" % (sid, n), MODEL, 100, 10, 0, 0,
                               ts, PROJ, "main")


def limited(**changes):
    return mock.patch.object(cca_agg, "load_limits", return_value=dict(BASE_LIMITS, **changes))


def record_count(index):
    return sum(len(bucket) for bucket in index["records"].values())


class LimitsTests(unittest.TestCase):
    def test_new_limits_have_bounded_defaults(self):
        for name in ("retention_days", "max_index_records"):
            self.assertIn(name, cca_agg.DEFAULT_LIMITS)
            self.assertGreater(cca_agg.DEFAULT_LIMITS[name], 0)
            self.assertEqual(BASE_LIMITS[name], cca_agg.DEFAULT_LIMITS[name])

    def test_limits_must_be_positive_integers(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "l.json"
            synth.put(bad, '{"retention_days": 0}')
            with self.assertRaises(ValueError):
                cca_agg.load_limits(bad)


class PruneUnitTests(unittest.TestCase):
    def make(self):
        index = cca_agg.new_index()
        cca_agg.merge_records(index, [
            {"session_id": "old", "key": "k1", "ts": "2026-01-01T00:00:00Z", "model": MODEL, "input": 1},
            {"session_id": "mid", "key": "k2", "ts": "2026-11-20T00:00:00Z", "model": MODEL, "input": 1},
            {"session_id": "new", "key": "k3", "ts": "2026-12-04T00:00:00Z", "model": MODEL, "input": 1},
            {"session_id": "new", "key": "k4", "ts": "2026-12-05T00:00:00Z", "model": MODEL, "input": 1},
        ])
        index["vendor_cost"]["old"] = {"total_cost_usd": 1.0}
        index["statusline_latest"]["old"] = {"context_used_pct": 5}
        index["tool_error_ids"]["old"] = ["t1"]
        index["vendor_cost"]["new"] = {"total_cost_usd": 2.0}
        return index

    def test_age_drops_old_records_and_their_session_sidecars(self):
        index = self.make()
        self.assertEqual(cca_agg.prune_index(index, None, STAMP, 30, 1000), (0, 1))
        self.assertEqual(sorted(index["records"]), ["mid", "new"])
        self.assertNotIn("old", index["vendor_cost"])
        self.assertNotIn("old", index["statusline_latest"])
        self.assertNotIn("old", index["tool_error_ids"])
        self.assertIn("new", index["vendor_cost"])

    def test_cap_drops_oldest_first_and_removes_empty_sessions(self):
        index = self.make()
        self.assertEqual(cca_agg.prune_index(index, None, STAMP, 100000, 2), (0, 2))
        self.assertEqual(sorted(index["records"]), ["new"])
        self.assertEqual(sorted(index["records"]["new"]), ["k3", "k4"])

    def test_huge_retention_keeps_records_on_every_platform(self):
        # A cutoff before year 1000 must still compare correctly: glibc strftime
        # does not zero-pad %Y, which used to make "800-..." sort after "2026-...".
        for days in (500000, 10 ** 12, 9 * 10 ** 18, 10 ** 30):
            index = self.make()
            self.assertEqual(cca_agg.prune_index(index, None, STAMP, days, 1000), (0, 0), days)
            self.assertEqual(sorted(index["records"]), ["mid", "new", "old"])

    def test_canonical_timestamps_pad_early_years(self):
        self.assertEqual(cca_agg._canon_ts(datetime.datetime(5, 1, 2, 3, 4, 5)), "0005-01-02T03:04:05Z")
        self.assertEqual(cca_agg._date_of("0099-02-03T00:00:00Z"), "0099-02-03")

    def test_second_prune_is_a_no_op(self):
        index = self.make()
        cca_agg.prune_index(index, None, STAMP, 30, 2)
        self.assertEqual(cca_agg.prune_index(index, None, STAMP, 30, 2), (0, 0))

    def test_vanished_transcript_state_is_dropped_ledger_state_kept(self):
        index = cca_agg.new_index()
        for rel in ("projects/p1/a.jsonl", "projects/p1/b.jsonl", "analytics/statusline.jsonl"):
            cca_agg.record_file_state(index, rel, 5, 5, 1)
            cca_agg.merge_meta(index, {"parse_errors": 1}, file=rel, restart=True)
        keep = {cca_agg.file_key("projects/p1/a.jsonl")}
        self.assertEqual(cca_agg.prune_index(index, keep, STAMP, 30, 1000), (1, 0))
        self.assertEqual(sorted(index["files"]), sorted(
            [cca_agg.file_key("projects/p1/a.jsonl"), "analytics/statusline.jsonl"]))
        self.assertEqual(sorted(index["meta_by_file"]), sorted(index["files"]))

    def test_sidecars_of_sessions_without_records_dropped_when_transcripts_read(self):
        index = self.make()
        index["statusline_latest"]["ghost"] = {"context_used_pct": 1}
        index["vendor_cost"]["ghost"] = {"total_cost_usd": 3.0}
        cca_agg.prune_index(index, set(), STAMP, 100000, 1000)
        self.assertNotIn("ghost", index["statusline_latest"])
        self.assertNotIn("ghost", index["vendor_cost"])
        self.assertIn("old", index["vendor_cost"])  # still has a record

    def test_sidecars_kept_when_transcripts_are_off(self):
        index = self.make()
        index["statusline_latest"]["ghost"] = {"context_used_pct": 1}
        cca_agg.prune_index(index, None, STAMP, 100000, 1000)
        self.assertIn("ghost", index["statusline_latest"])

    def test_fractional_timestamps_order_by_time(self):
        index = cca_agg.new_index()
        cca_agg.merge_records(index, [
            {"session_id": "a", "key": "k1", "ts": "2026-12-01T00:00:00.500000Z", "model": MODEL, "input": 1},
            {"session_id": "b", "key": "k2", "ts": "2026-12-01T00:00:00Z", "model": MODEL, "input": 1},
        ])
        cca_agg.prune_index(index, None, STAMP, 100000, 1)
        self.assertEqual(sorted(index["records"]), ["a"])

    def test_huge_retention_does_not_overflow(self):
        index = self.make()
        self.assertEqual(cca_agg.prune_index(index, None, STAMP, 10 ** 7, 1000), (0, 0))

    def test_none_live_keys_means_do_not_touch_file_state(self):
        index = cca_agg.new_index()
        cca_agg.record_file_state(index, "projects/p1/a.jsonl", 5, 5, 1)
        self.assertEqual(cca_agg.prune_index(index, None, STAMP, 30, 10), (0, 0))
        self.assertEqual(len(index["files"]), 1)


class PruneCliTests(Base):
    def last_log_line(self):
        return (self.adir / "run.log").read_bytes().decode("ascii").splitlines()[-1]

    def test_vanished_transcript_entry_is_pruned_history_kept(self):
        self.build()
        self.go("all")
        gone = "projects/-work-other-app/sC.jsonl"
        self.assertIn(fkey(gone), self.index()["files"])
        (self.cd / gone).unlink()
        self.go("all")
        idx = self.index()
        self.assertNotIn(fkey(gone), idx["files"])
        self.assertNotIn(fkey(gone), idx["meta_by_file"])
        self.assertEqual(self.snap()["totals"]["sessions"], 3)
        self.assertIn("pruned_files=1 pruned_records=0", self.last_log_line())

    def test_ledger_state_survives_pruning(self):
        self.build()
        self.go("all")
        synth.put(self.adir / "statusline.jsonl",
                  synth.make_transcript([synth.status_line("sA", context_used_pct=10)]))
        self.go("all")
        self.go("all")
        self.assertIn("analytics/statusline.jsonl", self.index()["files"])

    def test_full_rebuild_does_not_restore_status_line_of_pruned_session(self):
        self.build({"-work-demo-api": {
            "sOld.jsonl": [rec("sOld", 1, "2026-01-01T10:00:00.000Z")],
            "sNew.jsonl": [rec("sNew", 1, "2026-12-04T10:00:00.000Z")]}})
        with limited(retention_days=30):
            self.go("all")
            synth.put(self.adir / "statusline.jsonl", synth.make_transcript(
                [synth.status_line("sOld", context_used_pct=10)]))
            self.go("all")
            self.assertIn("analytics/statusline.jsonl", self.index()["files"])
            self.assertNotIn("sOld", self.index()["statusline_latest"])
            self.go("all", "--full")
        self.assertNotIn("sOld", self.index()["statusline_latest"])

    def test_transcripts_switched_off_prunes_nothing(self):
        self.build()
        self.go("all")
        before = set(self.index()["files"])
        cfg = self.adir / "config.json"
        data = json.loads(cfg.read_bytes().decode("utf-8"))
        data["sources"]["transcripts"] = False
        synth.put(cfg, json.dumps(data))
        self.go("all")
        self.assertEqual(set(self.index()["files"]), before)

    def test_age_limit_prunes_old_records_and_notes_it(self):
        self.build({"-work-demo-api": {
            "sOld.jsonl": [rec("sOld", 1, "2026-01-01T10:00:00.000Z")],
            "sNew.jsonl": [rec("sNew", 1, "2026-12-04T10:00:00.000Z")]}})
        with limited(retention_days=30):
            code, _, err = self.go("all")
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(self.index()["records"]), ["sNew"])
        self.assertEqual(self.snap()["totals"]["sessions"], 1)
        self.assertTrue(any("pruned" in n for n in self.snap()["notes"]))
        self.assertIn("pruned_records=1", self.last_log_line())
        # the old transcript still exists: neither a rerun nor --full brings it back
        with limited(retention_days=30):
            self.go("all")
            self.assertEqual(sorted(self.index()["records"]), ["sNew"])
            self.go("all", "--full")
        self.assertEqual(sorted(self.index()["records"]), ["sNew"])

    def test_no_note_when_nothing_pruned(self):
        self.build()
        self.go("all")
        self.assertFalse(any("pruned" in n for n in self.snap()["notes"]))
        self.assertIn("pruned_files=0 pruned_records=0", self.last_log_line())

    def test_count_cap_keeps_newest(self):
        self.build()
        with limited(max_index_records=2):
            code, _, err = self.go("all")
        self.assertEqual(code, 0, err)
        idx = self.index()
        self.assertEqual(record_count(idx), 2)
        stamps = sorted(e["ts"] for b in idx["records"].values() for e in b.values())
        self.assertTrue(all(ts >= "2026-12-04" for ts in stamps), stamps)

    def test_old_index_without_new_keys_still_loads(self):
        self.build()
        self.go("all")
        idx = self.index()
        self.assertEqual(idx["version"], 1)
        self.assertEqual(set(idx) - set(cca_agg.new_index()), {"meta_by_file"})
        code, _, err = self.go("all")
        self.assertEqual(code, 0, err)
        self.assertFalse(any("rebuilt" in n for n in self.snap()["notes"]))
        self.assertEqual(self.snap()["totals"]["input_tokens"], 10500)

    def test_index_size_stays_bounded_over_many_runs(self):
        cap, days = 40, 20
        self.build({"-work-demo-api": {}})
        start = datetime.datetime(2026, 1, 1, 8, 0, 0)
        projects = self.cd / "projects" / "-work-demo-api"
        projects.mkdir(parents=True)
        sizes = []
        with limited(max_index_records=cap, retention_days=days):
            for n in range(30):
                stamp = (start + datetime.timedelta(days=2 * n)).strftime("%Y-%m-%dT%H:%M:%SZ")
                if n >= 5:  # transcripts vanish after five runs
                    (projects / ("s%d.jsonl" % (n - 5))).unlink()
                synth.put(projects / ("s%d.jsonl" % n), synth.make_transcript(
                    [rec("s%d" % n, i, stamp) for i in range(10)]))
                code, _, err = self.run_cli("--claude-dir", str(self.cd), "--now", stamp,
                                            "--scope", "all", "--project", PROJ)
                self.assertEqual(code, 0, err)
                idx = self.index()
                self.assertLessEqual(record_count(idx), cap)
                self.assertLessEqual(len(idx["files"]), 5)
                self.assertLessEqual(len(idx["meta_by_file"]), 5)
                sizes.append((self.adir / "index.json").stat().st_size)
        self.assertLessEqual(max(sizes[-10:]), max(sizes[:15]) * 1.2)


if __name__ == "__main__":
    unittest.main()
