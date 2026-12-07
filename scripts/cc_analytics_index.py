"""Code Session Analytics indexer (command line).

Reads Claude Code transcript files (and two optional ledgers) read-only, keeps a
small metadata index and writes only inside <claude dir>/analytics/:
index.json, analytics_snapshot.json, dashboard.html, run.log and config.json.
No prompt, answer or file content is stored. No network. No direct environment reads;
the home folder comes from Path.home().

Exit codes: 0 ok (an empty state included), 2 refused input or guard, 3 internal error.
"""

import argparse
import datetime
import json
import re
import sys
from pathlib import Path

import cca_agg
import cca_html
import cca_io
import cca_parse
import cca_schema

SKILL_DIR = Path(__file__).resolve().parent.parent
PRICES_PATH = SKILL_DIR / "data" / "prices.json"
LIMITS_PATH = SKILL_DIR / "data" / "limits.json"

SCOPES = ("current", "project", "all")
SNAPSHOT_NAME = "analytics_snapshot.json"
DASHBOARD_NAME = "dashboard.html"
INDEX_NAME = "index.json"
CONFIG_NAME = "config.json"
LOG_NAME = "run.log"
LEDGERS = (("statusline.jsonl", "statusline", "statusline"), ("hooks.jsonl", "hooks", "hooks"))

MAX_LOG_BYTES = 65536
MAX_CONFIG_BYTES = 1048576
MAX_ARG_CHARS = 4096

DEFAULT_CONFIG = {
    "sources": {"transcripts": True, "statusline": True, "hooks": True},
    "store": {"backend": "json"},
    "refresh": {"manual_only": True, "auto_refresh_enabled": False},
    "privacy": {"store_content": False, "redact_project_names": False},
    "ui": {"default_scope": "project"},
}
# Values that are fixed in v1: a different value in the file is ignored with a note.
FIXED_VALUES = {("store", "backend"): "json", ("refresh", "manual_only"): True,
                ("refresh", "auto_refresh_enabled"): False}

_ENTRY_STR_OR_NONE = ("ts", "project_id", "project_label", "branch", "model", "agent_id", "version")
_ENTRY_INTS = ("input", "output", "cache_read", "cache_creation")
_DATE_RE = r"^\d{4}-\d{2}-\d{2}$"


class UsageError(Exception):
    """Bad command line (exit code 2)."""


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError("invalid command line arguments")


# ------------------------------------------------------------------ arguments

def _date_arg(text):
    if not re.match(_DATE_RE, text):
        raise ValueError("date")
    datetime.date(int(text[:4]), int(text[5:7]), int(text[8:10]))
    return text


def _text_arg(limit):
    def convert(text):
        if not text.strip() or len(text) > limit or re.search(r"[\x00-\x1f\x7f]", text):
            raise ValueError("text")
        return text
    return convert


def _now_arg(text):
    moment = cca_agg.parse_ts(text)
    if moment is None:
        raise ValueError("time")
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _build_parser():
    parser = _Parser(prog="cc_analytics_index.py", allow_abbrev=False,
                     description="Local, read-only Claude Code usage analytics.")
    parser.add_argument("--scope", choices=SCOPES, default=None,
                        help="current, project or all (default: config ui.default_scope, else project)")
    parser.add_argument("--project", type=_text_arg(MAX_ARG_CHARS), default=None,
                        help="working directory of the project (only compared as text)")
    parser.add_argument("--session", type=_text_arg(200), default=None)
    parser.add_argument("--date-from", type=_date_arg, default=None)
    parser.add_argument("--date-to", type=_date_arg, default=None)
    parser.add_argument("--model", type=_text_arg(200), default=None)
    parser.add_argument("--claude-dir", type=_text_arg(MAX_ARG_CHARS), default=None)
    parser.add_argument("--format", choices=("json", "html", "both"), default="both")
    parser.add_argument("--full", action="store_true", help="rebuild the index from existing files")
    parser.add_argument("--now", type=_now_arg, default=None, help="fixed UTC time for tests")
    parser.add_argument("--self-test", action="store_true", help="check bundled data, write nothing")
    return parser


# ------------------------------------------------------------------ output helpers

def _say(obj):
    sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")


def _warn(text):
    sys.stderr.write(text + "\n")


def _now_text():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dump(obj, indent=None):
    return (json.dumps(obj, indent=indent, separators=(",", ":") if indent is None else None,
                       sort_keys=indent is None) + "\n").encode("ascii")


# ------------------------------------------------------------------ config

def _copy_config():
    return {section: dict(values) for section, values in DEFAULT_CONFIG.items()}


def _read_small_json(path, cap):
    """Parsed JSON from a small file, or raise ValueError / OSError."""
    if path.stat().st_size > cap:
        raise ValueError("too large")
    return json.loads(path.read_bytes().decode("utf-8"))


def load_config(adir):
    """Return (config, notes, create). Never raises for a bad file."""
    config = _copy_config()
    notes = []
    path = adir / CONFIG_NAME
    if cca_io.is_link_like(path):
        return config, ["config.json is a link and was ignored; defaults were used"], False
    if not path.exists():
        return config, notes, True
    try:
        raw = _read_small_json(path, MAX_CONFIG_BYTES)
    except (OSError, ValueError, RecursionError):
        return config, ["config.json could not be read; defaults were used"], False
    if not isinstance(raw, dict):
        return config, ["config.json is not an object; defaults were used"], False
    invalid = False
    for section, defaults in DEFAULT_CONFIG.items():
        given = raw.get(section)
        if given is None:
            continue
        if not isinstance(given, dict):
            invalid = True
            continue
        for key, default in defaults.items():
            if key not in given:
                continue
            value = given[key]
            fixed = FIXED_VALUES.get((section, key), value)
            if type(value) is not type(default) or value != fixed:
                invalid = True
                continue
            if section == "ui" and key == "default_scope" and value not in SCOPES:
                invalid = True
                continue
            config[section][key] = value
    if invalid:
        notes.append("config.json had invalid values; defaults were used for them")
    return config, notes, False


# ------------------------------------------------------------------ index

def _entry_ok(entry):
    if not isinstance(entry, dict):
        return False
    for name in _ENTRY_INTS:
        if not isinstance(entry.get(name), int) or isinstance(entry.get(name), bool):
            return False
    for name in _ENTRY_STR_OR_NONE:
        if entry.get(name) is not None and not isinstance(entry.get(name), str):
            return False
    if not isinstance(entry.get("sidechain"), bool):
        return False
    for name in ("tools", "tool_use_ids"):
        value = entry.get(name)
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            return False
    return True


def _index_ok(idx):
    """Check an index loaded from disk; fills missing sections. False = rebuild."""
    if not isinstance(idx, dict) or idx.get("version") != 1:
        return False
    for key, default in cca_agg.new_index().items():
        if key not in idx:
            idx[key] = default
        elif type(idx[key]) is not type(default):
            return False
    for state in idx["files"].values():
        if not isinstance(state, dict):
            return False
        for name in ("offset", "size", "mtime_ns"):
            if not isinstance(state.get(name), int) or isinstance(state.get(name), bool):
                return False
    for bucket in idx["records"].values():
        if not isinstance(bucket, dict) or not all(_entry_ok(e) for e in bucket.values()):
            return False
    if not _meta_ok(idx.get("meta_by_file", {})):
        return False
    for name in ("vendor_cost", "statusline_latest"):
        if not all(isinstance(k, str) and isinstance(v, dict) for k, v in idx[name].items()):
            return False
    for sid, ids in idx["tool_error_ids"].items():
        if not (isinstance(sid, str) and isinstance(ids, list)
                and all(isinstance(i, str) for i in ids)):
            return False
    for name in ("adapters", "unknown_types", "hook_tool_counts"):
        if not all(isinstance(k, str) for k in idx[name]):
            return False
    return True


def _int_map(value):
    return isinstance(value, dict) and all(
        isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool)
        for k, v in value.items())


def _meta_ok(per_file):
    """meta_by_file: {file key: {unknown_types, parse_errors, hook_tool_counts, adapter}}."""
    if not isinstance(per_file, dict):
        return False
    for key, slot in per_file.items():
        if not isinstance(key, str) or not isinstance(slot, dict):
            return False
        errors = slot.get("parse_errors")
        if not _int_map(slot.get("unknown_types")) or not _int_map(slot.get("hook_tool_counts")):
            return False
        if not isinstance(errors, int) or isinstance(errors, bool):
            return False
        if slot.get("adapter") not in (None, "cc-2.x", "unknown"):
            return False
    return True


def load_index(adir, full, byte_cap):
    """Return (index, notes). A bad index is rebuilt with a note."""
    if full:
        return cca_agg.new_index(), []
    path = adir / INDEX_NAME
    if cca_io.is_link_like(path) or not path.exists():
        return cca_agg.new_index(), []
    try:
        idx = _read_small_json(path, byte_cap)
    except (OSError, ValueError, RecursionError):
        return cca_agg.new_index(), ["index.json could not be read and was rebuilt from the transcripts"]
    if not _index_ok(idx):
        return cca_agg.new_index(), ["index.json was not valid for this version and was rebuilt"]
    return idx, []


# ------------------------------------------------------------------ ingest

def _ingest(index, path, relpath, kind, limits, stats):
    """Read new complete lines of one file into the index (incremental, rotation aware)."""
    try:
        state = path.stat()
        start = cca_agg.start_offset_for(index, relpath, state.st_size, state.st_mtime_ns)
        records, new_offset, errors, skipped = cca_io.read_jsonl(
            path, start, limits["max_line_bytes"], limits["max_bytes_per_file"])
    except OSError:
        stats["unreadable"] += 1
        return
    stats["files"] += 1
    before = index["files"].get(cca_agg.file_key(relpath))
    if start == 0 and isinstance(before, dict) and (
            before.get("offset", 0) > 0 or before.get("size", 0) > state.st_size):
        stats["restarted"] += 1
    if new_offset < state.st_size and new_offset - start >= limits["max_bytes_per_file"]:
        stats["byte_limit"] += 1
    cca_agg.record_file_state(index, relpath, new_offset, state.st_size, state.st_mtime_ns)
    if start > 0 and not records and not errors and not skipped:
        return
    if kind == "transcript":
        normalized, meta = cca_parse.parse_transcript_records(records, cca_parse.agent_id_from_path(path))
        stats["new_keys"] += cca_agg.merge_records(index, normalized)
    else:
        _, meta = cca_parse.parse_ledger_records(records, kind)
    meta["parse_errors"] = meta.get("parse_errors", 0) + errors + skipped
    cca_agg.merge_meta(index, meta, file=relpath, restart=(start == 0))


def _discover(claude_dir, limits, notes):
    everything = cca_parse.discover_transcripts(claude_dir)
    if len(everything) <= limits["max_files"]:
        return everything
    notes.append("file limit reached: the newest %d of %d transcript files were indexed"
                 % (limits["max_files"], len(everything)))
    return cca_parse.discover_transcripts(claude_dir, limits["max_files"])


# ------------------------------------------------------------------ log

def _append_log(adir, line):
    path = adir / LOG_NAME
    old = b""
    if path.exists() and not cca_io.is_link_like(path):
        try:
            old = path.read_bytes()
        except OSError:
            old = b""
    data = old + line.encode("ascii")
    if len(data) > MAX_LOG_BYTES:
        data = data[-MAX_LOG_BYTES:]
        cut = data.find(b"\n")
        data = data[cut + 1:] if cut >= 0 else b""
        if len(data) > MAX_LOG_BYTES:
            data = line.encode("ascii")[:MAX_LOG_BYTES]
    cca_io.atomic_write(path, data, adir)


# ------------------------------------------------------------------ commands

def _self_test():
    prices = cca_agg.load_prices(PRICES_PATH)
    limits = cca_agg.load_limits(LIMITS_PATH)
    schema = cca_schema.load_schema()
    snaps = {}
    for scope in SCOPES:
        snap = cca_agg.build_snapshot(
            cca_agg.new_index(), scope=scope, project=None, session=None, date_from=None,
            date_to=None, model=None, now="2026-01-01T00:00:00Z", redact=False, prices=prices,
            provenance={}, limits=limits)
        problems = cca_schema.validate_snapshot(snap)
        if problems:
            raise ValueError("snapshot failed the bundled schema")
        snaps[scope] = snap
    if not cca_html.render_dashboard(snaps, "project", "2026-01-01T00:00:00Z"):
        raise ValueError("dashboard did not render")
    _say({"ok": True, "self_test": True, "prices": len(prices["models"]),
          "limits": len(limits), "schema_version": schema.get("properties", {})
          .get("schema_version", {}).get("const")})
    return 0


def _run(args):
    now = args.now or _now_text()
    try:
        claude_dir = cca_io.resolve_claude_dir(args.claude_dir)
    except cca_io.MissingDefaultDir:
        note = "default Claude folder not found; nothing to index"
        _say({"ok": True, "scope": args.scope or DEFAULT_CONFIG["ui"]["default_scope"],
              "snapshot": None, "dashboard": None, "sessions": 0, "completeness": None,
              "notes": 1, "note": note})
        return 0

    target = claude_dir / "analytics"
    if cca_io.is_link_like(target):
        raise cca_io.GuardError("analytics folder must not be a symlink or junction")
    config, notes, create_config = load_config(target)
    if config["privacy"]["store_content"] is True:
        _warn("refused: privacy.store_content is true in config.json; this tool never stores "
              "content. Set it to false to continue.")
        return 2
    scope = args.scope or config["ui"]["default_scope"]
    if args.date_from and args.date_to and args.date_from > args.date_to:
        raise UsageError("date range")

    prices = cca_agg.load_prices(PRICES_PATH)
    limits = cca_agg.load_limits(LIMITS_PATH)
    adir = cca_io.analytics_dir(claude_dir)
    if create_config:
        cca_io.atomic_write(adir / CONFIG_NAME, _dump(DEFAULT_CONFIG, indent=2), adir)

    index, index_notes = load_index(adir, args.full, limits["max_bytes_per_file"])
    notes = notes + index_notes
    stats = {"files": 0, "restarted": 0, "byte_limit": 0, "unreadable": 0, "new_keys": 0}
    sources = config["sources"]
    ledger_seen = {"statusline": False, "hooks": False}
    transcript_files = 0
    files = []
    if sources["transcripts"]:
        files = _discover(claude_dir, limits, notes)
        transcript_files = len(files)
        for path in files:
            relpath = path.relative_to(claude_dir).as_posix()
            _ingest(index, path, relpath, "transcript", limits, stats)
    for name, kind, source in LEDGERS:
        path = adir / name
        if sources[source] and path.is_file() and not cca_io.is_link_like(path):
            ledger_seen[kind] = True
            _ingest(index, path, "analytics/" + name, kind, limits, stats)

    live = {cca_agg.file_key(p.relative_to(claude_dir).as_posix()) for p in files} if sources["transcripts"] else None
    pruned_files, pruned_records = cca_agg.prune_index(
        index, live, now, limits["retention_days"], limits["max_index_records"])
    if pruned_records:
        notes.append("%d old record(s) were pruned from the index (retention %d days, cap %d records)"
                     % (pruned_records, limits["retention_days"], limits["max_index_records"]))
    partial = False
    if stats["unreadable"]:
        notes.append("%d file(s) could not be read and were skipped" % stats["unreadable"])
        partial = True
    if stats["byte_limit"]:
        notes.append("%d file(s) hit the per-file byte limit; the rest is read on the next run"
                     % stats["byte_limit"])
        partial = True
    if any("file limit" in n for n in notes):
        partial = True
    provenance = {
        "transcript": bool(index["records"]) or transcript_files > 0,
        "status_line": ledger_seen["statusline"] or bool(index["statusline_latest"]),
        "hooks": ledger_seen["hooks"] or bool(index["hook_tool_counts"]),
        "partial": partial, "notes": notes,
    }
    project = args.project if args.project is not None else str(Path.cwd())
    redact = config["privacy"]["redact_project_names"]
    snaps = {}
    for each in SCOPES:
        snap = cca_agg.build_snapshot(
            index, scope=each, project=project, session=args.session, date_from=args.date_from,
            date_to=args.date_to, model=args.model, now=now, redact=redact, prices=prices,
            provenance=provenance, limits=limits)
        if cca_schema.validate_snapshot(snap):
            raise ValueError("snapshot failed the bundled schema")
        snaps[each] = snap
    chosen = snaps[scope]

    cca_io.atomic_write(adir / INDEX_NAME, _dump(index), adir)
    if args.format in ("json", "both"):
        cca_io.atomic_write(adir / SNAPSHOT_NAME, _dump(chosen, indent=2), adir)
    if args.format in ("html", "both"):
        page = cca_html.render_dashboard(snaps, scope, now)
        cca_io.atomic_write(adir / DASHBOARD_NAME, page.encode("utf-8"), adir)
    sessions = chosen["totals"]["sessions"]
    completeness = chosen["source_provenance"]["completeness"]
    _append_log(adir, "%s scope=%s files=%d read=%d restarted=%d new_records=%d sessions=%d "
                      "notes=%d parse_errors=%d completeness=%s "
                      "pruned_files=%d pruned_records=%d\n" % (
                          now, scope, transcript_files, stats["files"], stats["restarted"],
                          stats["new_keys"], sessions, len(chosen["notes"]),
                          chosen["parse_errors"], completeness, pruned_files, pruned_records))
    _say({"ok": True, "scope": scope,
          "snapshot": SNAPSHOT_NAME if args.format in ("json", "both") else None,
          "dashboard": DASHBOARD_NAME if args.format in ("html", "both") else None,
          "sessions": sessions, "completeness": completeness, "notes": len(chosen["notes"])})
    return 0


def main(argv=None):
    try:
        args = _build_parser().parse_args(sys.argv[1:] if argv is None else argv)
    except UsageError:
        _warn("error: invalid command line arguments (see --help)")
        return 2
    except SystemExit as stop:
        return 0 if stop.code in (0, None) else 2
    try:
        if args.self_test:
            return _self_test()
        return _run(args)
    except UsageError:
        _warn("error: invalid command line arguments (see --help)")
        return 2
    except cca_io.GuardError as exc:
        _warn("refused: " + str(exc)[:200])
        return 2
    except OSError:
        _warn("error: a file could not be read or written")
        return 3
    except Exception:
        _warn("error: internal error")
        return 3


if __name__ == "__main__":
    sys.exit(main())
