"""Hand-built example snapshots used by the dashboard tests and the README graphics.

These are plain dicts that follow the pinned snapshot shape (plan, ADDENDUM A6 and A14.4).
All names are fake. Nothing here reads a file.
"""

import copy

_BASE = {
    "schema_version": "1.0.0",
    "generated_at": "2026-12-05T08:00:00Z",
    "scope": "project",
    "filters": {
        "project": {"id": "a1b2c3d4e5", "label": "demo-api"},
        "session": None,
        "date_from": None,
        "date_to": None,
        "model": None,
    },
    "source_provenance": {
        "transcript": True,
        "status_line": False,
        "hooks": False,
        "otel": False,
        "transcript_adapter": "cc-2.x",
        "completeness": "complete",
    },
    "totals": {
        "sessions": 3,
        "input_tokens": 120000,
        "output_tokens": 18000,
        "cache_read_tokens": 90000,
        "cache_creation_tokens": 12000,
        "cache_hit_ratio": 0.43,
        "estimated_cost_usd": 1.52,
        "estimated_cost_basis": "client-side-list-price",
        "active_time_seconds": None,
        "lines_added": None,
        "lines_removed": None,
        "tool_calls": 210,
        "tool_rejections": None,
        "subagent_runs": 2,
        "errors": 1,
        "compactions": None,
    },
    "current_session": None,
    "series": [],
    "tool_counts": {"Read": 120, "Edit": 60, "Bash": 30},
    "model_totals": {
        "claude-sample-1": {
            "input": 120000,
            "output": 18000,
            "cache_read": 90000,
            "cache_creation": 12000,
            "estimated_cost_usd": 1.52,
        }
    },
    "vendor_reported": None,
    "hook_tool_counts": None,
    "unknown_record_types": {},
    "parse_errors": 0,
    "anomalies": [],
    "labels": {"tokens": "derived", "cost": "estimated", "vendor_reported": "reported"},
    "notes": [
        "cost is a client-side list-price estimate, not billed",
        "transcript metrics are derived and best-effort",
    ],
}


def _series():
    rows = []
    shape = [
        (4000, 600, 2500, 300), (9000, 1400, 6000, 700), (15000, 2200, 11000, 1200),
        (6000, 900, 4000, 400), (22000, 3100, 17000, 1800), (12000, 1800, 9000, 900),
        (18000, 2700, 14000, 1500), (8000, 1200, 5500, 600), (26000, 3800, 20000, 2100),
    ]
    for i, (inp, out, cr, cc) in enumerate(shape):
        rows.append({
            "date": "2026-11-%02d" % (22 + i) if i < 9 else None,
            "project_id": "a1b2c3d4e5",
            "project_label": "demo-api",
            "model": "claude-sample-1",
            "sessions": 1,
            "input_tokens": inp,
            "output_tokens": out,
            "cache_read_tokens": cr,
            "cache_creation_tokens": cc,
            "estimated_cost_usd": round((inp * 3 + out * 15 + cr * 0.3 + cc * 3.75) / 1e6, 2),
        })
    return rows


def example_snapshot(scope="project"):
    snap = copy.deepcopy(_BASE)
    snap["scope"] = scope
    snap["series"] = _series()
    if scope == "all":
        snap["filters"]["project"] = None
        snap["totals"]["sessions"] = 11
        snap["totals"]["estimated_cost_usd"] = 14.87
        snap["totals"]["tool_calls"] = 880
    if scope == "current":
        snap["totals"]["sessions"] = 1
        snap["totals"]["estimated_cost_usd"] = 0.41
        snap["current_session"] = {
            "session_id": "sess-demo-0001",
            "project_id": "a1b2c3d4e5",
            "project_label": "demo-api",
            "branch": "feature/demo",
            "model": "claude-sample-1",
            "started_at": "2026-12-05T07:10:00Z",
            "last_at": "2026-12-05T07:52:00Z",
            "input_tokens": 41000,
            "output_tokens": 6200,
            "cache_read_tokens": 33000,
            "cache_creation_tokens": 4100,
            "cache_hit_ratio": 0.45,
            "estimated_cost_usd": 0.41,
            "tool_calls": 64,
            "errors": 0,
            "subagent_runs": 1,
            "context_used_pct": 76,
            "context_window_size": 200000,
        }
    return snap


def anomaly_snapshot():
    snap = example_snapshot("all")
    snap["anomalies"] = [
        {"session_id": "sess-demo-0007", "project_id": "a1b2c3d4e5", "kind": "cost",
         "value": 6.2, "threshold": 3.1},
        {"session_id": "sess-demo-0003", "project_id": "a1b2c3d4e5", "kind": "cache",
         "value": 0.12, "threshold": 0.3},
        {"session_id": "sess-demo-0009", "project_id": "ffeeddccbb", "kind": "tool_errors",
         "value": 0.31, "threshold": 0.25},
    ]
    return snap


def empty_snapshot(scope="project"):
    snap = copy.deepcopy(_BASE)
    snap["scope"] = scope
    snap["totals"] = {k: (0 if k in ("sessions", "input_tokens", "output_tokens",
                                       "cache_read_tokens", "cache_creation_tokens",
                                       "tool_calls", "subagent_runs", "errors") else None)
                      for k in _BASE["totals"]}
    snap["totals"]["estimated_cost_basis"] = "client-side-list-price"
    snap["tool_counts"] = {}
    snap["model_totals"] = {}
    return snap


def partial_snapshot():
    snap = example_snapshot("project")
    snap["source_provenance"]["completeness"] = "partial"
    snap["notes"] = snap["notes"] + ["1 model had no price entry, so its cost is not included"]
    return snap


def hostile_snapshot(names):
    """Put every hostile string from tests.synth.hostile_names() into every label field."""
    snap = example_snapshot("project")
    first = names[0]
    snap["filters"]["project"] = {"id": "a1b2c3d4e5", "label": first}
    for i, row in enumerate(snap["series"]):
        row["project_label"] = names[i % len(names)]
        row["model"] = names[(i + 1) % len(names)]
    snap["tool_counts"] = {names[i % len(names)]: 10 + i for i in range(len(names))}
    snap["model_totals"] = {n: dict(_BASE["model_totals"]["claude-sample-1"]) for n in names}
    snap["notes"] = list(names)
    snap["current_session"] = {
        "session_id": names[0], "project_id": "a1b2c3d4e5", "project_label": names[0],
        "branch": names[-1], "model": names[1 % len(names)], "started_at": names[0],
        "last_at": names[0], "input_tokens": 1, "output_tokens": 1, "cache_read_tokens": 1,
        "cache_creation_tokens": 1, "cache_hit_ratio": 0.5, "estimated_cost_usd": 0.01,
        "tool_calls": 1, "errors": 0, "subagent_runs": 0, "context_used_pct": 10,
        "context_window_size": 200000,
    }
    snap["anomalies"] = [{"session_id": names[0], "project_id": names[0], "kind": "cost",
                          "value": 1.0, "threshold": 0.5}]
    return snap
