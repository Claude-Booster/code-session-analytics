"""Guarded file access for the analytics indexer.

Inputs are opened binary and read-only. The only writes go through
atomic_write, which stays inside one allowed folder.
"""

import json
import os
import stat
import tempfile
from pathlib import Path

ALLOWED_SUFFIXES = (".json", ".html", ".log")
REPARSE_POINT = 0x400  # Windows FILE_ATTRIBUTE_REPARSE_POINT (junctions, symlinks)


class GuardError(Exception):
    """A path or input was refused by a safety guard."""


class MissingDefaultDir(GuardError):
    """The default home Claude folder does not exist (no explicit path given)."""


def is_link_like(path):
    """True for a symlink, a Windows junction or any reparse point."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    try:
        attrs = st.st_file_attributes
    except AttributeError:
        return False
    return bool(attrs & REPARSE_POINT)


def resolve_claude_dir(arg):
    """arg, or the home .claude folder; must be an existing real directory."""
    default = arg is None
    if not default and (not isinstance(arg, (str, os.PathLike)) or not str(arg).strip()):
        raise GuardError("Claude folder path is empty or invalid")
    path = Path.home() / ".claude" if default else Path(arg)
    if not path.exists():
        if default:
            raise MissingDefaultDir("default Claude folder does not exist")
        raise GuardError("Claude folder does not exist")
    if not path.is_dir():
        raise GuardError("Claude folder is not a directory")
    if is_link_like(path):
        raise GuardError("Claude folder must not be a symlink or junction")
    return path


def analytics_dir(claude_dir):
    """Return claude_dir/analytics, creating it; refuse links and files."""
    target = Path(claude_dir) / "analytics"
    if is_link_like(target):
        raise GuardError("analytics folder must not be a symlink or junction")
    if target.exists() and not target.is_dir():
        raise GuardError("analytics path is not a directory")
    target.mkdir(exist_ok=True)
    if is_link_like(target):
        raise GuardError("analytics folder must not be a symlink or junction")
    return target


def _inside(child, parent):
    c = os.path.normcase(str(child))
    p = os.path.normcase(str(parent))
    return c == p or c.startswith(p.rstrip("\\/") + os.sep)


def atomic_write(path, data, allowed_dir):
    """Write bytes to path (temp file then rename); path must be inside allowed_dir."""
    if not isinstance(data, (bytes, bytearray)):
        raise GuardError("data must be bytes")
    path = Path(path)
    if ".." in path.parts:
        raise GuardError("parent references are not allowed")
    if path.suffix.lower() not in ALLOWED_SUFFIXES:
        raise GuardError("file type not allowed")
    allowed = Path(allowed_dir).resolve()
    parent = path.parent.resolve()
    if not parent.is_dir():
        raise GuardError("target folder does not exist")
    if not _inside(parent, allowed):
        raise GuardError("path is outside the allowed folder")
    target = parent / path.name
    if is_link_like(target):
        raise GuardError("target must not be a symlink")
    fd, tmp_name = tempfile.mkstemp(dir=str(parent), prefix=".cca-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(bytes(data))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _skip_to_newline(handle, chunk):
    """Consume the rest of an over-long line; True if a newline ended it."""
    while True:
        part = handle.readline(chunk)
        if not part:
            return False
        if part.endswith(b"\n"):
            return True


def read_jsonl(path, start_offset, max_line_bytes, max_bytes=None):
    """Read complete JSONL lines from start_offset.

    Returns (records, new_offset, parse_errors, skipped_long). new_offset only
    moves past newline-terminated lines, so a line still being written is left
    for the next run. A start_offset beyond the file size restarts at 0.
    max_bytes (optional) stops at the first line boundary at or after that many
    bytes were consumed.
    """
    records = []
    errors = 0
    skipped = 0
    with open(path, "rb") as handle:
        size = os.fstat(handle.fileno()).st_size
        offset = start_offset if type(start_offset) is int and 0 <= start_offset <= size else 0
        handle.seek(offset)
        first = offset == 0
        begin = offset
        limit = max(int(max_line_bytes), 1)
        while max_bytes is None or offset - begin < max_bytes:
            line = handle.readline(limit + 1)
            if not line:
                break
            complete = line.endswith(b"\n")
            if not complete and len(line) > limit:
                # over-long line: drop it only once its newline has arrived
                if not _skip_to_newline(handle, 65536):
                    break
                skipped += 1
                offset = handle.tell()
                first = False
                continue
            if not complete:
                break  # partial last line, leave for the next run
            offset = handle.tell()
            body = line.rstrip(b"\r\n")
            if first and body.startswith(b"\xef\xbb\xbf"):
                body = body[3:]
            first = False
            if len(body) > limit:
                skipped += 1
                continue
            if not body.strip():
                continue
            try:
                obj = json.loads(body.decode("utf-8"))
            except (ValueError, RecursionError):
                errors += 1
                continue
            if isinstance(obj, dict):
                records.append(obj)
            else:
                errors += 1
    return records, offset, errors, skipped
