import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
sys.path.insert(0, str(HERE))

import cca_io  # noqa: E402
import cca_parse  # noqa: E402
import synth  # noqa: E402

EXPECTED_KEYS = {
    "session_id", "key", "ts", "cwd", "branch", "model", "input", "output",
    "cache_read", "cache_creation", "sidechain", "tools",
    "version", "source", "tool_use_ids", "agent_id",
}
TS = "2026-12-04T10:00:00.000Z"
CWD = "/work/demo-api"
BR = "feature/demo"
MODEL = "claude-sample-1"


def arec(session="s1", req="r1", uuid="u1", usage=(10, 5, 3, 2), tools=(),
         ts=TS, cwd=CWD, model=MODEL, sidechain=False):
    i, o, cr, cc = usage
    return synth.assistant_rec(session, req, uuid, model, i, o, cr, cc, ts, cwd,
                               BR, tools=tools, sidechain=sidechain)


class TmpCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tmp = Path(self._td.name).resolve()


class AdapterTests(unittest.TestCase):
    def test_adapter_for(self):
        self.assertEqual(cca_parse.adapter_for("2.1.0"), "cc-2.x")
        self.assertEqual(cca_parse.adapter_for("2."), "cc-2.x")
        self.assertEqual(cca_parse.adapter_for("3.0.1"), "unknown")
        self.assertEqual(cca_parse.adapter_for("12.0"), "unknown")
        self.assertEqual(cca_parse.adapter_for(None), "unknown")
        self.assertEqual(cca_parse.adapter_for(""), "unknown")
        self.assertEqual(cca_parse.adapter_for(2), "unknown")


class DedupTests(unittest.TestCase):
    def test_exact_key_set(self):
        recs, _ = cca_parse.parse_transcript_records([arec(tools=["Read"])])
        self.assertEqual(len(recs), 1)
        self.assertEqual(set(recs[0]), EXPECTED_KEYS)
        r = recs[0]
        self.assertEqual((r["session_id"], r["input"], r["output"], r["cache_read"],
                          r["cache_creation"]), ("s1", 10, 5, 3, 2))
        self.assertEqual((r["model"], r["cwd"], r["branch"], r["version"]),
                         (MODEL, CWD, BR, "2.1.0"))
        self.assertEqual((r["source"], r["sidechain"], r["agent_id"]), ("transcript", False, None))
        self.assertEqual(r["ts"], "2026-12-04T10:00:00Z")
        self.assertEqual(r["tools"], ["Read"])
        self.assertEqual(len(r["tool_use_ids"]), 1)

    def test_shared_message_id_counts_once_last_usage_wins_tools_union(self):
        recs = [
            arec(uuid="u1", usage=(10, 1, 0, 0), tools=["Read"]),
            arec(uuid="u2", usage=(10, 7, 0, 0), tools=["Edit"]),
            arec(uuid="u3", usage=(10, 9, 4, 6)),
        ]
        out, _ = cca_parse.parse_transcript_records(recs)
        self.assertEqual(len(out), 1)
        r = out[0]
        self.assertEqual((r["input"], r["output"], r["cache_read"], r["cache_creation"]),
                         (10, 9, 4, 6))
        self.assertEqual(sorted(r["tools"]), ["Edit", "Read"])
        self.assertEqual(len(r["tool_use_ids"]), 2)

    def test_same_tool_use_id_across_records_counted_once(self):
        recs = [arec(uuid="u1", tools=[("Read", "toolu_X")]),
                arec(uuid="u2", tools=[("Read", "toolu_X")])]
        out, _ = cca_parse.parse_transcript_records(recs)
        self.assertEqual(out[0]["tools"], ["Read"])
        self.assertEqual(out[0]["tool_use_ids"], ["toolu_X"])

    def test_two_calls_of_same_name_with_distinct_ids_both_count(self):
        out, _ = cca_parse.parse_transcript_records(
            [arec(tools=[("Read", "t1"), ("Read", "t2")])])
        self.assertEqual(out[0]["tools"], ["Read", "Read"])

    def test_key_prefers_message_id_then_request_id_then_uuid(self):
        a = arec(uuid="u1", req="r1")
        b = arec(uuid="u2", req="r2")
        b["message"]["id"] = a["message"]["id"]  # same message id, other request id
        out, _ = cca_parse.parse_transcript_records([a, b])
        self.assertEqual(len(out), 1)
        c = arec(uuid="u3", req="rq")
        del c["message"]["id"]
        d = arec(uuid="u4", req="rq")
        del d["message"]["id"]
        out, _ = cca_parse.parse_transcript_records([c, d])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["key"], "rq")
        e = arec(uuid="u5")
        del e["message"]["id"]
        del e["requestId"]
        f = arec(uuid="u6")
        del f["message"]["id"]
        del f["requestId"]
        out, _ = cca_parse.parse_transcript_records([e, f])
        self.assertEqual(sorted(r["key"] for r in out), ["u5", "u6"])

    def test_no_identifiers_at_all_gets_stable_synthetic_key(self):
        e = arec()
        del e["message"]["id"]
        del e["requestId"]
        del e["uuid"]
        out1, _ = cca_parse.parse_transcript_records([e])
        out2, _ = cca_parse.parse_transcript_records([json.loads(json.dumps(e))])
        self.assertEqual(out1[0]["key"], out2[0]["key"])
        self.assertTrue(out1[0]["key"])

    def test_same_request_id_in_two_sessions_stays_separate(self):
        out, _ = cca_parse.parse_transcript_records(
            [arec(session="sA", req="r1"), arec(session="sB", req="r1")])
        self.assertEqual(sorted((r["session_id"], r["key"]) for r in out),
                         [("sA", "r1"), ("sB", "r1")])

    def test_same_session_in_two_project_folders_has_identical_keys(self):
        # Review focus 4: a renamed or copied session parses to the same
        # (session_id, key) pairs, so the merge step can dedupe them.
        recs_a = [arec(uuid="u1", cwd="C:\\work\\old-name"), arec(req="r2", uuid="u2", cwd="C:\\work\\old-name")]
        recs_b = [arec(uuid="u1", cwd="C:\\work\\new-name"), arec(req="r2", uuid="u2", cwd="C:\\work\\new-name")]
        out_a, _ = cca_parse.parse_transcript_records(recs_a)
        out_b, _ = cca_parse.parse_transcript_records(recs_b)
        ids_a = sorted((r["session_id"], r["key"]) for r in out_a)
        ids_b = sorted((r["session_id"], r["key"]) for r in out_b)
        self.assertEqual(ids_a, ids_b)
        self.assertNotEqual(out_a[0]["cwd"], out_b[0]["cwd"])

    def test_last_record_scalar_fields_win_but_none_does_not_erase(self):
        a = arec(uuid="u1", ts="2026-12-04T10:00:00Z")
        b = arec(uuid="u2", ts="2026-12-04T10:00:05Z")
        b["gitBranch"] = None
        out, _ = cca_parse.parse_transcript_records([a, b])
        self.assertEqual(out[0]["ts"], "2026-12-04T10:00:05Z")
        self.assertEqual(out[0]["branch"], BR)


class SynthKeywordTests(unittest.TestCase):
    def test_new_keyword_params(self):
        r = synth.assistant_rec("s1", "r1", "u1", MODEL, 1, 1, 0, 0, TS, CWD, BR,
                                tools=["Read", "Edit"], message_id="m9", request_id="q9",
                                tool_ids=["a", "b"], agent_id="ag1")
        self.assertEqual((r["message"]["id"], r["requestId"], r["agentId"]), ("m9", "q9", "ag1"))
        self.assertEqual([b["id"] for b in r["message"]["content"] if b["type"] == "tool_use"], ["a", "b"])
        d = synth.assistant_rec("s1", "r1", "u1", MODEL, 1, 1, 0, 0, TS, CWD, BR)
        self.assertEqual((d["message"]["id"], d["requestId"]), ("r1", "r1"))
        self.assertNotIn("agentId", d)
        c = synth.cost_state_rec("s1", 1.5, 2, 3, 400)
        self.assertEqual((c["totalCostUSD"], c["totalLinesAdded"], c["totalLinesRemoved"],
                          c["totalDuration"]), (1.5, 2, 3, 400))


class SidechainTests(unittest.TestCase):
    def test_agent_id_from_record(self):
        r = arec(sidechain=True)
        r["agentId"] = "a1b2"
        out, _ = cca_parse.parse_transcript_records([r])
        self.assertTrue(out[0]["sidechain"])
        self.assertEqual(out[0]["agent_id"], "a1b2")

    def test_agent_hint_used_when_record_has_no_agent_id(self):
        out, _ = cca_parse.parse_transcript_records([arec(sidechain=True)], agent_hint="a9")
        self.assertEqual(out[0]["agent_id"], "a9")

    def test_hint_not_applied_to_main_thread_records(self):
        out, _ = cca_parse.parse_transcript_records([arec(sidechain=False)], agent_hint="a9")
        self.assertIsNone(out[0]["agent_id"])

    def test_agent_id_from_path(self):
        p = Path("projects") / "enc" / "sess" / "subagents" / "agent-a7f3.jsonl"
        self.assertEqual(cca_parse.agent_id_from_path(p), "a7f3")
        self.assertIsNone(cca_parse.agent_id_from_path(Path("projects") / "enc" / "sess.jsonl"))
        q = Path("projects") / "enc" / "sess" / "subagents" / "other.jsonl"
        self.assertEqual(cca_parse.agent_id_from_path(q), "other")

    def test_subagent_tokens_not_double_counted_with_parent_key(self):
        # Subagent records have their own message ids; a repeat of the same
        # record (e.g. the file copied into the parent) collapses by key.
        main = arec(req="rA", uuid="u1")
        sub = arec(req="rB", uuid="u2", sidechain=True)
        out, _ = cca_parse.parse_transcript_records([main, sub, dict(sub)])
        self.assertEqual(len(out), 2)


class UnknownAndIgnoredTests(unittest.TestCase):
    def test_known_ignored_types_not_counted(self):
        types = ["user", "attachment", "system", "queue-operation", "file-history-snapshot",
                 "file-history-delta", "ai-title", "custom-title", "last-prompt", "mode",
                 "agent-name", "pr-link", "tools-used", "session-owner", "api-request",
                 "api-request-blob", "api-request-shape", "atis-latch", "cost-state", "assistant"]
        recs = [{"type": t, "sessionId": "s1"} for t in types]
        out, meta = cca_parse.parse_transcript_records(recs)
        self.assertEqual(out, [])
        self.assertEqual(meta["unknown_types"], {})

    def test_unknown_types_counted(self):
        recs = [{"type": "brand-new"}, {"type": "brand-new"}, {"type": "other-new"}]
        _, meta = cca_parse.parse_transcript_records(recs)
        self.assertEqual(meta["unknown_types"], {"brand-new": 2, "other-new": 1})

    def test_missing_or_non_string_type_counted_safely(self):
        _, meta = cca_parse.parse_transcript_records([{}, {"type": 5}, {"type": None}])
        self.assertEqual(sum(meta["unknown_types"].values()), 3)

    def test_hostile_type_names_are_sanitised(self):
        recs = [{"type": name} for name in synth.hostile_names()]
        recs.append({"type": "t" * 5000})
        _, meta = cca_parse.parse_transcript_records(recs)
        for name in meta["unknown_types"]:
            self.assertLessEqual(len(name), 64)
            self.assertNotIn("<", name)
            self.assertNotIn('"', name)
            self.assertNotIn("&", name)
        self.assertEqual(sum(meta["unknown_types"].values()), len(recs))

    def test_distinct_unknown_types_are_bounded(self):
        recs = [{"type": "kind-%d" % i} for i in range(1000)]
        _, meta = cca_parse.parse_transcript_records(recs)
        self.assertLessEqual(len(meta["unknown_types"]), cca_parse.MAX_UNKNOWN_TYPES + 1)
        self.assertEqual(sum(meta["unknown_types"].values()), 1000)

    def test_synthetic_model_ignored_not_unknown(self):
        out, meta = cca_parse.parse_transcript_records([arec(model="<synthetic>")])
        self.assertEqual(out, [])
        self.assertEqual(meta["unknown_types"], {})
        self.assertEqual(meta["parse_errors"], 0)

    def test_missing_usage_yields_no_record_and_no_error(self):
        r = arec()
        del r["message"]["usage"]
        out, meta = cca_parse.parse_transcript_records([r])
        self.assertEqual(out, [])
        self.assertEqual(meta["parse_errors"], 0)
        self.assertEqual(meta["unknown_types"], {})

    def test_non_dict_usage_or_message_does_not_crash(self):
        r1 = arec()
        r1["message"]["usage"] = "nope"
        r2 = arec(uuid="u2", req="r2")
        r2["message"] = "nope"
        r3 = arec(uuid="u3", req="r3")
        r3["message"] = None
        out, _ = cca_parse.parse_transcript_records([r1, r2, r3, "str", 5, None])
        self.assertEqual(out, [])

    def test_missing_model_is_kept_as_none(self):
        r = arec()
        del r["message"]["model"]
        out, _ = cca_parse.parse_transcript_records([r])
        self.assertIsNone(out[0]["model"])


class ContentSafetyTests(unittest.TestCase):
    def test_no_text_copied_and_tool_inputs_never_copied(self):
        canaries = ["CANARY-" + "prompt-" + str(i) for i in range(6)]
        r = arec(tools=["Read"])
        r["message"]["content"].append({"type": "thinking", "thinking": canaries[0]})
        r["message"]["content"][0]["text"] = canaries[1]
        r["message"]["content"][1]["input"] = {"file_path": canaries[2], "command": canaries[3]}
        r["extra"] = canaries[4]
        u = synth.user_rec("s1", "u9", tool_error_ids=[r["message"]["content"][1]["id"]])
        u["message"]["content"][0]["text"] = canaries[5]
        u["message"]["content"][1]["content"] = canaries[0] + "-result"
        out, meta = cca_parse.parse_transcript_records([r, u])
        blob = json.dumps([out, meta])
        for c in canaries:
            self.assertNotIn(c, blob)
        self.assertEqual(out[0]["tools"], ["Read"])
        self.assertEqual(meta["tool_error_ids"], {"s1": [r["message"]["content"][1]["id"]]})
        self.assertNotIn("tool_errors", out[0])

    def test_tool_names_are_cleaned_and_capped(self):
        names = ["Read\x00x", "N" * 500]
        r = arec(tools=names)
        out, _ = cca_parse.parse_transcript_records([r])
        for t in out[0]["tools"]:
            self.assertNotIn("\x00", t)
            self.assertLessEqual(len(t), cca_parse.MAX_NAME_LEN)

    def test_tool_use_without_name_is_skipped(self):
        r = arec()
        r["message"]["content"].append({"type": "tool_use", "id": "x"})
        r["message"]["content"].append({"type": "tool_use", "id": "y", "name": 7})
        out, _ = cca_parse.parse_transcript_records([r])
        self.assertEqual(out[0]["tools"], [])

    def test_content_as_string_does_not_crash(self):
        r = arec()
        r["message"]["content"] = "just text"
        out, _ = cca_parse.parse_transcript_records([r])
        self.assertEqual(out[0]["tools"], [])

    def test_hostile_strings_in_names_do_not_break_parsing(self):
        for name in synth.hostile_names():
            r = arec(cwd="/work/" + name, model=name)
            r["gitBranch"] = name
            out, _ = cca_parse.parse_transcript_records([r])
            self.assertEqual(len(out), 1)

    def test_control_chars_and_long_names_cleaned(self):
        for name in synth.hostile_control_names():
            r = arec(model=name)
            r["gitBranch"] = name
            r["cwd"] = name
            out, _ = cca_parse.parse_transcript_records([r])
            for field in ("model", "branch"):
                v = out[0][field]
                self.assertTrue(v is None or (len(v) <= 2 * cca_parse.MAX_NAME_LEN and
                                              all(ord(ch) >= 32 and ord(ch) != 127 for ch in v)))
            cw = out[0]["cwd"]
            self.assertTrue(cw is None or all(ord(ch) >= 32 for ch in cw))


class TokenSanityTests(unittest.TestCase):
    def one(self, usage):
        r = arec()
        r["message"]["usage"] = usage
        return cca_parse.parse_transcript_records([r])

    def test_negative_tokens_zero_with_parse_error(self):
        out, meta = self.one({"input_tokens": -5, "output_tokens": 3})
        self.assertEqual((out[0]["input"], out[0]["output"]), (0, 3))
        self.assertEqual(meta["parse_errors"], 1)

    def test_non_integer_tokens_zero_with_parse_error(self):
        out, meta = self.one({"input_tokens": 1.5, "output_tokens": "7",
                              "cache_read_input_tokens": True,
                              "cache_creation_input_tokens": [1]})
        self.assertEqual((out[0]["input"], out[0]["output"], out[0]["cache_read"],
                          out[0]["cache_creation"]), (0, 0, 0, 0))
        self.assertEqual(meta["parse_errors"], 4)

    def test_missing_fields_are_zero_without_error(self):
        out, meta = self.one({"output_tokens": 4})
        self.assertEqual((out[0]["input"], out[0]["output"]), (0, 4))
        self.assertEqual(meta["parse_errors"], 0)

    def test_huge_integers_clamped(self):
        out, meta = self.one({"input_tokens": 10 ** 30, "output_tokens": 2})
        self.assertEqual(out[0]["input"], cca_parse.MAX_TOKEN_VALUE)
        self.assertEqual(out[0]["output"], 2)

    def test_total_counts_stay_integers(self):
        out, _ = self.one({"input_tokens": 3, "output_tokens": 4})
        for k in ("input", "output", "cache_read", "cache_creation"):
            self.assertIs(type(out[0][k]), int)


class ToolErrorTests(unittest.TestCase):
    def test_error_ids_collected_per_session_without_matching(self):
        a = arec(uuid="u1", tools=[("Read", "t1"), ("Edit", "t2"), ("Bash", "t3")])
        u = synth.user_rec("s1", "u2", tool_error_ids=["t1", "t3"])
        u["message"]["content"].append(synth.tool_result_block("t2", False))
        out, meta = cca_parse.parse_transcript_records([a, u])
        self.assertEqual(meta["tool_error_ids"], {"s1": ["t1", "t3"]})
        self.assertNotIn("tool_errors", out[0])

    def test_ids_without_a_matching_tool_use_still_collected(self):
        # A live session can deliver the result in a later run; ids are opaque
        # and the index set makes the count idempotent.
        u = synth.user_rec("s1", "u2", tool_error_ids=["zzz"])
        out, meta = cca_parse.parse_transcript_records([u])
        self.assertEqual(out, [])
        self.assertEqual(meta["tool_error_ids"], {"s1": ["zzz"]})

    def test_duplicate_error_ids_collapse(self):
        u1 = synth.user_rec("s1", "u2", tool_error_ids=["t1", "t1"])
        u2 = synth.user_rec("s1", "u3", tool_error_ids=["t1"])
        _, meta = cca_parse.parse_transcript_records([u1, u2])
        self.assertEqual(meta["tool_error_ids"], {"s1": ["t1"]})

    def test_errors_grouped_by_session(self):
        u1 = synth.user_rec("sA", "u1", tool_error_ids=["t1"])
        u2 = synth.user_rec("sB", "u2", tool_error_ids=["t1", "t2"])
        _, meta = cca_parse.parse_transcript_records([u1, u2])
        self.assertEqual(meta["tool_error_ids"], {"sA": ["t1"], "sB": ["t1", "t2"]})

    def test_non_bool_is_error_is_not_an_error(self):
        u = synth.user_rec("s1", "u2")
        u["message"]["content"].append({"type": "tool_result", "tool_use_id": "t1", "is_error": "true"})
        u["message"]["content"].append({"type": "tool_result", "is_error": True})
        u["message"]["content"].append({"type": "tool_result", "tool_use_id": 5, "is_error": True})
        _, meta = cca_parse.parse_transcript_records([u])
        self.assertEqual(meta["tool_error_ids"], {})

    def test_no_errors_gives_empty_mapping(self):
        _, meta = cca_parse.parse_transcript_records([arec()])
        self.assertEqual(meta["tool_error_ids"], {})

    def test_assistant_side_tool_results_are_ignored(self):
        a = arec(tools=[("Read", "t1")])
        a["message"]["content"].append(synth.tool_result_block("t9", True))
        _, meta = cca_parse.parse_transcript_records([a])
        self.assertEqual(meta["tool_error_ids"], {})

    def test_long_id_capped(self):
        u = synth.user_rec("s1", "u2", tool_error_ids=["i" * 5000])
        _, meta = cca_parse.parse_transcript_records([u])
        self.assertLessEqual(len(meta["tool_error_ids"]["s1"][0]), cca_parse.MAX_NAME_LEN)


class AdapterMetaTests(unittest.TestCase):
    def test_adapter_known(self):
        _, meta = cca_parse.parse_transcript_records([arec()])
        self.assertEqual(meta["adapter"], "cc-2.x")

    def test_adapter_unknown_when_any_version_unknown_or_missing(self):
        r = arec()
        r["version"] = "9.0.0"
        _, meta = cca_parse.parse_transcript_records([r])
        self.assertEqual(meta["adapter"], "unknown")
        r2 = arec(uuid="u2", req="r2")
        del r2["version"]
        _, meta = cca_parse.parse_transcript_records([arec(), r2])
        self.assertEqual(meta["adapter"], "unknown")

    def test_unknown_adapter_still_parses_best_effort(self):
        r = arec(usage=(7, 3, 1, 1))
        r["version"] = "9.0.0"
        out, _ = cca_parse.parse_transcript_records([r])
        self.assertEqual((out[0]["input"], out[0]["output"]), (7, 3))

    def test_no_token_records_is_known_adapter(self):
        _, meta = cca_parse.parse_transcript_records([])
        self.assertEqual(meta["adapter"], "cc-2.x")


class VendorCostTests(unittest.TestCase):
    def test_cost_state_last_value_per_session_not_summed(self):
        recs = [synth.cost_state_rec("s1", 1.0, 10, 2, 1000),
                synth.cost_state_rec("s1", 2.5, 30, 4, 3000),
                synth.cost_state_rec("s2", 0.5, 1, 1, 100)]
        _, meta = cca_parse.parse_transcript_records(recs)
        by = {v["session_id"]: v for v in meta["vendor_cost"]}
        self.assertEqual(len(meta["vendor_cost"]), 2)
        self.assertEqual(by["s1"], {"session_id": "s1", "total_cost_usd": 2.5,
                                    "lines_added": 30, "lines_removed": 4, "duration_ms": 3000})
        self.assertEqual(by["s2"]["total_cost_usd"], 0.5)

    def test_bad_cost_values_become_none(self):
        rec = {"type": "cost-state", "sessionId": "s1", "totalCostUSD": "x",
               "totalLinesAdded": -3, "totalLinesRemoved": 1.5, "totalDuration": None}
        _, meta = cca_parse.parse_transcript_records([rec])
        v = meta["vendor_cost"][0]
        self.assertEqual((v["total_cost_usd"], v["lines_added"], v["lines_removed"],
                          v["duration_ms"]), (None, None, None, None))

    def test_infinite_or_nan_cost_is_none(self):
        _, meta = cca_parse.parse_transcript_records(
            [{"type": "cost-state", "sessionId": "s1", "totalCostUSD": float("inf")}])
        self.assertIsNone(meta["vendor_cost"][0]["total_cost_usd"])

    def test_meta_shape(self):
        _, meta = cca_parse.parse_transcript_records([])
        self.assertEqual(meta["unknown_types"], {})
        self.assertEqual(meta["vendor_cost"], [])
        self.assertEqual(meta["tool_error_ids"], {})
        self.assertEqual(meta["parse_errors"], 0)


class TimestampTests(unittest.TestCase):
    def ts(self, value):
        r = arec()
        r["timestamp"] = value
        out, _ = cca_parse.parse_transcript_records([r])
        return out[0]["ts"]

    def test_z_suffix_and_fraction(self):
        self.assertEqual(self.ts("2026-12-04T10:00:00.123Z"), "2026-12-04T10:00:00Z")
        self.assertEqual(self.ts("2026-12-04T10:00:00Z"), "2026-12-04T10:00:00Z")
        self.assertEqual(self.ts("2026-12-04T10:00:00.123456789Z"), "2026-12-04T10:00:00Z")

    def test_offsets_convert_to_utc_across_midnight(self):
        self.assertEqual(self.ts("2026-12-04T23:30:00-05:00"), "2026-12-05T04:30:00Z")
        self.assertEqual(self.ts("2026-12-05T00:30:00+02:00"), "2026-12-04T22:30:00Z")
        self.assertEqual(self.ts("2026-12-04T23:30:00-0500"), "2026-12-05T04:30:00Z")

    def test_naive_is_taken_as_utc(self):
        self.assertEqual(self.ts("2026-12-04T10:00:00"), "2026-12-04T10:00:00Z")

    def test_missing_or_invalid_is_none(self):
        for bad in (None, "", "not a date", "2026-13-40T10:00:00Z", 12345, ["x"],
                    "2026-12-04T25:00:00Z", "0001-01-01T00:00:00+14:00"):
            self.assertIsNone(self.ts(bad), msg=repr(bad))

    def test_missing_timestamp_key(self):
        r = arec()
        del r["timestamp"]
        out, _ = cca_parse.parse_transcript_records([r])
        self.assertIsNone(out[0]["ts"])

    def test_python_310_safe_no_fromisoformat_on_z(self):
        src = (HERE.parent / "scripts" / "cca_parse.py").read_text(encoding="utf-8")
        self.assertNotIn("fromisoformat", src)


class NormalizeCwdTests(unittest.TestCase):
    def test_windows_forms_agree(self):
        forms = ["C:\\Users\\Someone\\demo-api", "c:\\users\\someone\\demo-api\\",
                 "C:/Users/Someone/demo-api", "C:\\Users\\Someone\\demo-api\\\\",
                 "C:\\Users/Someone\\demo-api/"]
        got = {cca_parse.normalize_cwd(f) for f in forms}
        self.assertEqual(len(got), 1)
        ids = {cca_parse.project_id_of(f) for f in forms}
        self.assertEqual(len(ids), 1)

    def test_drive_letter_case_insensitive_including_case_of_names(self):
        self.assertEqual(cca_parse.project_id_of("D:\\Work\\Demo-API"),
                         cca_parse.project_id_of("d:\\work\\demo-api"))

    def test_posix_is_case_sensitive_and_trailing_slash_stripped(self):
        self.assertEqual(cca_parse.normalize_cwd("/work/demo-api/"), cca_parse.normalize_cwd("/work/demo-api"))
        self.assertNotEqual(cca_parse.project_id_of("/work/Demo-API"),
                            cca_parse.project_id_of("/work/demo-api"))

    def test_backslash_only_path_is_windows_style(self):
        self.assertEqual(cca_parse.project_id_of("\\\\host\\Share\\Demo"),
                         cca_parse.project_id_of("\\\\HOST\\share\\demo"))

    def test_windows_and_posix_never_collide_by_accident(self):
        self.assertNotEqual(cca_parse.project_id_of("C:\\work\\demo-api"),
                            cca_parse.project_id_of("/work/demo-api"))

    def test_project_id_shape(self):
        pid = cca_parse.project_id_of("/work/demo-api")
        self.assertEqual(len(pid), 10)
        self.assertTrue(all(c in "0123456789abcdef" for c in pid))

    def test_project_id_matches_sha256_of_normalized(self):
        import hashlib
        cwd = "C:\\Work\\Demo"
        want = hashlib.sha256(cca_parse.normalize_cwd(cwd).encode("utf-8")).hexdigest()[:10]
        self.assertEqual(cca_parse.project_id_of(cwd), want)

    def test_label_is_last_component_for_both_styles(self):
        self.assertEqual(cca_parse.project_label_of("/home/someone/demo-api"), "demo-api")
        self.assertEqual(cca_parse.project_label_of("/home/someone/demo-api/"), "demo-api")
        # A Windows path labelled correctly even where Path() is POSIX style.
        self.assertEqual(cca_parse.project_label_of("C:\\Users\\Someone\\demo-api"), "demo-api")
        self.assertEqual(cca_parse.project_label_of("C:\\Users\\Someone\\demo-api\\"), "demo-api")

    def test_windows_label_keeps_original_case_but_id_is_casefolded(self):
        self.assertEqual(cca_parse.project_label_of("C:\\Work\\Demo-API"), "Demo-API")
        self.assertEqual(cca_parse.project_label_of("c:\\work\\demo-api"), "demo-api")
        self.assertEqual(cca_parse.project_id_of("C:\\Work\\Demo-API"),
                         cca_parse.project_id_of("c:\\work\\demo-api"))

    def test_label_never_contains_separators_or_parents(self):
        for cwd in ("C:\\Users\\Someone\\demo-api", "/home/someone/demo-api", "C:\\", "/", "", None):
            label = cca_parse.project_label_of(cwd)
            self.assertTrue(label)
            self.assertNotIn("/", label.replace("/", "", 0) if label == "/" else label)
            self.assertNotIn("\\", label)

    def test_empty_and_none(self):
        self.assertEqual(cca_parse.project_label_of(None), "unknown")
        self.assertEqual(cca_parse.project_label_of(""), "unknown")
        self.assertEqual(cca_parse.project_label_of("/"), "root")
        self.assertEqual(cca_parse.project_id_of(None), cca_parse.project_id_of(""))

    def test_non_ascii_label_kept(self):
        name = "d" + chr(0xe9) + "mo"
        self.assertEqual(cca_parse.project_label_of("/work/" + name), name)

    def test_home_path_canary_not_in_id_or_label(self):
        for cwd in ("C:\\Users\\canaryuser\\demo-api", "/home/canaryuser/demo-api"):
            self.assertNotIn("canaryuser", cca_parse.project_label_of(cwd))
            self.assertNotIn("canaryuser", cca_parse.project_id_of(cwd))


class Round2Tests(unittest.TestCase):
    def test_home_folder_cwd_label_is_fixed(self):
        for cwd in ("C:\\Users\\canaryuser", "C:\\Users\\canaryuser\\", "c:/users/CanaryUser",
                    "/home/canaryuser", "/home/canaryuser/", "/Users/canaryuser",
                    "/mnt/c/Users/jdoe", "/var/home/jdoe", "/mnt/c/users/JDoe/"):
            self.assertEqual(cca_parse.project_label_of(cwd), "home", msg=cwd)

    def test_folder_inside_home_keeps_its_name(self):
        self.assertEqual(cca_parse.project_label_of("C:\\Users\\canaryuser\\demo-api"), "demo-api")
        self.assertEqual(cca_parse.project_label_of("/home/canaryuser/demo-api"), "demo-api")
        self.assertEqual(cca_parse.project_label_of("/work/demo-api"), "demo-api")
        self.assertEqual(cca_parse.project_label_of("/mnt/c/Users/jdoe/demo-api"), "demo-api")
        self.assertEqual(cca_parse.project_label_of("/var/home/jdoe/demo-api"), "demo-api")

    def test_noid_fallback_never_stores_raw_values(self):
        r = arec(tools=[("Read", "x")])
        r["message"]["content"][1]["id"] = None
        r["uuid"] = "u\u202e" + "v" * 500
        out, _ = cca_parse.parse_transcript_records([r])
        tid = out[0]["tool_use_ids"][0]
        self.assertLessEqual(len(tid), 80)
        self.assertNotIn("\u202e", tid)
        r2 = arec(tools=[("Read", "x")])
        r2["message"]["content"][1]["id"] = None
        r2["uuid"] = {"nested": "CANARY-" + "value"}
        out2, _ = cca_parse.parse_transcript_records([r2])
        self.assertNotIn("CANARY", out2[0]["tool_use_ids"][0])

    def test_format_and_control_characters_replaced(self):
        bad = ["a\u200bb", "a\u202eb", "a\u2066b", "a\u200fb", "a\x85b", "a\x9fb", "a\x7fb",
               "a\x00b", "a\ufeffb"]
        for name in bad:
            r = arec(model=name, tools=[(name, "t1")])
            r["gitBranch"] = name
            out, _ = cca_parse.parse_transcript_records([r])
            for v in (out[0]["model"], out[0]["branch"], out[0]["tools"][0]):
                self.assertEqual(v, "a?b", msg=repr(name))
        self.assertEqual(cca_parse.project_label_of("/work/a\u202eb"), "a?b")

    def test_error_ids_control_chars_replaced(self):
        u = synth.user_rec("s1", "u2", tool_error_ids=["t\u202e1", "t\x852"])
        _, meta = cca_parse.parse_transcript_records([u])
        self.assertEqual(meta["tool_error_ids"], {"s1": ["t?1", "t?2"]})

    def test_offset_out_of_range_rejected(self):
        for bad in ("2026-12-04T10:00:00+2400", "2026-12-04T10:00:00+0260", "2026-12-04T10:00:00-24:00"):
            r = arec()
            r["timestamp"] = bad
            out, _ = cca_parse.parse_transcript_records([r])
            self.assertIsNone(out[0]["ts"], msg=bad)
        r = arec()
        r["timestamp"] = "2026-12-04T10:00:00+23:59"
        out, _ = cca_parse.parse_transcript_records([r])
        self.assertEqual(out[0]["ts"], "2026-12-03T10:01:00Z")


class LedgerTests(unittest.TestCase):
    def test_statusline_yields_no_records_and_keeps_latest_only(self):
        lines = [
            synth.status_line("s1", context_used_pct=10, context_window_size=200000,
                              cost_usd=1.0, lines_added=5, lines_removed=1,
                              rate_limits={"five_hour": {"used_percentage": 3}}),
            synth.status_line("s1", context_used_pct=42.5, context_window_size=200000,
                              cost_usd=2.0, lines_added=9, lines_removed=3,
                              rate_limits={"five_hour": {"used_percentage": 7}}),
            synth.status_line("s2", context_used_pct=5, cost_usd=0.1),
        ]
        recs, meta = cca_parse.parse_ledger_records(lines, "statusline")
        self.assertEqual(recs, [])
        latest = meta["statusline_latest"]
        self.assertEqual(set(latest), {"s1", "s2"})
        self.assertEqual(latest["s1"]["context_used_pct"], 42.5)
        self.assertEqual(latest["s1"]["context_window_size"], 200000)
        self.assertEqual(latest["s1"]["cost_usd"], 2.0)  # not summed with 1.0
        self.assertEqual(latest["s1"]["lines_added"], 9)
        self.assertEqual(latest["s1"]["lines_removed"], 3)
        self.assertEqual(latest["s1"]["rate_limits"], {"five_hour": {"used_percentage": 7}})
        self.assertIsNone(latest["s2"]["context_window_size"])
        self.assertIsNone(latest["s2"]["rate_limits"])
        self.assertEqual(set(latest["s1"]), {"context_used_pct", "context_window_size",
                                             "cost_usd", "lines_added", "lines_removed",
                                             "rate_limits"})

    def test_statusline_bad_values_become_none_and_count_errors(self):
        line = {"session_id": "s1", "cost": {"total_cost_usd": "x", "total_lines_added": -1},
                "context_window": {"used_percentage": float("nan"), "context_window_size": 1.5}}
        _, meta = cca_parse.parse_ledger_records([line, {"no": "session"}, "str"], "statusline")
        v = meta["statusline_latest"]["s1"]
        self.assertEqual((v["cost_usd"], v["lines_added"], v["context_used_pct"],
                          v["context_window_size"]), (None, None, None, None))
        self.assertEqual(meta["parse_errors"], 2)

    def test_statusline_rate_limits_sanitised(self):
        canary = "CANARY-" + "text"
        line = synth.status_line("s1", rate_limits={"five_hour": {"used_percentage": 3, "note": canary},
                                                    "x": canary, "deep": {"a": {"b": {"c": {"d": 1}}}}})
        _, meta = cca_parse.parse_ledger_records([line], "statusline")
        blob = json.dumps(meta)
        self.assertNotIn(canary, blob)
        self.assertEqual(meta["statusline_latest"]["s1"]["rate_limits"]["five_hour"],
                         {"used_percentage": 3})

    def test_hook_lines_go_to_meta_not_records(self):
        lines = [synth.hook_line("s1", "PostToolUse", "Read"),
                 synth.hook_line("s1", "PreToolUse", "Read"),
                 synth.hook_line("s1", "PostToolUse", "Read"),
                 synth.hook_line("s1", "PostToolUse", "Edit"),
                 synth.hook_line("s1", "SessionStart")]
        recs, meta = cca_parse.parse_ledger_records(lines, "hooks")
        self.assertEqual(recs, [])
        self.assertEqual(meta["hook_tool_counts"], {"Read": 2, "Edit": 1})
        self.assertEqual(meta["hook_events"]["PostToolUse"], 3)
        self.assertEqual(meta["hook_events"]["SessionStart"], 1)

    def test_hook_and_transcript_tool_counts_are_separate_streams(self):
        t_recs, t_meta = cca_parse.parse_transcript_records([arec(tools=["Read", "Edit"])])
        h_recs, h_meta = cca_parse.parse_ledger_records(
            [synth.hook_line("s1", "PostToolUse", "Read")], "hooks")
        self.assertEqual(t_recs[0]["tools"], ["Read", "Edit"])
        self.assertEqual(h_recs, [])
        self.assertNotIn("hook_tool_counts", t_meta)
        self.assertNotIn("statusline_latest", h_meta)

    def test_hook_bad_lines_counted(self):
        recs, meta = cca_parse.parse_ledger_records(
            [{"hook_event_name": 5}, "x", {"hook_event_name": "PostToolUse", "tool_name": 7}], "hooks")
        self.assertEqual(recs, [])
        self.assertEqual(meta["hook_tool_counts"], {})
        self.assertGreaterEqual(meta["parse_errors"], 1)

    def test_hostile_tool_and_event_names_sanitised(self):
        lines = [synth.hook_line("s1", name, name) for name in synth.hostile_names()]
        lines.append(synth.hook_line("s1", "N" * 500, "M" * 500))
        _, meta = cca_parse.parse_ledger_records(lines, "hooks")
        for k in list(meta["hook_tool_counts"]) + list(meta["hook_events"]):
            self.assertLessEqual(len(k), cca_parse.MAX_NAME_LEN)
            self.assertNotIn("\x00", k)

    def test_bad_kind_rejected(self):
        with self.assertRaises(ValueError):
            cca_parse.parse_ledger_records([], "other")

    def test_repeated_statusline_calls_do_not_accumulate(self):
        line = synth.status_line("s1", cost_usd=2.0)
        _, m1 = cca_parse.parse_ledger_records([line], "statusline")
        _, m2 = cca_parse.parse_ledger_records([line, line, line], "statusline")
        self.assertEqual(m1["statusline_latest"], m2["statusline_latest"])


class DiscoverTests(TmpCase):
    def build(self):
        enc = "C--work-demo-api"
        rec = [arec()]
        return synth.write_claude_dir(self.tmp, {
            enc: {"sess1.jsonl": rec,
                  "sess2.jsonl": rec,
                  "sess1/subagents/agent-a1.jsonl": rec,
                  "sess1/subagents/agent-a2.jsonl": rec,
                  "sess1/other.jsonl": rec,
                  "sess1/deep/more/x.jsonl": rec,
                  "notes.txt": b"x"},
            "C--work-other": {"s9.jsonl": rec},
        })

    def rel(self, claude, paths):
        return [p.relative_to(claude).as_posix() for p in paths]

    def test_finds_nested_and_subagent_files_sorted(self):
        claude = self.build()
        got = cca_parse.discover_transcripts(claude)
        self.assertEqual(self.rel(claude, got), sorted(self.rel(claude, got)))
        self.assertEqual(self.rel(claude, got), sorted([
            "projects/C--work-demo-api/sess1.jsonl",
            "projects/C--work-demo-api/sess2.jsonl",
            "projects/C--work-demo-api/sess1/other.jsonl",
            "projects/C--work-demo-api/sess1/subagents/agent-a1.jsonl",
            "projects/C--work-demo-api/sess1/subagents/agent-a2.jsonl",
            "projects/C--work-other/s9.jsonl",
        ]))

    def test_missing_projects_dir_gives_empty(self):
        self.assertEqual(cca_parse.discover_transcripts(self.tmp), [])

    def test_directory_named_like_jsonl_is_skipped(self):
        claude = self.build()
        (claude / "projects" / "C--work-demo-api" / "dir.jsonl").mkdir()
        got = self.rel(claude, cca_parse.discover_transcripts(claude))
        self.assertNotIn("projects/C--work-demo-api/dir.jsonl", got)

    def test_symlinked_file_skipped(self):
        claude = self.build()
        outside = self.tmp / "outside.jsonl"
        synth.put(outside, synth.make_transcript([arec()]))
        link = claude / "projects" / "C--work-demo-api" / "evil.jsonl"
        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation not permitted here")
        got = self.rel(claude, cca_parse.discover_transcripts(claude))
        self.assertNotIn("projects/C--work-demo-api/evil.jsonl", got)
        self.assertEqual(len(got), 6)

    def test_symlinked_project_folder_pointing_outside_skipped(self):
        claude = self.build()
        outside = self.tmp / "elsewhere"
        outside.mkdir()
        synth.put((outside / "x.jsonl"), synth.make_transcript([arec()]))
        link = claude / "projects" / "C--linked"
        try:
            os.symlink(outside, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation not permitted here")
        got = self.rel(claude, cca_parse.discover_transcripts(claude))
        self.assertFalse([g for g in got if "C--linked" in g])

    def test_junction_like_project_folder_skipped(self):
        claude = self.build()
        target = claude / "projects" / "C--work-other"
        real_lstat = os.lstat

        def fake(p, *a, **k):
            st = real_lstat(p, *a, **k)
            if Path(p) == target:
                class S:
                    st_mode = st.st_mode
                    st_file_attributes = 0x400
                return S()
            return st

        with mock.patch.object(cca_io.os, "lstat", fake):
            got = self.rel(claude, cca_parse.discover_transcripts(claude))
        self.assertFalse([g for g in got if "C--work-other" in g])
        self.assertTrue([g for g in got if "C--work-demo-api" in g])

    def test_junction_like_projects_root_gives_empty(self):
        claude = self.build()
        target = claude / "projects"
        real_lstat = os.lstat

        def fake(p, *a, **k):
            st = real_lstat(p, *a, **k)
            if Path(p) == target:
                class S:
                    st_mode = st.st_mode
                    st_file_attributes = 0x400
                return S()
            return st

        with mock.patch.object(cca_io.os, "lstat", fake):
            self.assertEqual(cca_parse.discover_transcripts(claude), [])

    def test_result_confined_under_projects(self):
        claude = self.build()
        root = (claude / "projects").resolve()
        for p in cca_parse.discover_transcripts(claude):
            p.resolve().relative_to(root)

    def test_max_files_keeps_newest_by_mtime_deterministically(self):
        claude = self.build()
        everything = cca_parse.discover_transcripts(claude)
        for i, p in enumerate(everything):
            os.utime(p, ns=(10 ** 18 + i * 10 ** 9, 10 ** 18 + i * 10 ** 9))
        newest3 = sorted(everything[-3:], key=lambda p: p.relative_to(claude).as_posix())
        self.assertEqual(cca_parse.discover_transcripts(claude, max_files=3), newest3)
        self.assertEqual(cca_parse.discover_transcripts(claude, max_files=3), newest3)

    def test_max_files_tie_break_is_by_path(self):
        claude = self.build()
        everything = cca_parse.discover_transcripts(claude)
        for p in everything:
            os.utime(p, ns=(10 ** 18, 10 ** 18))
        self.assertEqual(cca_parse.discover_transcripts(claude, max_files=2), everything[:2])

    def test_max_files_larger_than_count_returns_all(self):
        claude = self.build()
        self.assertEqual(len(cca_parse.discover_transcripts(claude, max_files=999)), 6)

    def test_max_files_zero_returns_none(self):
        claude = self.build()
        self.assertEqual(cca_parse.discover_transcripts(claude, max_files=0), [])


class EndToEndShapeTests(TmpCase):
    def test_live_session_cut_off_mid_write_does_not_double_or_lose(self):
        # Review focus 3 through io + parse: first run sees one complete line,
        # second run (after the writer finishes the line) sees only the new one.
        lines = synth.make_transcript([arec(req="r1", uuid="u1"), arec(req="r2", uuid="u2")])
        cut = lines[:-15]
        p = self.tmp / "live.jsonl"
        synth.put(p, cut)
        recs, off, errs, _ = cca_io.read_jsonl(p, 0, 10 ** 6)
        out1, _ = cca_parse.parse_transcript_records(recs)
        self.assertEqual(errs, 0)
        synth.put(p, lines)
        recs2, off2, errs2, _ = cca_io.read_jsonl(p, off, 10 ** 6)
        out2, _ = cca_parse.parse_transcript_records(recs2)
        keys = [r["key"] for r in out1 + out2]
        self.assertEqual(keys, ["r1", "r2"])
        self.assertEqual(off2, len(lines))
        self.assertEqual(errs2, 0)


if __name__ == "__main__":
    unittest.main()
