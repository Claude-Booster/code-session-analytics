"""Tests for cca_schema.validate_snapshot (stdlib schema subset checker)."""
import copy
import json
import sys
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL / "scripts"))

import cca_schema  # noqa: E402

EXAMPLE_TEXT = (
    '{"schema_version":"1.0.0","generated_at":"2026-12-05T08:00:00Z","scope":"project",'
    '"filters":{"project":{"id":"a1b2c3d4e5","label":"demo-api"},"session":null,"date_from":null,"date_to":null,"model":null},'
    '"source_provenance":{"transcript":true,"status_line":false,"hooks":false,"otel":false,'
    '"transcript_adapter":"cc-2.x","completeness":"complete"},'
    '"totals":{"sessions":3,"input_tokens":120000,"output_tokens":18000,"cache_read_tokens":90000,'
    '"cache_creation_tokens":12000,"cache_hit_ratio":0.43,"estimated_cost_usd":1.52,'
    '"estimated_cost_basis":"client-side-list-price","active_time_seconds":null,"lines_added":null,'
    '"lines_removed":null,"tool_calls":210,"tool_rejections":null,"subagent_runs":2,"errors":1,'
    '"compactions":null},'
    '"current_session":null,'
    '"series":[{"date":"2026-12-04","project_id":"a1b2c3d4e5","project_label":"demo-api",'
    '"model":"claude-sample-1","sessions":1,"input_tokens":50000,"output_tokens":7000,'
    '"cache_read_tokens":30000,"cache_creation_tokens":4000,"estimated_cost_usd":0.61}],'
    '"tool_counts":{"Read":120,"Edit":60,"Bash":30},"vendor_reported":null,"unknown_record_types":{},'
    '"parse_errors":0,"anomalies":[],'
    '"labels":{"tokens":"derived","cost":"estimated","vendor_reported":"reported"},'
    '"notes":["cost is a client-side list-price estimate, not billed",'
    '"transcript metrics are derived and best-effort"]}'
)


def example():
    return json.loads(EXAMPLE_TEXT)


class ValidateSnapshotTests(unittest.TestCase):
    def test_example_is_valid(self):
        self.assertEqual(cca_schema.validate_snapshot(example()), [])

    def test_non_object(self):
        self.assertTrue(cca_schema.validate_snapshot([]))
        self.assertTrue(cca_schema.validate_snapshot("x"))
        self.assertTrue(cca_schema.validate_snapshot(None))

    def test_unknown_keys_ignored(self):
        obj = example()
        obj["future_key"] = {"a": 1}
        obj["totals"]["new_metric"] = 5
        obj["series"][0]["extra"] = "x"
        obj["source_provenance"]["more"] = True
        self.assertEqual(cca_schema.validate_snapshot(obj), [])

    def test_schema_version_mismatch_reported(self):
        obj = example()
        obj["schema_version"] = "2.0.0"
        errs = cca_schema.validate_snapshot(obj)
        self.assertEqual(len(errs), 1)
        self.assertIn("schema_version", errs[0])
        self.assertIn("mismatch", errs[0])

    def test_schema_version_missing(self):
        obj = example()
        del obj["schema_version"]
        errs = cca_schema.validate_snapshot(obj)
        self.assertTrue(any("schema_version" in e for e in errs))

    def test_missing_required_key(self):
        for key in ("totals", "series", "notes", "labels", "anomalies"):
            obj = example()
            del obj[key]
            errs = cca_schema.validate_snapshot(obj)
            self.assertTrue(any(key in e for e in errs), key)

    def test_missing_nested_required(self):
        obj = example()
        del obj["totals"]["input_tokens"]
        errs = cca_schema.validate_snapshot(obj)
        self.assertTrue(any("totals.input_tokens" in e for e in errs))

    def test_wrong_types(self):
        obj = example()
        obj["totals"]["sessions"] = "3"
        obj["parse_errors"] = 1.5
        obj["series"][0]["model"] = 7
        errs = cca_schema.validate_snapshot(obj)
        self.assertTrue(any("totals.sessions" in e for e in errs))
        self.assertTrue(any("parse_errors" in e for e in errs))
        self.assertTrue(any("series[0].model" in e for e in errs))

    def test_bool_is_not_integer(self):
        obj = example()
        obj["totals"]["sessions"] = True
        errs = cca_schema.validate_snapshot(obj)
        self.assertTrue(any("totals.sessions" in e for e in errs))

    def test_integer_accepted_as_number(self):
        obj = example()
        obj["totals"]["estimated_cost_usd"] = 2
        self.assertEqual(cca_schema.validate_snapshot(obj), [])

    def test_null_allowed_where_declared(self):
        obj = example()
        obj["totals"]["cache_hit_ratio"] = None
        obj["totals"]["estimated_cost_usd"] = None
        obj["series"][0]["estimated_cost_usd"] = None
        obj["series"][0]["date"] = None
        self.assertEqual(cca_schema.validate_snapshot(obj), [])

    def test_null_rejected_where_not_declared(self):
        obj = example()
        obj["totals"]["input_tokens"] = None
        errs = cca_schema.validate_snapshot(obj)
        self.assertTrue(any("totals.input_tokens" in e for e in errs))

    def test_minimum(self):
        obj = example()
        obj["totals"]["output_tokens"] = -1
        errs = cca_schema.validate_snapshot(obj)
        self.assertTrue(any("totals.output_tokens" in e for e in errs))

    def test_enum(self):
        obj = example()
        obj["scope"] = "galaxy"
        obj["source_provenance"]["completeness"] = "maybe"
        errs = cca_schema.validate_snapshot(obj)
        self.assertTrue(any(e.startswith("scope") for e in errs))
        self.assertTrue(any("completeness" in e for e in errs))

    def test_tool_counts_map_values_typed(self):
        obj = example()
        obj["tool_counts"]["Bash"] = "many"
        errs = cca_schema.validate_snapshot(obj)
        self.assertTrue(any("tool_counts.Bash" in e for e in errs))

    def test_anomaly_items(self):
        obj = example()
        obj["anomalies"] = [
            {"session_id": "s1", "project_id": "a1b2c3d4e5", "kind": "cost", "value": 3.5, "threshold": 1.0}
        ]
        self.assertEqual(cca_schema.validate_snapshot(obj), [])
        obj["anomalies"][0]["kind"] = "nonsense"
        errs = cca_schema.validate_snapshot(obj)
        self.assertTrue(any("anomalies[0].kind" in e for e in errs))

    def test_array_items_checked(self):
        obj = example()
        obj["notes"] = ["ok", 5]
        errs = cca_schema.validate_snapshot(obj)
        self.assertTrue(any("notes[1]" in e for e in errs))

    def test_errors_do_not_echo_values(self):
        obj = example()
        canary = "SECRET" + "-CANARY"
        obj["totals"]["sessions"] = canary
        obj["scope"] = canary
        errs = cca_schema.validate_snapshot(obj)
        self.assertTrue(errs)
        self.assertFalse(any(canary in e for e in errs))

    def test_input_not_mutated(self):
        obj = example()
        before = copy.deepcopy(obj)
        cca_schema.validate_snapshot(obj)
        self.assertEqual(obj, before)

    def test_schema_file_loads_and_has_version_const(self):
        schema = cca_schema.load_schema()
        self.assertEqual(schema["properties"]["schema_version"]["const"], "1.0.0")

    def test_series_rows_are_flat_scalars(self):
        schema = cca_schema.load_schema()
        props = schema["properties"]["series"]["items"]["properties"]
        for name, spec in props.items():
            types = spec["type"] if isinstance(spec["type"], list) else [spec["type"]]
            self.assertFalse({"object", "array"} & set(types), name)

    def test_ascii_only_schema(self):
        raw = (SKILL / "schemas" / "analytics_snapshot.schema.json").read_bytes()
        raw.decode("ascii")

    def test_required_keys_enforced_in_blocks(self):
        obj = example()
        del obj["filters"]["session"]
        self.assertTrue(any("filters.session" in e for e in cca_schema.validate_snapshot(obj)))
        cur = {"session_id": "s", "project_id": None, "project_label": None, "branch": None,
               "model": None, "started_at": None, "last_at": None, "input_tokens": 0,
               "output_tokens": 0, "cache_read_tokens": 0, "cache_creation_tokens": 0,
               "cache_hit_ratio": None, "estimated_cost_usd": None, "tool_calls": 0, "errors": 0,
               "subagent_runs": 0, "context_used_pct": None, "context_window_size": None}
        obj = example()
        obj["current_session"] = dict(cur)
        self.assertEqual(cca_schema.validate_snapshot(obj), [])
        for key in cur:
            broken = example()
            broken["current_session"] = {k: v for k, v in cur.items() if k != key}
            errs = cca_schema.validate_snapshot(broken)
            self.assertTrue(any("current_session.%s" % key in e for e in errs), key)
        vendor = {"cost_usd": 1.0, "lines_added": 1, "lines_removed": 0, "duration_ms": 5,
                  "sessions": 1, "source": "cost-state"}
        obj = example()
        obj["vendor_reported"] = dict(vendor)
        self.assertEqual(cca_schema.validate_snapshot(obj), [])
        for key in vendor:
            broken = example()
            broken["vendor_reported"] = {k: v for k, v in vendor.items() if k != key}
            errs = cca_schema.validate_snapshot(broken)
            self.assertTrue(any("vendor_reported.%s" % key in e for e in errs), key)
        obj = example()
        obj["vendor_reported"] = dict(vendor, duration_ms=12.5)
        self.assertTrue(cca_schema.validate_snapshot(obj))


if __name__ == "__main__":
    unittest.main()
