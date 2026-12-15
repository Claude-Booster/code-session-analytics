"""Aggregation for Code Session Analytics: index merge, cost estimate, snapshot.

Pure functions over plain dicts. This module never opens files except the two
small read-only helpers load_prices and load_limits (binary read, no writes).
Nothing here stores prompt, response or file content, and the index never holds
a raw working directory: records keep only a project id (a short hash) and a
project label.
"""
import hashlib
import json
import math
import re
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

from cca_parse import adapter_for, project_id_of, project_label_of

SCHEMA_VERSION = "1.0.0"
COST_BASIS = "client-side-list-price"
SCOPES = ("current", "project", "all")
MAX_TOKEN_VALUE = 10 ** 12
MAX_TEXT = 120
UNKNOWN_MODEL_NOTE_LIMIT = 5

DEFAULT_LIMITS = {
    "max_files": 5000,
    "max_bytes_per_file": 268435456,
    "max_line_bytes": 4194304,
    "max_series_rows": 5000,
    "retention_days": 180,
    "max_index_records": 50000,
}

_PRICE_FIELDS = ("input", "output", "cache_read", "cache_creation")
_ID_PAT = r"^[0-9a-f]{10}$"
_DATE_PAT = r"^\d{4}-\d{2}-\d{2}$"
_TS_PAT = (
    r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d{1,9}))?)?)?"
    r"\s*(Z|z|[+-]\d{2}(?::?\d{2})?)?$"
)


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _token(value):
    """Non-negative integer token count, clamped; anything else is 0."""
    if _is_int(value) and value >= 0:
        return min(value, MAX_TOKEN_VALUE)
    return 0


def _cap(text):
    if not isinstance(text, str):
        return None
    return text[:MAX_TEXT]


def _num(value):
    """A finite non-negative number or None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value < 0:
        return None
    return value


def _short_hash(text, length=6):
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:length]


def parse_ts(text):
    """Parse an ISO 8601 text to a naive UTC datetime, or None.

    Handles a trailing Z, +HH:MM / -HH:MM / +HHMM / +HH offsets, optional
    seconds and fractions, and date-only text. Text without an offset is read
    as UTC. Implemented by hand so Python 3.10 behaves like later versions.
    """
    if not isinstance(text, str):
        return None
    match = re.match(_TS_PAT, text.strip())
    if not match:
        return None
    year, month, day, hour, minute, second, frac, zone = match.groups()
    try:
        micro = int((frac or "0")[:6].ljust(6, "0"))
        moment = datetime(int(year), int(month), int(day), int(hour or 0),
                          int(minute or 0), int(second or 0), micro)
        if zone and zone not in ("Z", "z"):
            digits = zone[1:].replace(":", "")
            hours = int(digits[:2])
            minutes = int(digits[2:4] or 0)
            if hours > 23 or minutes > 59:
                return None
            delta = timedelta(hours=hours, minutes=minutes)
            moment = moment - delta if zone[0] == "+" else moment + delta
        return moment
    except (ValueError, OverflowError):
        return None


def _canon_ts(moment):
    # Format by hand: strftime("%Y") is not zero-padded on Linux for years < 1000,
    # which would break the text ordering that _ts_key and prune_index rely on.
    text = "%04d-%02d-%02dT%02d:%02d:%02d" % (
        moment.year, moment.month, moment.day, moment.hour, moment.minute, moment.second)
    if moment.microsecond:
        text += ".%06d" % moment.microsecond
    return text + "Z"


def _ts_key(ts):
    """Sort key for canonical timestamps (fractions padded so text order is time order)."""
    if not ts:
        return ""
    return ts if "." in ts else ts[:-1] + ".000000Z"


def _date_of(ts):
    moment = parse_ts(ts)
    return "%04d-%02d-%02d" % (moment.year, moment.month, moment.day) if moment else None


def _check_date(value, name):
    if value is None:
        return None
    if not isinstance(value, str) or not re.match(_DATE_PAT, value):
        raise ValueError("%s must be YYYY-MM-DD" % name)
    try:
        date(int(value[:4]), int(value[5:7]), int(value[8:10]))
    except ValueError:
        raise ValueError("%s is not a valid date" % name)
    return value


# ---------------------------------------------------------------------------
# prices and limits
# ---------------------------------------------------------------------------

def load_prices(path):
    """Read and validate a price table (USD per million tokens by model prefix)."""
    data = json.loads(Path(path).read_bytes().decode("utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("models"), dict):
        raise ValueError("prices file must be an object with a models object")
    if not isinstance(data.get("as_of"), str) or not isinstance(data.get("note"), str):
        raise ValueError("prices file needs as_of and note text")
    for prefix, entry in data["models"].items():
        if not isinstance(prefix, str) or not prefix or not isinstance(entry, dict):
            raise ValueError("bad price entry")
        for field in _PRICE_FIELDS:
            if _num(entry.get(field)) is None:
                raise ValueError("price entry %s needs a non-negative number for %s" % (prefix, field))
    return data


def load_limits(path=None):
    """Read limits.json and fill gaps with defaults; values must be positive integers."""
    limits = dict(DEFAULT_LIMITS)
    if path is None:
        return limits
    data = json.loads(Path(path).read_bytes().decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("limits file must be an object")
    for name in DEFAULT_LIMITS:
        if name in data:
            if not _is_int(data[name]) or data[name] < 1:
                raise ValueError("limit %s must be a positive integer" % name)
            limits[name] = data[name]
    return limits


def _price_for(model, prices):
    if not isinstance(model, str) or not model:
        return None
    name = model.lower()
    best = None
    for prefix, entry in prices.get("models", {}).items():
        lowered = prefix.lower()
        if name.startswith(lowered) and (best is None or len(lowered) > len(best[0])):
            best = (lowered, entry)
    return best[1] if best else None


def estimate_cost(model, rec, prices):
    """List-price cost in USD for one record, or None for an unknown model."""
    entry = _price_for(model, prices)
    if entry is None:
        return None
    total = 0.0
    for field in _PRICE_FIELDS:
        total += _token(rec.get(field)) * float(entry[field])
    return total / 1000000.0


# ---------------------------------------------------------------------------
# index
# ---------------------------------------------------------------------------

def new_index():
    return {"version": 1, "files": {}, "records": {}, "vendor_cost": {},
            "statusline_latest": {}, "hook_tool_counts": {}, "tool_error_ids": {},
            "adapters": {}, "unknown_types": {}, "parse_errors": 0}


def _tool_pairs(rec):
    """(tool_use id, tool name) pairs of one record.

    Ids and names are parallel lists. A record without ids gets synthetic ids
    from the name and its occurrence number, so re-merging stays idempotent.
    """
    names = [n[:80] for n in (rec.get("tools") or []) if isinstance(n, str)]
    ids = [i[:120] for i in (rec.get("tool_use_ids") or []) if isinstance(i, str)]
    if ids:
        return [(tid, names[i] if i < len(names) else "unknown") for i, tid in enumerate(ids)]
    seen = {}
    pairs = []
    for name in names:
        number = seen.get(name, 0)
        seen[name] = number + 1
        pairs.append(("~%s#%d" % (name, number), name))
    return pairs


def _fresh_entry():
    return {"ts": None, "project_id": None, "project_label": None, "branch": None,
            "model": None, "input": 0, "output": 0, "cache_read": 0, "cache_creation": 0,
            "sidechain": False, "agent_id": None, "tools": [], "tool_use_ids": [],
            "version": None}


def prune_index(index, live_file_keys, now, max_days, max_records):
    """Bound the index; returns (pruned file entries, pruned records).

    - live_file_keys (a set of file_key values, or None to skip): state kept for
      a transcript under projects/ that is no longer in the set is dropped, both
      in files and meta_by_file. Ledger entries are never touched.
    - Records older than max_days before now are dropped, then the oldest
      records beyond max_records. A session left with no record is removed with
      its vendor cost, status-line and tool error entries. When transcripts are
      read (live_file_keys is not None), those per-session entries are also
      dropped for any session that has no record at all, so a full rebuild or a
      re-read ledger cannot bring back entries for pruned sessions.
    """
    pruned_files = 0
    if live_file_keys is not None:
        for section in ("files", "meta_by_file"):
            table = index.get(section, {})
            for key in [k for k in table if k.startswith("projects/") and k not in live_file_keys]:
                del table[key]
                if section == "files":
                    pruned_files += 1
    store = index.get("records", {})
    moment = parse_ts(now)
    try:
        cutoff = _ts_key(_canon_ts(moment - timedelta(days=max_days))) if moment is not None else None
    except OverflowError:
        cutoff = None
    doomed = []
    if cutoff is not None:
        doomed = [(sid, key) for sid, bucket in store.items() for key, entry in bucket.items()
                  if entry["ts"] is not None and _ts_key(entry["ts"]) < cutoff]
    total = sum(len(bucket) for bucket in store.values()) - len(doomed)
    if total > max_records:
        gone = set(doomed)
        rest = sorted((_ts_key(entry["ts"]), sid, key) for sid, bucket in store.items()
                      for key, entry in bucket.items() if (sid, key) not in gone)
        doomed.extend((sid, key) for _, sid, key in rest[:total - max_records])
    emptied = set()
    for sid, key in doomed:
        del store[sid][key]
        if not store[sid]:
            del store[sid]
            emptied.add(sid)
    for section in ("vendor_cost", "statusline_latest", "tool_error_ids"):
        table = index.get(section, {})
        stale = [s for s in table if s not in store] if live_file_keys is not None else emptied
        for sid in list(stale):
            table.pop(sid, None)
    return pruned_files, len(doomed)


def merge_records(index, recs):
    """Merge normalized records into the index; returns the number of new keys.

    Dedup key is (session_id, key). The last usage wins, tool_use_ids and tools
    are unioned, and the raw cwd is replaced by project_id and project_label
    before anything is stored. Records for the synthetic model and records from
    the status-line or hook ledgers are ignored. Nothing is removed here, so the
    history of transcripts deleted later stays until prune_index ages it out.
    """
    store = index.setdefault("records", {})
    added = 0
    for rec in recs:
        if not isinstance(rec, dict):
            continue
        sid, key = rec.get("session_id"), rec.get("key")
        if not isinstance(sid, str) or not isinstance(key, str) or not sid or not key:
            continue
        if rec.get("model") == "<synthetic>" or rec.get("source", "transcript") in ("statusline", "hooks"):
            continue
        bucket = store.setdefault(sid, {})
        entry = bucket.get(key)
        if entry is None:
            entry = _fresh_entry()
            bucket[key] = entry
            added += 1
        for field in _PRICE_FIELDS:
            entry[field] = _token(rec.get(field))
        if isinstance(rec.get("model"), str):
            entry["model"] = _cap(rec["model"])
        moment = parse_ts(rec.get("ts"))
        if moment is not None:
            entry["ts"] = _canon_ts(moment)
        cwd = rec.get("cwd")
        if isinstance(cwd, str) and cwd:
            entry["project_id"] = project_id_of(cwd)
            entry["project_label"] = _cap(project_label_of(cwd))
        elif isinstance(rec.get("project_id"), str):
            entry["project_id"] = rec["project_id"][:64]
            entry["project_label"] = _cap(rec.get("project_label"))
        if isinstance(rec.get("branch"), str):
            entry["branch"] = _cap(rec["branch"])
        entry["sidechain"] = bool(entry["sidechain"] or rec.get("sidechain"))
        if isinstance(rec.get("agent_id"), str) and rec["agent_id"]:
            entry["agent_id"] = rec["agent_id"][:120]
        if isinstance(rec.get("version"), str):
            entry["version"] = rec["version"][:40]
        known = set(entry["tool_use_ids"])
        for tid, name in _tool_pairs(rec):
            if tid not in known:
                known.add(tid)
                entry["tool_use_ids"].append(tid)
                entry["tools"].append(name)
    return added


def merge_meta(index, meta, file=None, restart=False):
    """Fold parser metadata into the index.

    Vendor cost-state totals, status-line values and tool error ids are replaced
    or unioned per session, so they are idempotent. The counters unknown_types,
    parse_errors, hook_tool_counts and the adapter are only idempotent when the
    caller passes file (the real relative path of the file just read): they are
    then kept per file key in index["meta_by_file"] and summed at snapshot time.
    Pass restart=True when the file was read again from offset 0 (the per-file
    entry is replaced); otherwise new counts are added to it. Without file the
    counters are added to the legacy top-level keys.
    """
    if not isinstance(meta, dict):
        return
    if file is not None:
        per_file = index.setdefault("meta_by_file", {})
        fkey = file_key(file)
        if restart or not isinstance(per_file.get(fkey), dict):
            per_file[fkey] = {"unknown_types": {}, "parse_errors": 0,
                              "hook_tool_counts": {}, "adapter": None}
        slot = per_file[fkey]
        unknown, hooks_target = slot["unknown_types"], slot["hook_tool_counts"]
    else:
        slot = None
        unknown = index.setdefault("unknown_types", {})
        hooks_target = index.setdefault("hook_tool_counts", {})
    for name, count in (meta.get("unknown_types") or {}).items():
        if isinstance(name, str) and _is_int(count) and count > 0:
            unknown[name[:80]] = unknown.get(name[:80], 0) + count
    vendor = index.setdefault("vendor_cost", {})
    for item in meta.get("vendor_cost") or []:
        if isinstance(item, dict) and isinstance(item.get("session_id"), str):
            vendor[item["session_id"]] = {
                "total_cost_usd": _num(item.get("total_cost_usd")),
                "lines_added": _num(item.get("lines_added")),
                "lines_removed": _num(item.get("lines_removed")),
                "duration_ms": _num(item.get("duration_ms")),
            }
    latest = meta.get("statusline_latest")
    if isinstance(latest, dict):
        target = index.setdefault("statusline_latest", {})
        for sid, values in latest.items():
            if isinstance(sid, str) and isinstance(values, dict):
                target[sid] = dict(values)
    hooks = meta.get("hook_tool_counts")
    if isinstance(hooks, dict):
        target = hooks_target
        for name, value in hooks.items():
            pairs = value.items() if isinstance(value, dict) else [(name, value)]
            for tool, count in pairs:
                if isinstance(tool, str) and _is_int(count) and count > 0:
                    target[tool[:80]] = target.get(tool[:80], 0) + count
    error_ids = meta.get("tool_error_ids")
    if isinstance(error_ids, dict):
        target = index.setdefault("tool_error_ids", {})
        for sid, ids in error_ids.items():
            if isinstance(sid, str) and isinstance(ids, (list, tuple, set)):
                merged = set(target.get(sid, [])) | {i[:120] for i in ids if isinstance(i, str)}
                target[sid] = sorted(merged)
    adapter = meta.get("adapter")
    if adapter in ("cc-2.x", "unknown"):
        if slot is not None:
            if slot["adapter"] != "unknown":
                slot["adapter"] = adapter
        else:
            adapters = index.setdefault("adapters", {})
            adapters[adapter] = adapters.get(adapter, 0) + 1
    errors = meta.get("parse_errors")
    if _is_int(errors) and errors > 0:
        if slot is not None:
            slot["parse_errors"] += errors
        else:
            index["parse_errors"] = index.get("parse_errors", 0) + errors


def _check_relpath(relpath):
    if (not isinstance(relpath, str) or not relpath or relpath.startswith("/")
            or "\\" in relpath or ":" in relpath or ".." in relpath.split("/")):
        raise ValueError("file key must be a relative path with forward slashes")


def file_key(relpath):
    """Index key for a file: the project folder (an encoded cwd) is replaced by its hash.

    projects/<encoded folder>/rest becomes projects/<sha256[:10]>/rest, so the
    index never holds the user name or path inside an encoded folder name.
    """
    _check_relpath(relpath)
    parts = relpath.split("/")
    if parts[0] == "projects" and len(parts) >= 3:
        parts[1] = hashlib.sha256(parts[1].encode("utf-8", "replace")).hexdigest()[:10]
    return "/".join(parts)


def start_offset_for(index, relpath, size, mtime_ns):
    """Where to resume reading a file; 0 when it is new, shrank or was rewritten.

    relpath is the real relative path; the state is looked up under file_key.
    """
    _check_relpath(relpath)
    entry = index.get("files", {}).get(file_key(relpath))
    if not isinstance(entry, dict):
        return 0
    offset, old_size, old_mtime = entry.get("offset"), entry.get("size"), entry.get("mtime_ns")
    if not (_is_int(offset) and _is_int(old_size) and _is_int(old_mtime)):
        return 0
    if offset < 0 or size < offset or size < old_size:
        return 0
    if size == old_size and mtime_ns != old_mtime:
        return 0
    return offset


def record_file_state(index, relpath, offset, size, mtime_ns):
    index.setdefault("files", {})[file_key(relpath)] = {
        "offset": int(offset), "size": int(size), "mtime_ns": int(mtime_ns)}


# ---------------------------------------------------------------------------
# snapshot
# ---------------------------------------------------------------------------

def _r2(value):
    """Round half-even to 2 decimals on the decimal text, only for output."""
    return float(Decimal(repr(float(value))).quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN))


def _resolve_project(project):
    if project is None:
        return None, None
    if not isinstance(project, str) or not project:
        raise ValueError("project must be a non-empty string")
    if re.match(_ID_PAT, project):
        return project, None
    return project_id_of(project), project_label_of(project)


def _ratio(read, fresh):
    denominator = read + fresh
    return read / denominator if denominator > 0 else None


def _ratio_out(read, fresh):
    ratio = _ratio(read, fresh)
    return _r2(ratio) if ratio is not None else None


def _session_stats(entries, prices, error_ids):
    """Per-session aggregates used by anomaly spotting."""
    stats = {}
    for sid, _key, rec in entries:
        item = stats.setdefault(sid, {"input": 0, "read": 0, "creation": 0, "calls": 0,
                                      "errors": len(error_ids.get(sid, [])),
                                      "cost": None, "project_id": None})
        item["input"] += rec["input"]
        item["read"] += rec["cache_read"]
        item["creation"] += rec["cache_creation"]
        item["calls"] += len(rec["tool_use_ids"])
        if item["project_id"] is None:
            item["project_id"] = rec["project_id"]
        cost = estimate_cost(rec["model"], rec, prices)
        if cost is not None:
            item["cost"] = (item["cost"] or 0.0) + cost
    return stats


def _anomalies(entries, prices, error_ids):
    """Per-session anomalies; p90 is nearest-rank over sessions with a cost."""
    stats = _session_stats(entries, prices, error_ids)
    found = []
    costs = sorted(s["cost"] for s in stats.values() if s["cost"] is not None)
    if len(costs) >= 5:
        threshold = costs[math.ceil(0.9 * len(costs)) - 1]
        if threshold > 0:
            for sid in sorted(stats):
                cost = stats[sid]["cost"]
                if cost is not None and cost >= threshold:
                    found.append(("cost", sid, cost, threshold))
    for sid in sorted(stats):
        item = stats[sid]
        ratio = _ratio(item["read"], item["input"])
        if ratio is not None and ratio < 0.30 and item["input"] + item["read"] + item["creation"] >= 50000:
            found.append(("cache", sid, ratio, 0.30))
    # Ratio = distinct errored tool_use ids of the session / distinct tool_use ids
    # (tool calls) of the session, both over the same session in scope.
    for sid in sorted(stats):
        item = stats[sid]
        if item["calls"] >= 20 and item["errors"] / item["calls"] >= 0.25:
            found.append(("tool_errors", sid, item["errors"] / item["calls"], 0.25))
    return [{"session_id": sid, "project_id": stats[sid]["project_id"], "kind": kind,
             "value": _r2(value), "threshold": _r2(threshold)}
            for kind, sid, value, threshold in found]


def _vendor_for(index, sessions):
    """Latest value per session (status line preferred over cost-state), summed across sessions."""
    vendor, latest = index.get("vendor_cost", {}), index.get("statusline_latest", {})
    picked, sources = [], set()
    for sid in sorted(sessions):
        line, state = latest.get(sid), vendor.get(sid)
        line = line if isinstance(line, dict) else {}
        state = state if isinstance(state, dict) else {}
        values = {
            "cost": (_num(line.get("cost_usd")), _num(state.get("total_cost_usd"))),
            "added": (_num(line.get("lines_added")), _num(state.get("lines_added"))),
            "removed": (_num(line.get("lines_removed")), _num(state.get("lines_removed"))),
            "duration": (None, _num(state.get("duration_ms"))),
        }
        row = {}
        for name, (from_line, from_state) in values.items():
            row[name] = from_line if from_line is not None else from_state
            if from_line is not None:
                sources.add("status-line")
            elif from_state is not None:
                sources.add("cost-state")
        if any(v is not None for v in row.values()):
            picked.append(row)
    if not picked:
        return None

    def total(name, as_int):
        found = [p[name] for p in picked if p[name] is not None]
        if not found:
            return None
        return int(sum(found)) if as_int else _r2(sum(found))

    source = sources.pop() if len(sources) == 1 else "mixed"
    return {"cost_usd": total("cost", False), "lines_added": total("added", True),
            "lines_removed": total("removed", True), "duration_ms": total("duration", True),
            "sessions": len(picked), "source": source}


def _error_ids_for(index, sessions):
    raw = index.get("tool_error_ids", {})
    out = {}
    for sid in sessions:
        ids = raw.get(sid)
        if isinstance(ids, list):
            out[sid] = set(i for i in ids if isinstance(i, str))
    return out


def _meta_totals(index):
    """Sum the parser counters over per-file entries and the legacy top-level keys."""
    unknown = {}
    hooks = {}
    errors = index.get("parse_errors", 0)
    errors = errors if _is_int(errors) and errors >= 0 else 0
    adapter_unknown = bool(index.get("adapters", {}).get("unknown"))
    sources = [{"unknown_types": index.get("unknown_types", {}),
                "hook_tool_counts": index.get("hook_tool_counts", {})}]
    for slot in index.get("meta_by_file", {}).values():
        if isinstance(slot, dict):
            sources.append(slot)
            if _is_int(slot.get("parse_errors")) and slot["parse_errors"] > 0:
                errors += slot["parse_errors"]
            if slot.get("adapter") == "unknown":
                adapter_unknown = True
    for source in sources:
        for name, count in (source.get("unknown_types") or {}).items():
            if isinstance(name, str) and _is_int(count) and count >= 0:
                unknown[name] = unknown.get(name, 0) + count
        for name, count in (source.get("hook_tool_counts") or {}).items():
            if isinstance(name, str) and _is_int(count) and count > 0:
                hooks[name] = hooks.get(name, 0) + count
    return unknown, errors, hooks, adapter_unknown


def build_snapshot(index, *, scope, project, session, date_from, date_to, model, now,
                   redact, prices, provenance, limits=None):
    """Build the analytics snapshot (schema 1.0.0) for one scope.

    project is a project id (10 hex characters) or a working-directory string that
    is hashed with cca_parse; it is never stored. A session filter applies in every
    scope and fills current_session. Dates are YYYY-MM-DD, inclusive, bucketed in
    UTC. limits (see load_limits) caps series rows, keeping the newest dates.
    Ratios and USD are rounded to 2 decimals (half-even) only here.
    """
    if scope not in SCOPES:
        raise ValueError("scope must be one of current, project, all")
    date_from, date_to = _check_date(date_from, "date_from"), _check_date(date_to, "date_to")
    if date_from and date_to and date_from > date_to:
        raise ValueError("date_from is after date_to")
    limits = limits or DEFAULT_LIMITS
    provenance = provenance or {}
    notes = ["cost is a client-side list-price estimate, not billed",
             "transcript metrics are derived and best-effort"]

    project_id, path_label = (None, None)
    if scope != "all":
        project_id, path_label = _resolve_project(project)
    session_filter = session if isinstance(session, str) and session else None
    if scope == "project" and project_id is None:
        notes.append("no project was selected, so all projects are included")

    # 1. collect entries that pass the project, session and model filters
    records = index.get("records", {})
    candidates = []
    for sid in sorted(records):
        for key in sorted(records[sid]):
            rec = records[sid][key]
            if project_id is not None and rec["project_id"] != project_id:
                continue
            if session_filter is not None and sid != session_filter:
                continue
            if model is not None and rec["model"] != model:
                continue
            candidates.append((sid, key, rec))

    # 2. date filter, with the null-date records accounted for
    entries, null_dropped = [], 0
    for sid, key, rec in candidates:
        day = _date_of(rec["ts"])
        if date_from or date_to:
            if day is None:
                null_dropped += 1
                continue
            if (date_from and day < date_from) or (date_to and day > date_to):
                continue
        entries.append((sid, key, rec))

    # 3. scope current: the most recently active session among the candidates
    chosen = None
    if scope == "current" and session_filter is None:
        latest = {}
        for sid, _key, rec in entries:
            when = _ts_key(rec["ts"])
            if sid not in latest or when > latest[sid]:
                latest[sid] = when
        if latest:
            chosen = max(sorted(latest), key=lambda s: latest[s])
            entries = [e for e in entries if e[0] == chosen]
        else:
            entries = []
    elif session_filter is not None and entries:
        chosen = session_filter

    def label_for(pid, label):
        if not redact:
            return label
        if pid:
            return "project-" + pid[:6]
        return "project-" + _short_hash(label) if label else None

    # 4. aggregate
    sessions = set()
    totals = {"input": 0, "output": 0, "read": 0, "creation": 0}
    tool_counts, agents, nameless_agent_sessions = {}, set(), set()
    calls = null_dates = 0
    groups, models, unknown_models = {}, {}, set()
    priced_any, cost_sum = False, 0.0
    versions = set()
    for sid, _key, rec in entries:
        sessions.add(sid)
        totals["input"] += rec["input"]
        totals["output"] += rec["output"]
        totals["read"] += rec["cache_read"]
        totals["creation"] += rec["cache_creation"]
        calls += len(rec["tool_use_ids"])
        for name in rec["tools"]:
            tool_counts[name] = tool_counts.get(name, 0) + 1
        if rec["sidechain"]:
            if rec["agent_id"]:
                agents.add(rec["agent_id"])
            else:
                nameless_agent_sessions.add(sid)
        versions.add(adapter_for(rec["version"]))
        day = _date_of(rec["ts"])
        if day is None:
            null_dates += 1
        cost = estimate_cost(rec["model"], rec, prices)
        if cost is not None:
            priced_any = True
            cost_sum += cost
        elif rec["input"] + rec["output"] + rec["cache_read"] + rec["cache_creation"] > 0:
            unknown_models.add(rec["model"] if rec["model"] else "(no model)")
        gkey = (day, rec["project_id"], rec["model"])
        group = groups.setdefault(gkey, {"sessions": set(), "input": 0, "output": 0, "read": 0,
                                         "creation": 0, "cost": None, "label": rec["project_label"]})
        group["sessions"].add(sid)
        group["input"] += rec["input"]
        group["output"] += rec["output"]
        group["read"] += rec["cache_read"]
        group["creation"] += rec["cache_creation"]
        if rec["project_label"]:
            group["label"] = rec["project_label"]
        mname = rec["model"] if rec["model"] else "unknown"
        mtotal = models.setdefault(mname, {"input": 0, "output": 0, "cache_read": 0,
                                           "cache_creation": 0, "cost": None})
        mtotal["input"] += rec["input"]
        mtotal["output"] += rec["output"]
        mtotal["cache_read"] += rec["cache_read"]
        mtotal["cache_creation"] += rec["cache_creation"]
        if cost is not None:
            group["cost"] = (group["cost"] or 0.0) + cost
            mtotal["cost"] = (mtotal["cost"] or 0.0) + cost

    error_ids = _error_ids_for(index, sessions)
    errors = sum(len(ids) for ids in error_ids.values())

    # 5. series: dated rows ascending, null-date rows last; cap keeps the newest dates
    series = []
    for gkey in sorted(groups, key=lambda k: (k[0] is None, k[0] or "", k[1] or "", k[2] or "")):
        day, pid, mdl = gkey
        group = groups[gkey]
        series.append({
            "date": day, "project_id": pid, "project_label": label_for(pid, group["label"]),
            "model": mdl, "sessions": len(group["sessions"]), "input_tokens": group["input"],
            "output_tokens": group["output"], "cache_read_tokens": group["read"],
            "cache_creation_tokens": group["creation"],
            "estimated_cost_usd": _r2(group["cost"]) if group["cost"] is not None else None,
        })
    cap = limits.get("max_series_rows", DEFAULT_LIMITS["max_series_rows"])
    if len(series) > cap:
        notes.append("series truncated to the newest %d of %d rows (limit)" % (cap, len(series)))
        dated = [r for r in series if r["date"] is not None]
        nulls = [r for r in series if r["date"] is None][:cap]
        room = cap - len(nulls)
        series = (dated[len(dated) - room:] if room > 0 else []) + nulls

    # 6. vendor-reported figures stay separate from the estimate
    vendor = _vendor_for(index, sessions)
    meta_unknown, meta_errors, meta_hooks, meta_adapter_unknown = _meta_totals(index)
    hooks = {k: meta_hooks[k] for k in sorted(meta_hooks)}

    totals_block = {
        "sessions": len(sessions),
        "input_tokens": totals["input"], "output_tokens": totals["output"],
        "cache_read_tokens": totals["read"], "cache_creation_tokens": totals["creation"],
        "cache_hit_ratio": _ratio_out(totals["read"], totals["input"]),
        "estimated_cost_usd": _r2(cost_sum) if priced_any else None,
        "estimated_cost_basis": COST_BASIS,
        "active_time_seconds": None,
        "lines_added": None,
        "lines_removed": None,
        "tool_calls": calls, "tool_rejections": None,
        "subagent_runs": len(agents) + len(nameless_agent_sessions),
        "errors": errors, "compactions": None,
    }

    # 7. current session block
    current = None
    if chosen is not None and entries:
        ordered = sorted(entries, key=lambda e: (_ts_key(e[2]["ts"]), e[1]))
        last = ordered[-1][2]
        stamps = [e[2]["ts"] for e in ordered if e[2]["ts"]]
        branch = next((e[2]["branch"] for e in reversed(ordered) if e[2]["branch"]), None)
        if redact and branch:
            branch = "branch-" + _short_hash(branch)
        line = index.get("statusline_latest", {}).get(chosen)
        line = line if isinstance(line, dict) else {}
        window = line.get("context_window_size")
        current = {
            "session_id": chosen, "project_id": last["project_id"],
            "project_label": label_for(last["project_id"], last["project_label"]),
            "branch": branch, "model": last["model"],
            "started_at": stamps[0] if stamps else None, "last_at": stamps[-1] if stamps else None,
            "input_tokens": totals["input"], "output_tokens": totals["output"],
            "cache_read_tokens": totals["read"], "cache_creation_tokens": totals["creation"],
            "cache_hit_ratio": totals_block["cache_hit_ratio"],
            "estimated_cost_usd": totals_block["estimated_cost_usd"],
            "tool_calls": calls, "errors": errors,
            "subagent_runs": totals_block["subagent_runs"],
            "context_used_pct": _num(line.get("context_used_pct")),
            "context_window_size": window if _is_int(window) and window >= 0 else None,
        }

    # 8. filters, provenance, completeness, notes
    filter_project = None
    if scope != "all" and project_id is not None:
        label = next((e[2]["project_label"] for e in candidates
                      if e[2]["project_label"]), None) or path_label
        filter_project = {"id": project_id, "label": label_for(project_id, label)}
    if provenance.get("transcript_adapter") in ("cc-2.x", "unknown"):
        adapter = provenance["transcript_adapter"]
    elif "unknown" in versions or meta_adapter_unknown:
        adapter = "unknown"
    else:
        adapter = "cc-2.x"
    partial = bool(unknown_models) or adapter == "unknown" or bool(provenance.get("partial"))
    if not entries:
        notes.append("no usage records matched the selection")
    if priced_any:
        notes.append("list prices as of %s: %s" % (prices.get("as_of"), prices.get("note")))
    if unknown_models:
        names = sorted(unknown_models)
        shown = ", ".join(n[:60] for n in names[:UNKNOWN_MODEL_NOTE_LIMIT])
        more = len(names) - UNKNOWN_MODEL_NOTE_LIMIT
        notes.append("no list price for model(s): %s%s; their cost is not estimated"
                     % (shown, " and %d more" % more if more > 0 else ""))
    if null_dates:
        notes.append("%d record(s) have no usable timestamp and are in the null date bucket" % null_dates)
    if null_dropped:
        notes.append("%d record(s) without a usable timestamp were left out by the date filter" % null_dropped)
    if adapter == "unknown":
        notes.append("transcript format version not recognised; parsed best-effort, results may be incomplete")
    if redact:
        notes.append("project labels and branch names are redacted")
    parse_errors = meta_errors
    if parse_errors:
        notes.append("%d line(s) could not be parsed" % parse_errors)
    for extra in provenance.get("notes") or []:
        if isinstance(extra, str) and extra:
            notes.append(extra[:300])

    unknown_types = {k: meta_unknown[k] for k in sorted(meta_unknown)}
    model_totals = {name: {"input": m["input"], "output": m["output"],
                           "cache_read": m["cache_read"], "cache_creation": m["cache_creation"],
                           "estimated_cost_usd": _r2(m["cost"]) if m["cost"] is not None else None}
                    for name, m in sorted(models.items())}
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": now,
        "scope": scope,
        "filters": {"project": filter_project, "session": session_filter[:MAX_TEXT] if session_filter else None,
                    "date_from": date_from, "date_to": date_to,
                    "model": model[:MAX_TEXT] if isinstance(model, str) else model},
        "source_provenance": {
            "transcript": bool(provenance["transcript"]) if "transcript" in provenance else bool(records),
            "status_line": bool(provenance["status_line"]) if "status_line" in provenance
            else bool(index.get("statusline_latest")),
            "hooks": bool(provenance["hooks"]) if "hooks" in provenance else bool(hooks),
            "otel": False,
            "transcript_adapter": adapter,
            "completeness": "partial" if partial else "complete",
        },
        "totals": totals_block,
        "current_session": current,
        "series": series,
        "tool_counts": {name: tool_counts[name] for name in sorted(tool_counts)},
        "model_totals": model_totals,
        "vendor_reported": vendor,
        "hook_tool_counts": hooks or None,
        "unknown_record_types": unknown_types,
        "parse_errors": parse_errors,
        "anomalies": _anomalies(entries, prices, error_ids),
        "labels": {"tokens": "derived", "cost": "estimated", "vendor_reported": "reported",
                   "hook_tool_counts": "reported"},
        "notes": notes,
    }
