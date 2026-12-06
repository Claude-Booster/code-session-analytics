"""Synthetic data builders shared by all tests.

Everything here is fake: project demo-api, branch feature/demo, model
claude-sample-1. Nothing is read from real transcripts. Hostile strings are
assembled from fragments at call time so no hostile literal sits in a file.
"""

import json
from pathlib import Path

DEFAULT_VERSION = "2.1.0"


def put(path, data):
    """Write bytes (or ASCII text) to path; the one place tests write files."""
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode("ascii"))


def make_transcript(records):
    """Serialise records to JSONL bytes, one line per item, newline terminated.

    A dict becomes one compact JSON line. A bytes or str item is written as a
    raw line (used for garbage lines); a trailing newline is added if missing.
    """
    out = bytearray()
    for item in records:
        if isinstance(item, dict):
            line = json.dumps(item, separators=(",", ":")).encode("utf-8")
        elif isinstance(item, str):
            line = item.encode("utf-8")
        else:
            line = bytes(item)
        out += line
        if not line.endswith(b"\n"):
            out += b"\n"
    return bytes(out)


def assistant_rec(session_id, req_id, uuid, model, input, output, cache_read,
                  cache_creation, ts, cwd, branch, tools=(), sidechain=False, *,
                  message_id=None, request_id=None, tool_ids=None, agent_id=None):
    """One assistant transcript record with usage.

    message.id is message_id, or req_id when message_id is None; requestId is
    request_id, or req_id when request_id is None. Records built with the same
    req_id therefore share one API response. Each entry of tools is a tool
    name or a (name, tool_use_id) pair; tool_ids (optional, parallel to tools)
    sets the ids, otherwise they are derived from uuid and position.
    agent_id, when given, is stored as agentId.
    """
    content = [{"type": "text", "text": "synthetic assistant text"}]
    for i, tool in enumerate(tools):
        if isinstance(tool, (tuple, list)):
            name, tid = tool[0], tool[1]
        else:
            name = tool
            tid = tool_ids[i] if tool_ids is not None else "toolu_%s_%d" % (uuid, i)
        content.append({"type": "tool_use", "id": tid, "name": name,
                        "input": {"note": "synthetic input"}})
    rec = {
        "type": "assistant",
        "sessionId": session_id,
        "uuid": uuid,
        "parentUuid": None,
        "isSidechain": bool(sidechain),
        "timestamp": ts,
        "cwd": cwd,
        "gitBranch": branch,
        "version": DEFAULT_VERSION,
        "requestId": req_id if request_id is None else request_id,
        "message": {
            "id": req_id if message_id is None else message_id,
            "model": model,
            "role": "assistant",
            "content": content,
            "usage": {
                "input_tokens": input,
                "output_tokens": output,
                "cache_read_input_tokens": cache_read,
                "cache_creation_input_tokens": cache_creation,
            },
        },
    }
    if agent_id is not None:
        rec["agentId"] = agent_id
    return rec


def tool_result_block(tool_use_id, is_error=False):
    """A tool_result content block (no real result text)."""
    return {"type": "tool_result", "tool_use_id": tool_use_id,
            "content": "synthetic result", "is_error": bool(is_error)}


def user_rec(session_id, uuid, tool_error_ids=()):
    """A user record whose content holds one errored tool_result per id."""
    content = [{"type": "text", "text": "synthetic user text"}]
    for tid in tool_error_ids:
        content.append(tool_result_block(tid, True))
    return {
        "type": "user",
        "sessionId": session_id,
        "uuid": uuid,
        "parentUuid": None,
        "isSidechain": False,
        "timestamp": "2026-12-04T10:00:00.000Z",
        "cwd": "/work/demo-api",
        "version": DEFAULT_VERSION,
        "message": {"role": "user", "content": content},
    }


def cost_state_rec(session_id, total_cost_usd, lines_added=0, lines_removed=0,
                   duration_ms=0):
    """A cost-state record (vendor-reported totals)."""
    return {"type": "cost-state", "sessionId": session_id,
            "totalCostUSD": total_cost_usd, "totalLinesAdded": lines_added,
            "totalLinesRemoved": lines_removed, "totalDuration": duration_ms}


def write_claude_dir(root, projects):
    """Build a synthetic claude dir under root and return it (root/.claude).

    projects maps an encoded project folder name to a dict of relative file
    names to content. A relative name may contain "/" for nested folders, for
    example "sess1/subagents/agent-a1.jsonl". Content is a list of records
    (passed to make_transcript) or raw bytes.
    """
    claude_dir = Path(root) / ".claude"
    proj_root = claude_dir / "projects"
    proj_root.mkdir(parents=True, exist_ok=True)
    for enc, files in projects.items():
        for rel, content in files.items():
            target = proj_root / enc / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, (bytes, bytearray)):
                put(target, bytes(content))
            else:
                put(target, make_transcript(content))
    return claude_dir


def status_line(session_id="s1", context_used_pct=None, context_window_size=None,
                cost_usd=None, lines_added=None, lines_removed=None,
                rate_limits=None, model="claude-sample-1", ts=None):
    """One status-line ledger line (official nested field names), as a dict."""
    line = {"session_id": session_id, "model": {"id": model}}
    if ts is not None:
        line["ts"] = ts
    cost = {}
    if cost_usd is not None:
        cost["total_cost_usd"] = cost_usd
    if lines_added is not None:
        cost["total_lines_added"] = lines_added
    if lines_removed is not None:
        cost["total_lines_removed"] = lines_removed
    if cost:
        line["cost"] = cost
    ctx = {}
    if context_used_pct is not None:
        ctx["used_percentage"] = context_used_pct
    if context_window_size is not None:
        ctx["context_window_size"] = context_window_size
    if ctx:
        line["context_window"] = ctx
    if rate_limits is not None:
        line["rate_limits"] = rate_limits
    return line


def hook_line(session_id="s1", event="PostToolUse", tool_name=None, ts=None):
    """One hook ledger line, as a dict."""
    line = {"hook_event_name": event, "session_id": session_id}
    if tool_name is not None:
        line["tool_name"] = tool_name
    if ts is not None:
        line["ts"] = ts
    return line


def hostile_names():
    """HTML and script style strings, assembled from fragments (no null bytes)."""
    tag = "scr" + "ipt"
    ev = "on" + "error"
    return [
        "<" + tag + ">alert(1)</" + tag + ">",
        "\"><img src=x " + ev + "=alert(1)>",
        "<svg on" + "load=alert(1)>",
        "java" + tag + ":alert(1)",
        "</title><" + tag + ">x</" + tag + ">",
        "<b>bold</b> &amp; 'quote' \"dq\"",
        "{{7*7}} ${7*7}",
        "<style>body{display:none}</style>",
    ]


def hostile_control_names():
    """Names with control characters and a very long name (generated in memory)."""
    return ["demo\x00api", "demo\x1bapi\x07", "line1\nline2", "N" * 5000]


def secret_looking():
    """Fake secret-looking strings, assembled from fragments."""
    return ["sk-" + "synthetic-" + "0" * 24, "gh" + "p_" + "A" * 30,
            "AKIA" + "SYNTHETIC00000000"]
