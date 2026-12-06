"""Transcript and ledger adapters: raw JSON records to normalized metadata.

Only counts, ids and short names leave this module. Message text, tool inputs
and tool results are never copied.
"""

import datetime
import hashlib
import math
import re
import unicodedata
from pathlib import Path

import cca_io

MAX_TOKEN_VALUE = 10 ** 12
MAX_NAME_LEN = 100
MAX_PATH_LEN = 4096
MAX_UNKNOWN_TYPES = 200
MAX_TYPE_LEN = 64

KNOWN_IGNORED_TYPES = frozenset([
    "user", "attachment", "system", "queue-operation", "file-history-snapshot",
    "file-history-delta", "ai-title", "custom-title", "last-prompt", "mode",
    "agent-name", "pr-link", "tools-used", "session-owner", "api-request",
    "api-request-blob", "api-request-shape", "atis-latch", "cost-state", "assistant",
])

USAGE_FIELDS = (
    ("input", "input_tokens"),
    ("output", "output_tokens"),
    ("cache_read", "cache_read_input_tokens"),
    ("cache_creation", "cache_creation_input_tokens"),
)

_TS_RE = (
    r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?)?"
    r"(Z|[+-]\d{2}(?::?\d{2})?)?$"
)
_TYPE_SAFE = r"[^A-Za-z0-9_.:-]"
_DRIVE = r"^[A-Za-z]:"


def adapter_for(version):
    """cc-2.x for versions starting 2., otherwise unknown."""
    if isinstance(version, str) and version.startswith("2."):
        return "cc-2.x"
    return "unknown"


# ---------------------------------------------------------------- helpers

def _clean(value, cap=MAX_NAME_LEN):
    """A str without control characters, capped; None when not a usable str."""
    if not isinstance(value, str):
        return None
    out = "".join("?" if unicodedata.category(ch).startswith("C") else ch for ch in value[:cap])
    return out or None


def _norm_ts(value):
    """ISO 8601 text to YYYY-MM-DDTHH:MM:SSZ (UTC), parsed manually; None if bad."""
    if not isinstance(value, str):
        return None
    m = re.match(_TS_RE, value.strip())
    if not m:
        return None
    year, month, day, hour, minute, second, zone = m.groups()
    try:
        moment = datetime.datetime(int(year), int(month), int(day), int(hour or 0),
                                   int(minute or 0), int(second or 0))
        if zone and zone != "Z":
            digits = zone[1:].replace(":", "")
            off_h, off_m = int(digits[:2]), int(digits[2:4] or 0)
            if off_h > 23 or off_m > 59:
                return None
            delta = datetime.timedelta(hours=off_h, minutes=off_m)
            moment = moment - delta if zone[0] == "+" else moment + delta
        return moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OverflowError):
        return None


def _count(source, name):
    """(value, error) for a token field: missing is 0, bad is 0 plus an error."""
    if name not in source or source[name] is None:
        return 0, 0
    v = source[name]
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        return 0, 1
    return min(v, MAX_TOKEN_VALUE), 0


def _opt_int(v):
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        return None
    return min(v, MAX_TOKEN_VALUE)


def _opt_float(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    if not math.isfinite(f) or f < 0:
        return None
    return f


def _blocks(message):
    content = message.get("content") if isinstance(message, dict) else None
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def _type_label(value):
    if not isinstance(value, str) or not value:
        return "(none)"
    return re.sub(_TYPE_SAFE, "?", value[:MAX_TYPE_LEN])


def _sid(value):
    return _clean(value, 200) or "unknown"


# ------------------------------------------------------ privacy helpers

def normalize_cwd(cwd):
    """Stable path text: both separators split, trailing ones dropped, joined
    with "/"; Windows paths (drive letter or backslash) are casefolded."""
    if not isinstance(cwd, str):
        return ""
    text = cwd[:MAX_PATH_LEN]
    windows = bool(re.match(_DRIVE, text)) or "\\" in text
    parts = [p for p in re.split(r"[\\/]+", text) if p]
    joined = "/".join(parts)
    if text[:1] in ("/", "\\") and not re.match(_DRIVE, text):
        joined = "/" + joined
    return joined.casefold() if windows else joined


def project_id_of(cwd):
    """First 10 hex of SHA-256 of the normalized cwd (pseudonymous, not anonymous)."""
    return hashlib.sha256(normalize_cwd(cwd).encode("utf-8", "replace")).hexdigest()[:10]


def project_label_of(cwd):
    """Last path component (original case), or "home" for a user's home folder."""
    if not normalize_cwd(cwd):
        return "unknown"
    parts = [p for p in re.split(r"[\\/]+", cwd[:MAX_PATH_LEN]) if p]
    if not parts:
        return "root"
    if len(parts) >= 2 and parts[-2].casefold() in ("users", "home"):
        return "home"  # the home folder itself: its name is the user name
    return _clean(parts[-1]) or "root"


# ------------------------------------------------------------ transcript

def agent_id_from_path(path):
    """Subagent id from a file under a subagents folder (agent- prefix dropped)."""
    p = Path(path)
    if p.parent.name != "subagents":
        return None
    stem = p.stem
    return (stem[6:] if stem.startswith("agent-") else stem) or None


def _fallback_key(ts, model, tokens):
    seed = "%s|%s|%s" % (ts, model, "|".join(str(t) for t in tokens))
    return "h-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


def parse_transcript_records(records, agent_hint=None):
    """Normalize transcript records.

    Returns (normalized, meta). One normalized record per (session, key): the
    last usage wins, tool names are the union over the key's records (by
    tool_use id). meta holds unknown_types, vendor_cost (last per session),
    tool_error_ids {session: [id]}, parse_errors and adapter.
    """
    unknown = {}
    errors = 0
    by_key = {}
    order = []
    vendor = {}
    error_ids = {}
    versions_ok = True
    hint = _clean(agent_hint, 200) if isinstance(agent_hint, str) else None

    for rec in records:
        if not isinstance(rec, dict):
            continue
        rtype = rec.get("type")
        if rtype == "assistant":
            message = rec.get("message")
            usage = message.get("usage") if isinstance(message, dict) else None
            if not isinstance(usage, dict):
                continue
            model = _clean(message.get("model"))
            if model == "<synthetic>":
                continue
            counts = {}
            for name, field in USAGE_FIELDS:
                counts[name], bad = _count(usage, field)
                errors += bad
            session = _sid(rec.get("sessionId"))
            ts = _norm_ts(rec.get("timestamp"))
            key = None
            for cand in (message.get("id"), rec.get("requestId"), rec.get("uuid")):
                if isinstance(cand, str) and cand:
                    key = cand[:200]
                    break
            if key is None:
                key = _fallback_key(ts, model, [counts[n] for n, _ in USAGE_FIELDS])
            version = _clean(rec.get("version"), 40)
            if adapter_for(version) == "unknown":
                versions_ok = False
            sidechain = rec.get("isSidechain") is True
            agent = _clean(rec.get("agentId"), 200)
            if agent is None and sidechain:
                agent = hint
            slot = by_key.get((session, key))
            if slot is None:
                slot = {"tools": [], "ids": []}
                by_key[(session, key)] = slot
                order.append((session, key))
            for n, block in enumerate(_blocks(message)):
                if block.get("type") != "tool_use":
                    continue
                name = _clean(block.get("name"))
                if name is None:
                    continue
                tid = _clean(block.get("id"), 200) or "noid:%s:%d" % (_clean(rec.get("uuid"), 60) or "-", n)
                if tid not in slot["ids"]:
                    slot["ids"].append(tid)
                    slot["tools"].append(name)
            prev = slot.get("rec")
            cwd = _clean(rec.get("cwd"), MAX_PATH_LEN)
            slot["rec"] = {
                "session_id": session,
                "key": key,
                "ts": ts,
                "cwd": cwd or (prev["cwd"] if prev else None),
                "branch": _clean(rec.get("gitBranch"), 200) or (prev["branch"] if prev else None),
                "model": model,
                "input": counts["input"],
                "output": counts["output"],
                "cache_read": counts["cache_read"],
                "cache_creation": counts["cache_creation"],
                "sidechain": sidechain,
                "version": version or (prev["version"] if prev else None),
                "source": "transcript",
                "agent_id": agent or (prev["agent_id"] if prev else None),
            }
        elif rtype == "user":
            session = _sid(rec.get("sessionId"))
            for block in _blocks(rec.get("message")):
                tid = block.get("tool_use_id")
                if (block.get("type") == "tool_result" and block.get("is_error") is True
                        and isinstance(tid, str) and tid):
                    bucket = error_ids.setdefault(session, [])
                    tid = _clean(tid, MAX_NAME_LEN)
                    if tid not in bucket:
                        bucket.append(tid)
        elif rtype == "cost-state":
            vendor[_sid(rec.get("sessionId"))] = {
                "total_cost_usd": _opt_float(rec.get("totalCostUSD")),
                "lines_added": _opt_int(rec.get("totalLinesAdded")),
                "lines_removed": _opt_int(rec.get("totalLinesRemoved")),
                "duration_ms": _opt_int(rec.get("totalDuration")),
            }
        elif rtype not in KNOWN_IGNORED_TYPES:
            label = _type_label(rtype)
            if label not in unknown and len(unknown) >= MAX_UNKNOWN_TYPES:
                label = "(other)"
            unknown[label] = unknown.get(label, 0) + 1

    out = []
    for ident in order:
        slot = by_key[ident]
        row = slot["rec"]
        row["tools"] = slot["tools"]
        row["tool_use_ids"] = slot["ids"]
        out.append(row)
    meta = {
        "unknown_types": unknown,
        "vendor_cost": [dict(session_id=s, **v) for s, v in vendor.items()],
        "tool_error_ids": error_ids,
        "parse_errors": errors,
        "adapter": "cc-2.x" if versions_ok else "unknown",
    }
    return out, meta


# ---------------------------------------------------------------- ledgers

def _scalar_tree(value, depth=0):
    """Copy only numbers (and nested dicts of numbers), depth limited."""
    if depth > 2 or not isinstance(value, dict):
        return None
    out = {}
    for k, v in value.items():
        name = _clean(k, 40) if isinstance(k, str) else None
        if name is None:
            continue
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)) and math.isfinite(v):
            out[name] = v
        elif isinstance(v, dict):
            sub = _scalar_tree(v, depth + 1)
            if sub:
                out[name] = sub
    return out or None


def _dict(value):
    return value if isinstance(value, dict) else {}


def parse_ledger_records(records, kind):
    """Parse status-line or hook ledger lines.

    Returns ([], meta). Ledgers are cumulative or event streams: nothing is
    summed here and no token records are produced. meta for statusline:
    statusline_latest {session: latest values}. meta for hooks:
    hook_tool_counts {tool: n} and hook_events {event: n}. Both carry
    parse_errors.
    """
    if kind not in ("statusline", "hooks"):
        raise ValueError("kind must be statusline or hooks")
    errors = 0
    if kind == "statusline":
        latest = {}
        for rec in records:
            if not isinstance(rec, dict) or not isinstance(rec.get("session_id"), str) \
                    or not rec.get("session_id"):
                errors += 1
                continue
            cost = _dict(rec.get("cost"))
            ctx = _dict(rec.get("context_window"))
            pct = _opt_float(ctx.get("used_percentage"))
            latest[_sid(rec["session_id"])] = {
                "context_used_pct": pct,
                "context_window_size": _opt_int(ctx.get("context_window_size")),
                "cost_usd": _opt_float(cost.get("total_cost_usd")),
                "lines_added": _opt_int(cost.get("total_lines_added")),
                "lines_removed": _opt_int(cost.get("total_lines_removed")),
                "rate_limits": _scalar_tree(rec.get("rate_limits")),
            }
        return [], {"statusline_latest": latest, "parse_errors": errors}

    tool_counts = {}
    events = {}
    for rec in records:
        if not isinstance(rec, dict):
            errors += 1
            continue
        event = _clean(rec.get("hook_event_name"))
        if event is None:
            errors += 1
            continue
        events[event] = events.get(event, 0) + 1
        tool = _clean(rec.get("tool_name"))
        if tool is not None and event != "PreToolUse":
            tool_counts[tool] = tool_counts.get(tool, 0) + 1
    return [], {"hook_tool_counts": tool_counts, "hook_events": events, "parse_errors": errors}


# -------------------------------------------------------------- discovery

def _rel_key(path, claude_dir):
    try:
        return path.relative_to(claude_dir).as_posix()
    except ValueError:
        return path.as_posix()


def discover_transcripts(claude_dir, max_files=None):
    """Sorted transcript files under claude_dir/projects, skipping links.

    Patterns: projects/*/*.jsonl, projects/*/*/*.jsonl and
    projects/*/*/subagents/*.jsonl. With max_files, keeps the newest files by
    (mtime_ns desc, relative path) and returns them sorted by path.
    """
    claude_dir = Path(claude_dir)
    root = claude_dir / "projects"
    if not root.is_dir() or cca_io.is_link_like(root):
        return []
    real_root = root.resolve()
    found = {}
    for pattern in ("*/*.jsonl", "*/*/*.jsonl", "*/*/subagents/*.jsonl"):
        for path in root.glob(pattern):
            if path in found:
                continue
            chain = [path]
            chain.extend(p for p in path.parents if p != root and root in p.parents)
            if any(cca_io.is_link_like(p) for p in chain) or not path.is_file():
                continue
            try:
                path.resolve().relative_to(real_root)
                mtime = path.stat().st_mtime_ns
            except (ValueError, OSError):
                continue
            found[path] = mtime
    items = sorted(found.items(), key=lambda kv: (-kv[1], _rel_key(kv[0], claude_dir)))
    if max_files is not None:
        items = items[:max(int(max_files), 0)]
    return sorted((p for p, _ in items), key=lambda p: _rel_key(p, claude_dir))
