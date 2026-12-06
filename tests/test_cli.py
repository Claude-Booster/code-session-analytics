"""End-to-end tests for scripts/cc_analytics_index.py (the CLI). Standard library only.

main() is called in process with stdout and stderr captured. Synthetic trees are
built with tests/synth.py; expected numbers are worked out by hand in the
comments of the fixture builders.
"""

import contextlib
import hashlib
import io
import json
import os
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
sys.path.insert(0, str(SKILL / "scripts"))
sys.path.insert(0, str(HERE))

import cca_agg  # noqa: E402
import cca_io  # noqa: E402
import cca_schema  # noqa: E402
import cc_analytics_index as cli  # noqa: E402
import synth  # noqa: E402

NOW = "2026-12-05T08:00:00Z"
PROJ = "/work/demo-api"
OTHER = "/work/other-app"
MODEL = "claude-sample-1"
CANARY = "CANARY-content-7f3a9c41"
HOME_TOKEN = "hc9d2e7f"
OUT_KEYS = {"ok", "scope", "snapshot", "dashboard", "sessions", "completeness", "notes"}


# ---------------------------------------------------------------- fixtures

def fkey(relpath):
    """Key of a file in index["files"] (hashed folder component when cca_agg offers file_key)."""
    maker = cca_agg.file_key if hasattr(cca_agg, "file_key") else None
    return maker(relpath) if maker else relpath


def basic_projects():
    """Golden tree (list prices: input 3, output 15, cache_read 0.3, cache_creation 3.75 per Mtok).

    demo-api: sA (two days, one subagent file, one tool error), sB (newest).
    other-app: sC.
      sA r1 2026-12-03: in 1000 out 200 cr 5000 cc 1000, tool Read
      sA r2 2026-12-04: in 2000 out 400 cr 10000, tool Edit; a second record of the
         same message id (last usage wins): out 500, tool Bash
      sA subagent x1 2026-12-04: in 500 out 100 (sidechain)
      sB r3 2026-12-04T11: in 3000 out 600
      sC r5 2026-12-05: in 4000 out 800
    """
    a = synth.assistant_rec
    sa = [
        a("sA", "r1", "u1", MODEL, 1000, 200, 5000, 1000, "2026-12-03T10:00:00.000Z",
          PROJ, "feature/demo", tools=[("Read", "tr1")]),
        a("sA", "r2", "u2", MODEL, 2000, 400, 10000, 0, "2026-12-04T09:00:00.000Z",
          PROJ, "feature/demo", tools=[("Edit", "te1")]),
        a("sA", "r2", "u3", MODEL, 2000, 500, 10000, 0, "2026-12-04T09:00:01.000Z",
          PROJ, "feature/demo", tools=[("Bash", "tb1")]),
        synth.user_rec("sA", "u4", tool_error_ids=["tb1"]),
    ]
    sb = [a("sB", "r3", "u5", MODEL, 3000, 600, 0, 0, "2026-12-04T11:00:00.000Z", PROJ, "main")]
    sub = [a("sA", "r4", "u6", MODEL, 500, 100, 0, 0, "2026-12-04T09:30:00.000Z",
             PROJ, "feature/demo", sidechain=True)]
    sc = [a("sC", "r5", "u7", MODEL, 4000, 800, 0, 0, "2026-12-05T01:00:00.000Z", OTHER, "main")]
    return {
        "-work-demo-api": {"sA.jsonl": sa, "sB.jsonl": sb, "sA/subagents/agent-x1.jsonl": sub},
        "-work-other-app": {"sC.jsonl": sc},
    }


GOLDEN = {
    "project": {"sessions": 2, "input_tokens": 6500, "output_tokens": 1400,
                "cache_read_tokens": 15000, "cache_creation_tokens": 1000,
                "cache_hit_ratio": 0.70, "estimated_cost_usd": 0.05, "tool_calls": 3,
                "subagent_runs": 1, "errors": 1},
    "all": {"sessions": 3, "input_tokens": 10500, "output_tokens": 2200,
            "cache_read_tokens": 15000, "cache_creation_tokens": 1000,
            "cache_hit_ratio": 0.59, "estimated_cost_usd": 0.07, "tool_calls": 3,
            "subagent_runs": 1, "errors": 1},
    "current": {"sessions": 1, "input_tokens": 3000, "output_tokens": 600,
                "cache_read_tokens": 0, "cache_creation_tokens": 0,
                "cache_hit_ratio": 0.0, "estimated_cost_usd": 0.02, "tool_calls": 0,
                "subagent_runs": 0, "errors": 0},
}


def anomaly_projects():
    """Six sessions; sBig is far above the others (cost and low cache ratio)."""
    a = synth.assistant_rec
    files = {}
    for n in range(5):
        sid = "sSmall%d" % n
        files[sid + ".jsonl"] = [a(sid, "q%d" % n, "v%d" % n, MODEL, 1000, 100, 4000, 0,
                                   "2026-12-04T10:00:00.000Z", PROJ, "main")]
    files["sBig.jsonl"] = [a("sBig", "qb", "vb", MODEL, 1000000, 50000, 0, 0,
                             "2026-12-04T12:00:00.000Z", PROJ, "main")]
    return {"-work-demo-api": files}


def canary_projects():
    a = synth.assistant_rec
    win_cwd = "C:\\Users\\" + HOME_TOKEN + "\\proj"
    posix_cwd = "/home/" + HOME_TOKEN + "/proj"
    secrets = synth.secret_looking()
    out = {}
    for sid, cwd in (("s1", win_cwd), ("s2", posix_cwd)):
        rec = a(sid, "m1" + sid, "w1" + sid, MODEL, 100, 50, 10, 5, "2026-12-04T10:00:00.000Z",
                cwd, "feature/demo", tools=[("Bash", "t1" + sid)])
        rec["message"]["content"][0]["text"] = CANARY
        rec["message"]["content"].insert(0, {"type": "thinking", "thinking": CANARY, "signature": "x"})
        for block in rec["message"]["content"]:
            if block.get("type") == "tool_use":
                block["input"] = {"command": CANARY + secrets[0]}
        user = {"type": "user", "sessionId": sid, "uuid": "x1" + sid, "cwd": cwd,
                "message": {"role": "user", "content": [
                    {"type": "text", "text": CANARY + secrets[1]},
                    {"type": "tool_result", "tool_use_id": "t1" + sid,
                     "content": CANARY + secrets[2], "is_error": True}]}}
        attach = {"type": "attachment", "sessionId": sid, "attachment": {"content": CANARY}}
        summary = {"type": "summary", "summary": CANARY, "leafUuid": "z"}
        system = {"type": "system", "subtype": "error", "content": CANARY,
                  "error": {"message": CANARY}, "sessionId": sid}
        title = {"type": "ai-title", "sessionId": sid, "aiTitle": CANARY}
        api_error = a(sid, "m2" + sid, "w2" + sid, "<synthetic>", 0, 0, 0, 0,
                      "2026-12-04T10:01:00.000Z", cwd, "feature/demo")
        api_error["isApiErrorMessage"] = True
        api_error["message"]["content"][0]["text"] = CANARY
        out[sid + ".jsonl"] = [rec, user, attach, summary, system, title, api_error]
    return {"C--Users-" + HOME_TOKEN + "-demo-api": out}


def empty_projects():
    return {}


TREES = {"basic": basic_projects, "anomaly": anomaly_projects,
         "canary": canary_projects, "empty": empty_projects}


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tmp = Path(self._td.name).resolve()
        self.cd = None

    def build(self, projects=None):
        self.cd = synth.write_claude_dir(self.tmp, basic_projects() if projects is None else projects)
        return self.cd

    @property
    def adir(self):
        return self.cd / "analytics"

    def run_cli(self, *argv, cwd=None):
        out, err = io.StringIO(), io.StringIO()
        old = os.getcwd()
        try:
            if cwd is not None:
                os.chdir(str(cwd))
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main(list(argv))
        finally:
            os.chdir(old)
        return code, out.getvalue(), err.getvalue()

    def args(self, scope="project", *extra, project=PROJ):
        base = ["--claude-dir", str(self.cd), "--now", NOW, "--scope", scope]
        if project is not None:
            base += ["--project", project]
        return base + list(extra)

    def go(self, scope="project", *extra, project=PROJ, cwd=None):
        return self.run_cli(*self.args(scope, *extra, project=project), cwd=cwd)

    def snap(self):
        return json.loads((self.adir / "analytics_snapshot.json").read_bytes().decode("utf-8"))

    def index(self):
        return json.loads((self.adir / "index.json").read_bytes().decode("utf-8"))

    def tree_hashes(self, skip_analytics=True):
        out = {}
        for path in sorted(self.cd.rglob("*")):
            rel = path.relative_to(self.cd).as_posix()
            if skip_analytics and rel.split("/")[0] == "analytics":
                continue
            out[rel] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "dir"
        return out


# ---------------------------------------------------------------- golden

class GoldenTests(Base):
    def check_totals(self, snap, scope):
        totals = snap["totals"]
        for key, want in GOLDEN[scope].items():
            self.assertEqual(totals[key], want, "%s %s" % (scope, key))

    def test_three_scopes_golden(self):
        self.build()
        for scope in ("project", "all", "current"):
            code, out, err = self.go(scope)
            self.assertEqual(code, 0, err)
            self.assertEqual(err, "")
            snap = self.snap()
            self.assertEqual(snap["scope"], scope)
            self.assertEqual(cca_schema.validate_snapshot(snap), [])
            self.check_totals(snap, scope)
            self.assertEqual(snap["generated_at"], NOW)

    def test_stdout_is_one_json_line_without_paths(self):
        self.build()
        code, out, err = self.go("project")
        self.assertEqual(code, 0)
        self.assertEqual(out.count("\n"), 1)
        obj = json.loads(out)
        self.assertEqual(set(obj), OUT_KEYS)
        self.assertIs(obj["ok"], True)
        self.assertEqual(obj["scope"], "project")
        self.assertEqual(obj["snapshot"], "analytics_snapshot.json")
        self.assertEqual(obj["dashboard"], "dashboard.html")
        self.assertEqual(obj["sessions"], 2)
        self.assertEqual(obj["completeness"], "complete")
        self.assertEqual(obj["notes"], len(self.snap()["notes"]))
        self.assertNotIn(str(self.tmp), out)
        self.assertNotIn(str(self.tmp), err)

    def test_series_rows_for_project(self):
        self.build()
        self.go("project")
        rows = [(r["date"], r["input_tokens"], r["output_tokens"], r["cache_read_tokens"],
                 r["cache_creation_tokens"], r["sessions"], r["estimated_cost_usd"])
                for r in self.snap()["series"]]
        self.assertEqual(rows, [("2026-12-03", 1000, 200, 5000, 1000, 1, 0.01),
                                ("2026-12-04", 5500, 1200, 10000, 0, 2, 0.04)])
        self.assertEqual(self.snap()["tool_counts"], {"Bash": 1, "Edit": 1, "Read": 1})

    def test_all_scope_series_has_three_rows(self):
        self.build()
        self.go("all")
        self.assertEqual([r["date"] for r in self.snap()["series"]],
                         ["2026-12-03", "2026-12-04", "2026-12-05"])

    def test_current_scope_block(self):
        self.build()
        self.go("current")
        cur = self.snap()["current_session"]
        self.assertEqual(cur["session_id"], "sB")
        self.assertEqual(cur["branch"], "main")
        self.assertEqual(cur["project_label"], "demo-api")
        self.assertEqual(cur["started_at"], "2026-12-04T11:00:00Z")
        self.assertIsNone(cur["context_used_pct"])

    def test_current_block_null_for_project_scope(self):
        self.build()
        self.go("project")
        self.assertIsNone(self.snap()["current_session"])

    def test_dashboard_has_all_three_scopes(self):
        self.build()
        self.go("project")
        text = (self.adir / "dashboard.html").read_bytes().decode("utf-8")
        for scope in ("current", "project", "all"):
            self.assertIn('id="scope-%s"' % scope, text)

    def test_model_and_date_filters(self):
        self.build()
        self.go("all", "--date-from", "2026-12-04", "--date-to", "2026-12-04")
        self.assertEqual(self.snap()["totals"]["input_tokens"], 5500 + 0)
        self.go("all", "--model", "no-such-model")
        self.assertEqual(self.snap()["totals"]["sessions"], 0)
        self.go("all", "--model", MODEL)
        self.assertEqual(self.snap()["totals"]["sessions"], 3)

    def test_windows_cwd_matches_case_insensitive_project(self):
        a = synth.assistant_rec
        self.build({"-c-work": {"w.jsonl": [a("sW", "rw", "uw", MODEL, 10, 5, 0, 0,
                                              "2026-12-04T10:00:00Z", "C:\\Work\\Demo-Api", "main")]}})
        code, out, err = self.go("project", project="c:/work/demo-api/")
        self.assertEqual(code, 0)
        self.assertEqual(self.snap()["totals"]["sessions"], 1)

    def test_format_selects_outputs(self):
        self.build()
        code, out, _ = self.go("project", "--format", "json")
        self.assertEqual(code, 0)
        self.assertTrue((self.adir / "analytics_snapshot.json").exists())
        self.assertFalse((self.adir / "dashboard.html").exists())
        self.assertIsNone(json.loads(out)["dashboard"])
        (self.adir / "analytics_snapshot.json").unlink()
        code, out, _ = self.go("project", "--format", "html")
        self.assertEqual(code, 0)
        self.assertTrue((self.adir / "dashboard.html").exists())
        self.assertFalse((self.adir / "analytics_snapshot.json").exists())
        self.assertIsNone(json.loads(out)["snapshot"])

    def test_project_defaults_to_working_directory_only_as_fallback(self):
        self.build()
        with mock.patch.object(Path, "cwd", return_value=Path(PROJ)):
            code, out, err = self.run_cli("--claude-dir", str(self.cd), "--now", NOW)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.snap()["scope"], "project")
        self.assertEqual(self.snap()["totals"]["sessions"], 2)

    def test_run_from_other_working_directory(self):
        self.build()
        other = self.tmp / "elsewhere"
        other.mkdir()
        code, _, err = self.go("project", cwd=other)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.snap()["totals"]["sessions"], 2)
        self.assertEqual(list(other.iterdir()), [])

    def test_default_home_folder_used_when_no_claude_dir(self):
        self.build()
        with mock.patch.object(Path, "home", return_value=self.tmp):
            code, out, err = self.run_cli("--now", NOW, "--scope", "all")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["sessions"], 3)


# ---------------------------------------------------------------- idempotent / incremental

class IncrementalTests(Base):
    def outputs(self):
        return {n: (self.adir / n).read_bytes() for n in
                ("index.json", "analytics_snapshot.json", "dashboard.html")}

    def test_rerun_is_byte_equal_with_now(self):
        self.build()
        first = self.go("project")
        out1 = self.outputs()
        second = self.go("project")
        self.assertEqual(first, second)
        self.assertEqual(out1, self.outputs())

    def test_rerun_reads_nothing_new(self):
        self.build()
        self.go("all")
        calls = []
        real = cca_io.read_jsonl

        def spy(path, start, *rest, **kw):
            calls.append((Path(path).name, start))
            return real(path, start, *rest, **kw)

        with mock.patch.object(cca_io, "read_jsonl", side_effect=spy):
            self.go("all")
        for name, start in calls:
            self.assertGreater(start, 0, name)

    def append(self, rel, records):
        path = self.cd / "projects" / rel
        synth.put(path, path.read_bytes() + synth.make_transcript(records))

    def test_incremental_counts_only_new_lines(self):
        self.build()
        self.go("all")
        before = self.index()
        self.append("-work-demo-api/sB.jsonl", [synth.assistant_rec(
            "sB", "r6", "u9", MODEL, 100, 50, 0, 0, "2026-12-06T01:00:00Z", PROJ, "main")])
        calls = []
        real = cca_io.read_jsonl

        def spy(path, start, *rest, **kw):
            calls.append((Path(path).name, start))
            return real(path, start, *rest, **kw)

        with mock.patch.object(cca_io, "read_jsonl", side_effect=spy):
            self.go("all")
        totals = self.snap()["totals"]
        self.assertEqual(totals["input_tokens"], 10600)
        self.assertEqual(totals["output_tokens"], 2250)
        self.assertEqual(totals["sessions"], 3)
        starts = dict(calls)
        self.assertEqual(starts["sB.jsonl"], before["files"][fkey("projects/-work-demo-api/sB.jsonl")]["offset"])
        self.assertEqual(len(self.index()["records"]["sB"]), 2)

    def test_partial_line_waits_for_newline(self):
        self.build()
        self.go("all")
        line = json.dumps(synth.assistant_rec("sB", "r7", "u10", MODEL, 100, 50, 0, 0,
                                              "2026-12-06T01:00:00Z", PROJ, "main"),
                          separators=(",", ":")).encode("utf-8")
        path = self.cd / "projects" / "-work-demo-api" / "sB.jsonl"
        base = path.read_bytes()
        synth.put(path, base + line[:40])
        self.go("all")
        self.assertEqual(self.snap()["totals"]["input_tokens"], 10500)
        synth.put(path, base + line + b"\n")
        self.go("all")
        self.assertEqual(self.snap()["totals"]["input_tokens"], 10600)
        self.go("all")
        self.assertEqual(self.snap()["totals"]["input_tokens"], 10600)

    def test_message_split_across_runs_stays_idempotent(self):
        self.build()
        self.go("all")
        self.append("-work-demo-api/sA.jsonl", [synth.assistant_rec(
            "sA", "r2", "u30", MODEL, 2000, 500, 10000, 0, "2026-12-04T09:00:02Z", PROJ,
            "feature/demo", tools=[("Grep", "tg1")])])
        self.go("all")
        totals = self.snap()["totals"]
        self.assertEqual(totals["input_tokens"], 10500)
        self.assertEqual(totals["tool_calls"], 4)

    def test_full_equals_incremental_without_deletions(self):
        self.build()
        self.go("all")
        self.append("-work-demo-api/sB.jsonl", [synth.assistant_rec(
            "sB", "r6", "u9", MODEL, 100, 50, 0, 0, "2026-12-06T01:00:00Z", PROJ, "main")])
        self.go("all")
        inc = self.outputs()
        code, _, err = self.go("all", "--full")
        self.assertEqual(code, 0, err)
        self.assertEqual(inc, self.outputs())

    def test_deleted_transcript_keeps_history_until_full(self):
        self.build()
        self.go("all")
        (self.cd / "projects" / "-work-other-app" / "sC.jsonl").unlink()
        self.go("all")
        self.assertEqual(self.snap()["totals"]["sessions"], 3)
        self.go("all", "--full")
        self.assertEqual(self.snap()["totals"]["sessions"], 2)
        self.assertEqual(self.snap()["totals"]["input_tokens"], 6500)

    def test_rotation_size_below_offset_restarts(self):
        a = synth.assistant_rec
        old = [a("sB", "r3", "u5", MODEL, 3000, 600, 0, 0, "2026-12-04T11:00:00Z", PROJ, "main"),
               a("sB", "r8", "u8", MODEL, 10, 5, 0, 0, "2026-12-04T12:00:00Z", PROJ, "main")]
        self.build({"-work-demo-api": {"sB.jsonl": old}})
        self.go("all")
        path = self.cd / "projects" / "-work-demo-api" / "sB.jsonl"
        new = synth.make_transcript([a("sB", "r3", "u5", MODEL, 3000, 700, 0, 0,
                                       "2026-12-04T11:00:00Z", PROJ, "main")])
        self.assertLess(len(new), path.stat().st_size)
        synth.put(path, new)
        calls = []
        real = cca_io.read_jsonl

        def spy(p, start, *rest, **kw):
            calls.append(start)
            return real(p, start, *rest, **kw)

        with mock.patch.object(cca_io, "read_jsonl", side_effect=spy):
            self.go("all")
        self.assertEqual(calls[0], 0)
        self.assertEqual(self.snap()["totals"]["output_tokens"], 705)
        last = (self.adir / "run.log").read_bytes().decode("ascii").splitlines()[-1]
        self.assertIn(" restarted=1 ", last)
        self.go("all")
        last = (self.adir / "run.log").read_bytes().decode("ascii").splitlines()[-1]
        self.assertIn(" restarted=0 ", last)

    def test_rotation_same_size_new_mtime_restarts(self):
        a = synth.assistant_rec
        rec = a("sB", "r3", "u5", MODEL, 3000, 600, 0, 0, "2026-12-04T11:00:00Z", PROJ, "main")
        self.build({"-work-demo-api": {"sB.jsonl": [rec]}})
        self.go("all")
        path = self.cd / "projects" / "-work-demo-api" / "sB.jsonl"
        before = path.stat()
        rec2 = a("sB", "r3", "u5", MODEL, 3000, 601, 0, 0, "2026-12-04T11:00:00Z", PROJ, "main")
        data = synth.make_transcript([rec2])
        self.assertEqual(len(data), before.st_size)
        synth.put(path, data)
        os.utime(str(path), ns=(before.st_atime_ns, before.st_mtime_ns + 5000000000))
        self.go("all")
        self.assertEqual(self.snap()["totals"]["output_tokens"], 601)

    def test_two_runs_interleaved_leave_valid_index(self):
        self.build()
        state = {"nested": False}
        real = cca_agg.merge_records

        def interleave(index, recs):
            if not state["nested"]:
                state["nested"] = True
                code, _, _ = self.go("all")
                self.assertEqual(code, 0)
            return real(index, recs)

        with mock.patch.object(cca_agg, "merge_records", side_effect=interleave):
            code, _, err = self.go("all")
        self.assertEqual(code, 0, err)
        idx = self.index()
        self.assertEqual(idx["version"], 1)
        self.assertEqual(cca_schema.validate_snapshot(self.snap()), [])
        self.assertEqual(self.snap()["totals"]["sessions"], 3)
        self.go("all")
        self.assertEqual(self.snap()["totals"]["input_tokens"], 10500)

    def test_two_threads_leave_valid_index(self):
        self.build()
        self.go("all")
        args = cli._build_parser().parse_args(self.args("all"))
        failures = []

        done = []

        def work():
            for _ in range(3):
                try:
                    cli._run(args)
                    done.append(1)
                except OSError:
                    pass  # a replace refused while the other thread reads is acceptable
                except Exception as exc:  # anything else is a real failure
                    failures.append(type(exc).__name__)

        with mock.patch.object(cli, "_say"):
            threads = [threading.Thread(target=work) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(failures, [])
        self.assertGreaterEqual(len(done), 1)
        idx = self.index()
        self.assertTrue(cli._index_ok(idx))
        self.assertEqual(cca_schema.validate_snapshot(self.snap()), [])
        code, _, err = self.go("all")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.snap()["totals"]["input_tokens"], 10500)

    def test_empty_file_is_not_counted_as_restart(self):
        self.build()
        synth.put(self.cd / "projects" / "-work-demo-api" / "empty.jsonl", b"")
        self.go("all")
        self.go("all")
        last = (self.adir / "run.log").read_bytes().decode("ascii").splitlines()[-1]
        self.assertIn(" restarted=0 ", last)
        self.go("all", "--full")
        last = (self.adir / "run.log").read_bytes().decode("ascii").splitlines()[-1]
        self.assertIn(" restarted=0 ", last)

    def test_two_runs_back_to_back(self):
        self.build()
        self.go("project")
        self.go("all")
        self.assertEqual(self.snap()["totals"]["sessions"], 3)
        self.assertEqual(self.index()["version"], 1)


# ---------------------------------------------------------------- ledgers

class LedgerTests(Base):
    def put(self, name, lines):
        (self.adir).mkdir(exist_ok=True)
        synth.put((self.adir / name), synth.make_transcript(lines))

    def add(self, name, lines):
        path = self.adir / name
        synth.put(path, path.read_bytes() + synth.make_transcript(lines))

    def test_statusline_cumulative_latest_wins(self):
        self.build()
        self.put("statusline.jsonl", [
            synth.status_line("sB", 10, 200000, 0.5, 5, 1),
            synth.status_line("sB", 42.5, 200000, 0.9, 12, 3)])
        self.go("current")
        snap = self.snap()
        self.assertEqual(snap["current_session"]["context_used_pct"], 42.5)
        self.assertEqual(snap["current_session"]["context_window_size"], 200000)
        self.assertEqual(snap["vendor_reported"]["cost_usd"], 0.9)
        self.assertEqual(snap["vendor_reported"]["lines_added"], 12)
        self.assertTrue(snap["source_provenance"]["status_line"])
        self.add("statusline.jsonl", [synth.status_line("sB", 55, 200000, 1.1, 20, 3)])
        self.go("current")
        self.assertEqual(self.snap()["current_session"]["context_used_pct"], 55)
        self.assertEqual(self.snap()["vendor_reported"]["cost_usd"], 1.1)

    def test_hook_counts_are_separate_and_incremental(self):
        self.build()
        self.put("hooks.jsonl", [synth.hook_line("sB", "PostToolUse", "Read")] * 3
                 + [synth.hook_line("sB", "PostToolUse", "Edit")])
        self.go("all")
        snap = self.snap()
        self.assertEqual(snap["hook_tool_counts"], {"Edit": 1, "Read": 3})
        self.assertEqual(snap["totals"]["tool_calls"], 3)
        self.assertTrue(snap["source_provenance"]["hooks"])
        self.add("hooks.jsonl", [synth.hook_line("sB", "PostToolUse", "Read")])
        self.go("all")
        self.assertEqual(self.snap()["hook_tool_counts"]["Read"], 4)
        self.go("all")
        self.assertEqual(self.snap()["hook_tool_counts"]["Read"], 4)
        self.assertEqual(self.snap()["totals"]["tool_calls"], 3)

    def test_ledgers_are_never_modified(self):
        self.build()
        self.put("statusline.jsonl", [synth.status_line("sB", 10, 1000, 0.1)])
        self.put("hooks.jsonl", [synth.hook_line("sB", "PostToolUse", "Read")])
        before = {n: (self.adir / n).read_bytes() for n in ("statusline.jsonl", "hooks.jsonl")}
        self.go("all")
        self.go("all", "--full")
        for name, data in before.items():
            self.assertEqual((self.adir / name).read_bytes(), data)

    def test_missing_ledgers_mean_false_provenance(self):
        self.build()
        self.go("all")
        prov = self.snap()["source_provenance"]
        self.assertFalse(prov["status_line"])
        self.assertFalse(prov["hooks"])
        self.assertTrue(prov["transcript"])


# ---------------------------------------------------------------- empty states and flags

class EmptyAndFlagTests(Base):
    def test_no_projects_folder_is_an_empty_state(self):
        self.build({})
        code, out, err = self.go("all")
        self.assertEqual(code, 0, err)
        snap = self.snap()
        self.assertEqual(snap["totals"]["sessions"], 0)
        self.assertEqual(snap["series"], [])
        self.assertIsNone(snap["current_session"])
        self.assertEqual(cca_schema.validate_snapshot(snap), [])
        self.assertEqual(json.loads(out)["sessions"], 0)
        self.assertTrue((self.adir / "dashboard.html").exists())

    def test_empty_projects_folder(self):
        self.build({"-work-demo-api": {}})
        (self.cd / "projects" / "-work-demo-api").mkdir(parents=True, exist_ok=True)
        code, out, err = self.go("project")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.snap()["totals"]["sessions"], 0)

    def test_missing_default_home_exits_0_and_writes_nothing(self):
        home = self.tmp / "nohome"
        home.mkdir()
        before = sorted(p.name for p in home.rglob("*"))
        with mock.patch.object(Path, "home", return_value=home):
            code, out, err = self.run_cli("--now", NOW, "--scope", "all", cwd=self.tmp)
        self.assertEqual(code, 0, err)
        obj = json.loads(out)
        self.assertIs(obj["ok"], True)
        self.assertEqual(obj["sessions"], 0)
        self.assertIsNone(obj["snapshot"])
        self.assertIsNone(obj["dashboard"])
        self.assertEqual(out.count("\n"), 1)
        self.assertNotIn(str(self.tmp), out)
        self.assertEqual(sorted(p.name for p in home.rglob("*")), before)
        self.assertFalse((home / ".claude").exists())

    def test_explicit_missing_claude_dir_exits_2(self):
        code, out, err = self.run_cli("--claude-dir", str(self.tmp / "missing"), "--now", NOW)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertNotIn(str(self.tmp), err)
        self.assertFalse((self.tmp / "missing").exists())

    def test_claude_dir_that_is_a_file_exits_2(self):
        f = self.tmp / "afile"
        synth.put(f, b"x")
        code, _, _ = self.run_cli("--claude-dir", str(f), "--now", NOW)
        self.assertEqual(code, 2)

    def test_bad_flags_exit_2(self):
        self.build()
        bad = [
            ["--bogus"], ["--scope", "everything"], ["--format", "xml"],
            ["--date-from", "2026-13-45"], ["--date-from", "yesterday"],
            ["--date-from", "2026-12-05", "--date-to", "2026-12-01"],
            ["--now", "not-a-time"], ["--project", ""], ["--scope"],
            ["--session", "a\x00b"], ["positional"],
        ]
        for extra in bad:
            code, out, err = self.run_cli("--claude-dir", str(self.cd), *extra)
            self.assertEqual(code, 2, extra)
            self.assertEqual(out, "", extra)
            self.assertNotIn(str(self.tmp), err)
        self.assertFalse((self.adir / "index.json").exists())

    def test_exit_codes_are_only_0_2_3(self):
        self.build()
        for argv in (self.args("all"), ["--bogus"], ["--self-test"]):
            code, _, _ = self.run_cli(*argv)
            self.assertIn(code, (0, 2, 3))

    def test_unknown_session_gives_null_block(self):
        self.build()
        code, out, err = self.go("current", "--session", "nope")
        self.assertEqual(code, 0, err)
        snap = self.snap()
        self.assertIsNone(snap["current_session"])
        self.assertEqual(snap["totals"]["sessions"], 0)

    def test_current_with_no_match_gives_null_block(self):
        self.build()
        code, _, err = self.go("current", project="/work/nothing-here")
        self.assertEqual(code, 0, err)
        self.assertIsNone(self.snap()["current_session"])
        self.assertEqual(self.snap()["totals"]["sessions"], 0)

    def test_session_flag_fills_current_block_in_project_scope(self):
        self.build()
        self.go("project", "--session", "sB")
        snap = self.snap()
        self.assertEqual(snap["current_session"]["session_id"], "sB")
        self.assertEqual(snap["totals"]["sessions"], 1)

    def test_self_test_is_a_no_write_check(self):
        self.build()
        before = self.tree_hashes(skip_analytics=False)
        code, out, err = self.run_cli("--self-test", "--claude-dir", str(self.cd))
        self.assertEqual(code, 0, err)
        self.assertEqual(out.count("\n"), 1)
        obj = json.loads(out)
        self.assertIs(obj["ok"], True)
        self.assertIs(obj["self_test"], True)
        self.assertEqual(before, self.tree_hashes(skip_analytics=False))
        self.assertFalse(self.adir.exists())

    def test_self_test_fails_with_3_when_data_is_broken(self):
        with mock.patch.object(cca_agg, "load_prices", side_effect=ValueError("bad")):
            code, out, err = self.run_cli("--self-test")
        self.assertEqual(code, 3)
        self.assertNotIn("Traceback", err)

    def test_working_directory_is_untouched(self):
        self.build()
        empty = self.tmp / "emptycwd"
        empty.mkdir()
        code, _, err = self.go("all", cwd=empty)
        self.assertEqual(code, 0, err)
        self.assertEqual(list(empty.iterdir()), [])

    def test_script_entry_point_exit_code(self):
        # The entry guard must hand main()'s return value to sys.exit (checked on the syntax
        # tree, so the script is not executed a second time).
        import ast
        source = (SKILL / "scripts" / "cc_analytics_index.py").read_text(encoding="ascii")
        guard = [n for n in ast.parse(source).body if isinstance(n, ast.If)
                 and isinstance(n.test, ast.Compare) and isinstance(n.test.left, ast.Name)
                 and n.test.left.id == "__name__"]
        self.assertEqual(len(guard), 1)
        call = guard[0].body[0].value
        self.assertEqual(ast.unparse(call.func), "sys.exit")
        self.assertEqual(ast.unparse(call.args[0]), "main()")
        self.build()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(self.args("all"))
        self.assertEqual(code, 0)
        self.assertIs(json.loads(out.getvalue())["ok"], True)

    def test_help_exits_zero_without_path(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["--help"])
        self.assertEqual(code, 0)
        self.assertNotIn(str(SKILL), out.getvalue())


# ---------------------------------------------------------------- config

class ConfigTests(Base):
    def write_config(self, data):
        self.adir.mkdir(exist_ok=True)
        raw = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
        synth.put((self.adir / "config.json"), raw)

    def test_first_run_creates_config_with_d6_keys(self):
        self.build()
        self.go("project")
        cfg = json.loads((self.adir / "config.json").read_bytes().decode("utf-8"))
        self.assertEqual(set(cfg), {"sources", "store", "refresh", "privacy", "ui"})
        self.assertIs(cfg["privacy"]["store_content"], False)
        self.assertIs(cfg["privacy"]["redact_project_names"], False)
        self.assertEqual(cfg["store"]["backend"], "json")
        self.assertIs(cfg["refresh"]["manual_only"], True)
        self.assertIs(cfg["refresh"]["auto_refresh_enabled"], False)
        self.assertEqual(cfg["ui"]["default_scope"], "project")

    def test_existing_config_is_not_overwritten(self):
        self.build()
        self.write_config({"ui": {"default_scope": "all"}, "extra": 1})
        before = (self.adir / "config.json").read_bytes()
        self.go("project")
        self.assertEqual((self.adir / "config.json").read_bytes(), before)

    def test_store_content_true_fails_closed(self):
        self.build()
        self.write_config({"privacy": {"store_content": True}})
        code, out, err = self.go("project")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("store_content", err)
        self.assertNotIn(str(self.tmp), err)
        self.assertEqual(sorted(p.name for p in self.adir.iterdir()), ["config.json"])

    def test_unknown_keys_ignored_and_default_scope_used(self):
        self.build()
        self.write_config({"foo": 1, "ui": {"default_scope": "all", "zzz": 2}})
        code, out, err = self.run_cli("--claude-dir", str(self.cd), "--now", NOW,
                                      "--project", PROJ)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.snap()["scope"], "all")
        self.assertEqual(self.snap()["totals"]["sessions"], 3)

    def test_scope_flag_beats_config_default(self):
        self.build()
        self.write_config({"ui": {"default_scope": "all"}})
        self.go("project")
        self.assertEqual(self.snap()["scope"], "project")

    def test_invalid_default_scope_falls_back(self):
        self.build()
        self.write_config({"ui": {"default_scope": "bogus"}})
        code, _, err = self.run_cli("--claude-dir", str(self.cd), "--now", NOW, "--project", PROJ)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.snap()["scope"], "project")
        self.assertTrue(any("config" in n for n in self.snap()["notes"]))

    def test_corrupt_config_uses_defaults_with_note(self):
        self.build()
        self.write_config(b"{{{ not json")
        code, _, err = self.go("project")
        self.assertEqual(code, 0, err)
        self.assertTrue(any("config" in n for n in self.snap()["notes"]))
        self.assertEqual((self.adir / "config.json").read_bytes(), b"{{{ not json")

    def test_wrong_typed_config_values_fall_back(self):
        self.build()
        for bad in ([1, 2], {"ui": "x"}, {"privacy": {"redact_project_names": "yes"}},
                    {"privacy": {"store_content": "true"}}, {"sources": 5},
                    {"refresh": {"auto_refresh_enabled": True}}, {"store": {"backend": "sqlite"}}):
            self.write_config(bad)
            code, _, err = self.go("project")
            self.assertEqual(code, 0, (bad, err))
            snap = self.snap()
            self.assertTrue(any("config" in n for n in snap["notes"]), bad)
            self.assertEqual(snap["series"][0]["project_label"], "demo-api", bad)

    def test_symlinked_config_is_ignored(self):
        self.build()
        self.adir.mkdir()
        target = self.tmp / "real-config.json"
        synth.put(target, json.dumps({"ui": {"default_scope": "all"}}).encode("utf-8"))
        try:
            os.symlink(str(target), str(self.adir / "config.json"))
        except (OSError, NotImplementedError, AttributeError) as exc:
            self.skipTest("this platform cannot create a symlink here: %s" % type(exc).__name__)
        code, _, err = self.run_cli("--claude-dir", str(self.cd), "--now", NOW, "--project", PROJ)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.snap()["scope"], "project")
        self.assertTrue(any("config" in n for n in self.snap()["notes"]))

    def test_redact_project_names(self):
        self.build()
        self.write_config({"privacy": {"redact_project_names": True}})
        self.go("project")
        text = (self.adir / "analytics_snapshot.json").read_bytes().decode("utf-8")
        self.assertNotIn("demo-api", text)
        self.assertIn("project-", text)
        self.assertNotIn("demo-api", (self.adir / "dashboard.html").read_bytes().decode("utf-8"))

    def test_sources_can_be_switched_off(self):
        self.build()
        self.write_config({"sources": {"transcripts": False}})
        self.go("all")
        self.assertEqual(self.snap()["totals"]["sessions"], 0)


# ---------------------------------------------------------------- index file

class IndexTests(Base):
    def put_index(self, raw):
        self.adir.mkdir(exist_ok=True)
        synth.put((self.adir / "index.json"), raw)

    def check_rebuilt(self):
        code, out, err = self.go("all")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.snap()["totals"]["sessions"], 3)
        self.assertEqual(self.snap()["totals"]["input_tokens"], 10500)
        self.assertTrue(any("index" in n for n in self.snap()["notes"]))
        self.assertEqual(self.index()["version"], 1)

    def test_corrupt_index_rebuilds(self):
        self.build()
        self.put_index(b"{ this is not json")
        self.check_rebuilt()

    def test_binary_index_rebuilds(self):
        self.build()
        self.put_index(bytes(range(256)) * 4)
        self.check_rebuilt()

    def test_wrong_version_rebuilds(self):
        self.build()
        self.put_index(json.dumps(dict(cca_agg.new_index(), version=2)).encode("utf-8"))
        self.check_rebuilt()

    def test_wrong_shape_rebuilds(self):
        self.build()
        for raw in (b"[]", b'{"version":1,"records":[]}', b'{"version":1,"files":{"x":5}}',
                    b'{"version":1,"records":{"s":{"k":{"input":"many"}}}}'):
            self.put_index(raw)
            self.check_rebuilt()

    def test_deep_shape_problems_rebuild(self):
        self.build()
        good_meta = {"unknown_types": {}, "parse_errors": 0, "hook_tool_counts": {}, "adapter": None}
        cases = {
            "meta value not dict": ("meta_by_file", {"k": 5}),
            "meta unknown_types wrong": ("meta_by_file", {"k": dict(good_meta, unknown_types={"a": "x"})}),
            "meta unknown_types not dict": ("meta_by_file", {"k": dict(good_meta, unknown_types=[])}),
            "meta parse_errors bool": ("meta_by_file", {"k": dict(good_meta, parse_errors=True)}),
            "meta parse_errors str": ("meta_by_file", {"k": dict(good_meta, parse_errors="1")}),
            "meta hook counts list": ("meta_by_file", {"k": dict(good_meta, hook_tool_counts=[])}),
            "meta adapter unknown name": ("meta_by_file", {"k": dict(good_meta, adapter="weird")}),
            "meta missing key": ("meta_by_file", {"k": {"parse_errors": 0}}),
            "error ids not list": ("tool_error_ids", {"sA": "x"}),
            "error ids not str": ("tool_error_ids", {"sA": [1]}),
            "vendor cost not dict": ("vendor_cost", {"sA": 5}),
            "statusline not dict": ("statusline_latest", {"sA": []}),
        }
        for label, (key, value) in cases.items():
            with self.subTest(case=label):
                self.go("all")
                idx = self.index()
                idx[key] = value
                self.put_index(json.dumps(idx).encode("ascii"))
                self.check_rebuilt()
        for adapter in (None, "cc-2.x", "unknown"):
            idx = self.index()
            idx["meta_by_file"] = {"k": dict(good_meta, adapter=adapter)}
            self.assertTrue(cli._index_ok(idx), adapter)

    def test_unreadable_index_rebuilds(self):
        self.build()
        self.go("all")
        real = Path.read_bytes

        def deny(path):
            if path.name == "index.json":
                raise PermissionError("denied")
            return real(path)

        with mock.patch.object(Path, "read_bytes", deny):
            code, out, err = self.go("all")
        self.assertEqual(code, 0, err)
        self.assertTrue(any("index" in n for n in self.snap()["notes"]))
        self.assertEqual(self.snap()["totals"]["sessions"], 3)

    def test_index_never_holds_raw_cwd_or_content(self):
        self.build()
        self.go("all")
        text = (self.adir / "index.json").read_bytes().decode("utf-8")
        self.assertNotIn("/work/", text)
        self.assertNotIn("synthetic assistant text", text)
        self.assertNotIn("synthetic user text", text)
        idx = json.loads(text)
        for rel in idx["files"]:
            self.assertFalse(rel.startswith("/") or ":" in rel or "\\" in rel, rel)
        self.assertIn(fkey("projects/-work-demo-api/sA/subagents/agent-x1.jsonl"), idx["files"])

    def test_limits_file_cap_and_byte_cap(self):
        self.build()
        limits = cca_agg.load_limits(SKILL / "data" / "limits.json")
        with mock.patch.object(cca_agg, "load_limits", return_value=dict(limits, max_files=1)):
            code, _, err = self.go("all")
        self.assertEqual(code, 0, err)
        self.assertLess(self.snap()["totals"]["sessions"], 3)
        self.assertTrue(any("limit" in n for n in self.snap()["notes"]))
        self.assertEqual(self.snap()["source_provenance"]["completeness"], "partial")
        self.go("all", "--full")
        with mock.patch.object(cca_agg, "load_limits", return_value=dict(limits, max_bytes_per_file=1)):
            code, _, err = self.go("all", "--full")
        self.assertEqual(code, 0, err)
        self.assertTrue(any("limit" in n for n in self.snap()["notes"]))
        self.go("all")
        self.go("all")
        self.assertEqual(self.snap()["totals"]["input_tokens"], 10500)

    def test_unreadable_transcript_is_counted_not_fatal(self):
        self.build()
        real = cca_io.read_jsonl

        def flaky(path, *rest, **kw):
            if Path(path).name == "sB.jsonl":
                raise PermissionError("denied")
            return real(path, *rest, **kw)

        with mock.patch.object(cca_io, "read_jsonl", side_effect=flaky):
            code, _, err = self.go("all")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.snap()["totals"]["sessions"], 2)
        self.assertTrue(any("could not be read" in n for n in self.snap()["notes"]))

    def test_unknown_adapter_version_is_partial(self):
        rec = synth.assistant_rec("sV", "rv", "uv", MODEL, 10, 5, 0, 0, "2026-12-04T10:00:00Z", PROJ, "main")
        rec["version"] = "9.9.9"
        self.build({"-work-demo-api": {"v.jsonl": [rec]}})
        self.go("all")
        self.assertEqual(self.snap()["source_provenance"]["completeness"], "partial")
        self.assertEqual(self.snap()["source_provenance"]["transcript_adapter"], "unknown")


# ---------------------------------------------------------------- writes, read-only, log

class SafetyTests(Base):
    ALLOWED = {"index.json", "analytics_snapshot.json", "dashboard.html", "run.log", "config.json",
               "statusline.jsonl", "hooks.jsonl"}

    def test_read_only_proof_and_writes_confined(self):
        self.build()
        (self.adir).mkdir()
        synth.put((self.adir / "statusline.jsonl"), synth.make_transcript([synth.status_line("sB", 5, 100, 0.1)]))
        synth.put((self.adir / "hooks.jsonl"), synth.make_transcript([synth.hook_line("sB", "PostToolUse", "Read")]))
        inputs = {p: p.read_bytes() for p in (self.adir / "statusline.jsonl", self.adir / "hooks.jsonl")}
        before = self.tree_hashes()
        for scope in ("project", "all", "current"):
            code, _, err = self.go(scope)
            self.assertEqual(code, 0, err)
        self.assertEqual(before, self.tree_hashes())
        for path, data in inputs.items():
            self.assertEqual(path.read_bytes(), data)
        names = {p.name for p in self.adir.rglob("*")}
        self.assertTrue(names <= self.ALLOWED, names - self.ALLOWED)
        for path in self.cd.rglob("*"):
            rel = path.relative_to(self.cd).parts
            if rel[0] != "analytics":
                self.assertEqual(rel[0], "projects")

    def test_replace_permission_error_exits_3_and_removes_temp(self):
        self.build()
        with mock.patch.object(cca_io.os, "replace", side_effect=PermissionError("denied")):
            code, out, err = self.go("all")
        self.assertEqual(code, 3)
        self.assertEqual(out, "")
        self.assertNotIn(str(self.tmp), err)
        self.assertNotIn("Traceback", err)
        leftovers = [p.name for p in self.adir.iterdir()] if self.adir.exists() else []
        self.assertEqual([n for n in leftovers if n.endswith(".tmp")], [])

    def test_symlinked_analytics_dir_refused(self):
        self.build()
        target = self.tmp / "elsewhere"
        target.mkdir()
        try:
            os.symlink(str(target), str(self.adir), target_is_directory=True)
        except (OSError, NotImplementedError, AttributeError) as exc:
            self.skipTest("this platform cannot create a symlink here: %s" % type(exc).__name__)
        code, _, _ = self.go("all")
        self.assertEqual(code, 2)
        self.assertEqual(list(target.iterdir()), [])

    def test_run_log_counts_only_and_bounded(self):
        self.build()
        self.go("all")
        line_re = r"^[0-9TZ:.-]+( [a-z_]+=[A-Za-z0-9._-]+)+$"
        text = (self.adir / "run.log").read_bytes().decode("ascii")
        for line in text.splitlines():
            self.assertRegex(line, line_re)
        self.assertNotIn(str(self.tmp), text)
        with mock.patch.object(cli, "MAX_LOG_BYTES", 400):
            for _ in range(15):
                self.go("all")
        data = (self.adir / "run.log").read_bytes()
        self.assertLessEqual(len(data), 400)
        self.assertTrue(data.endswith(b"\n"))
        for line in data.decode("ascii").splitlines():
            self.assertRegex(line, line_re)

    def test_output_sizes_bounded(self):
        self.build()
        self.go("all")
        for name in ("index.json", "analytics_snapshot.json", "dashboard.html", "run.log", "config.json"):
            self.assertLess((self.adir / name).stat().st_size, 200000, name)

    def test_outputs_are_ascii(self):
        a = synth.assistant_rec("sU", "ru", "uu", MODEL, 1, 1, 0, 0, "2026-12-04T10:00:00Z",
                                "/work/caf" + chr(233) + "-" + chr(0x4E2D), "br" + chr(233))
        self.build({"-u": {"u.jsonl": [a]}})
        code, out, err = self.go("all")
        self.assertEqual(code, 0, err)
        for path in self.adir.iterdir():
            path.read_bytes().decode("ascii")

    def test_hostile_names_never_reach_html_unescaped(self):
        names = synth.hostile_names() + synth.hostile_control_names()
        files = {}
        for n, name in enumerate(names):
            files["h%d.jsonl" % n] = [synth.assistant_rec(
                "sh%d" % n, "rh%d" % n, "uh%d" % n, name, 10, 5, 0, 0, "2026-12-04T10:00:00Z",
                "/work/" + name, name)]
        self.build({"-hostile": files})
        code, out, err = self.go("all", project="/work/" + names[0])
        self.assertEqual(code, 0, err)
        page = (self.adir / "dashboard.html").read_bytes().decode("utf-8").lower()
        tag = "scr" + "ipt"
        self.assertNotIn("<" + tag, page)
        self.assertNotIn("<img", page)
        self.assertEqual(cca_schema.validate_snapshot(self.snap()), [])


class CanaryTests(Base):
    def planted_ledgers(self):
        self.adir.mkdir(exist_ok=True)
        status = synth.status_line("s1", 10, 1000, 0.1)
        status["model"] = {"display_name": CANARY}
        status["workspace"] = {"current_dir": "C:\\Users\\" + HOME_TOKEN + "\\proj"}
        hook = synth.hook_line("s1", "PostToolUse", "Bash")
        hook["tool_input"] = {"command": CANARY}
        hook["cwd"] = "/home/" + HOME_TOKEN + "/proj"
        synth.put((self.adir / "statusline.jsonl"), synth.make_transcript([status]))
        synth.put((self.adir / "hooks.jsonl"), synth.make_transcript([hook]))

    def haystacks(self, out, err):
        found = {"stdout": out, "stderr": err}
        for path in sorted(self.adir.iterdir()):
            if path.name in ("statusline.jsonl", "hooks.jsonl"):
                continue  # inputs written by the test itself
            found[path.name] = path.read_bytes().decode("utf-8")
        return found

    def assert_clean(self, out, err):
        for name, text in self.haystacks(out, err).items():
            low = text.lower()
            self.assertNotIn(CANARY.lower(), low, name)
            self.assertNotIn(HOME_TOKEN, low, name)
            for secret in synth.secret_looking():
                self.assertNotIn(secret.lower(), low, name)
            self.assertNotIn("c:\\users", low, name)

    def test_no_canary_in_any_output_all_scopes(self):
        self.build(canary_projects())
        self.planted_ledgers()
        for scope in ("all", "project", "current"):
            for project in ("C:\\Users\\" + HOME_TOKEN + "\\proj", "/home/" + HOME_TOKEN + "/proj"):
                code, out, err = self.go(scope, project=project)
                self.assertEqual(code, 0, err)
                self.assert_clean(out, err)
        code, out, err = self.go("all", "--session", "s1")
        self.assert_clean(out, err)
        self.go("all", "--full")
        self.assert_clean("", "")

    def test_canary_tree_still_counts_tokens(self):
        self.build(canary_projects())
        self.go("all")
        totals = self.snap()["totals"]
        self.assertEqual(totals["sessions"], 2)
        self.assertEqual(totals["input_tokens"], 200)
        self.assertEqual(totals["tool_calls"], 2)
        self.assertEqual(totals["errors"], 2)

    def test_canary_in_error_paths_stays_out_of_stderr(self):
        self.build(canary_projects())
        code, out, err = self.run_cli("--claude-dir", str(self.cd), "--project", CANARY,
                                      "--date-from", CANARY)
        self.assertEqual(code, 2)
        self.assertNotIn(CANARY, err + out)


class NoNetworkTests(Base):
    def test_runtime_guard_no_network_calls(self):
        calls = []

        class Stub(types.ModuleType):
            def __getattr__(self, name):
                calls.append(name)
                raise AssertionError("network used")

        self.build()
        with mock.patch.dict(sys.modules, {"soc" + "ket": Stub("stub")}):
            for scope in ("all", "project", "current"):
                code, _, err = self.go(scope)
                self.assertEqual(code, 0, err)
        self.assertEqual(calls, [])


# ---------------------------------------------------------------- eval cases

def dotted(obj, path):
    for part in path.split("."):
        obj = obj[part]
    return obj


class EvalCaseTests(Base):
    def load_cases(self):
        data = json.loads((HERE / "eval.json").read_bytes().decode("utf-8"))
        self.assertEqual(data["version"], 1)
        return data["cases"]

    def test_eval_file_shape(self):
        cases = self.load_cases()
        ids = [c["id"] for c in cases]
        self.assertEqual(len(ids), len(set(ids)))
        for needed in ("current-session-usage", "all-sessions-trend", "no-content-leak",
                       "anomaly-spotting", "empty-state"):
            self.assertIn(needed, ids)
        for case in cases:
            for key in ("id", "prompt", "tree", "args", "exit", "expect"):
                self.assertIn(key, case)
            self.assertIn(case["tree"], TREES)

    def test_eval_cases_run_without_a_model(self):
        for case in self.load_cases():
            with self.subTest(case=case["id"]):
                with tempfile.TemporaryDirectory() as td:
                    root = Path(td).resolve()
                    cd = synth.write_claude_dir(root, TREES[case["tree"]]())
                    subs = {"{project}": PROJ, "{claude_dir}": str(cd),
                            "{canary}": CANARY, "{home_token}": HOME_TOKEN}
                    argv = []
                    for item in case["args"]:
                        for key, value in subs.items():
                            item = item.replace(key, value)
                        argv.append(item)
                    out, err = io.StringIO(), io.StringIO()
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        code = cli.main(["--claude-dir", str(cd), "--now", NOW] + argv)
                    self.assertEqual(code, case["exit"], err.getvalue())
                    expect = case["expect"]
                    snap = json.loads((cd / "analytics" / "analytics_snapshot.json").read_bytes().decode("utf-8"))
                    self.assertEqual(cca_schema.validate_snapshot(snap), [])
                    for key in expect.get("keys", []):
                        self.assertIn(key, snap)
                    if "scope" in expect:
                        self.assertEqual(snap["scope"], expect["scope"])
                    for path, want in expect.get("equals", {}).items():
                        self.assertEqual(dotted(snap, path), want, path)
                    for path in expect.get("non_null", []):
                        self.assertIsNotNone(dotted(snap, path), path)
                    for path in expect.get("null", []):
                        self.assertIsNone(dotted(snap, path), path)
                    for path, n in expect.get("min_length", {}).items():
                        self.assertGreaterEqual(len(dotted(snap, path)), n, path)
                    kinds = {a["kind"] for a in snap["anomalies"]}
                    for kind in expect.get("anomaly_kinds", []):
                        self.assertIn(kind, kinds)
                    for text in expect.get("absent_text", []):
                        needle = text
                        for key, value in subs.items():
                            needle = needle.replace(key, value)
                        for path in (cd / "analytics").iterdir():
                            self.assertNotIn(needle.lower(), path.read_bytes().decode("utf-8").lower())
                        self.assertNotIn(needle.lower(), (out.getvalue() + err.getvalue()).lower())


if __name__ == "__main__":
    unittest.main()
