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
import synth  # noqa: E402


class TmpCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tmp = Path(self._td.name).resolve()


def fake_reparse_stat(real):
    """A stat result that looks like a Windows junction (reparse point)."""
    class S:
        st_mode = real.st_mode
        st_file_attributes = 0x400
    return S()


class ResolveClaudeDirTests(TmpCase):
    def test_missing_dir_rejected(self):
        with self.assertRaises(cca_io.GuardError):
            cca_io.resolve_claude_dir(str(self.tmp / "nope"))

    def test_file_instead_of_dir_rejected(self):
        f = self.tmp / "afile"
        synth.put(f, b"x")
        with self.assertRaises(cca_io.GuardError):
            cca_io.resolve_claude_dir(str(f))

    def test_empty_or_blank_arg_rejected(self):
        for bad in ("", " ", "\t\n  "):
            with self.assertRaises(cca_io.GuardError, msg=repr(bad)):
                cca_io.resolve_claude_dir(bad)

    def test_valid_dir_returned(self):
        d = self.tmp / "c"
        d.mkdir()
        self.assertEqual(cca_io.resolve_claude_dir(str(d)), d)

    def test_symlink_rejected(self):
        real = self.tmp / "real"
        real.mkdir()
        link = self.tmp / "link"
        try:
            os.symlink(real, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation not permitted here")
        with self.assertRaises(cca_io.GuardError):
            cca_io.resolve_claude_dir(str(link))

    def test_junction_like_rejected(self):
        d = self.tmp / "j"
        d.mkdir()
        real_lstat = os.lstat

        def fake(p, *a, **k):
            st = real_lstat(p, *a, **k)
            return fake_reparse_stat(st) if Path(p) == d else st

        with mock.patch.object(cca_io.os, "lstat", fake):
            with self.assertRaises(cca_io.GuardError):
                cca_io.resolve_claude_dir(str(d))

    def test_none_uses_home_dot_claude(self):
        (self.tmp / ".claude").mkdir()
        with mock.patch.object(Path, "home", return_value=self.tmp):
            self.assertEqual(cca_io.resolve_claude_dir(None), self.tmp / ".claude")

    def test_none_with_missing_home_dir_raises_missing_default(self):
        with mock.patch.object(Path, "home", return_value=self.tmp):
            with self.assertRaises(cca_io.MissingDefaultDir) as cm:
                cca_io.resolve_claude_dir(None)
        self.assertIsInstance(cm.exception, cca_io.GuardError)

    def test_explicit_missing_is_plain_guard_error_not_missing_default(self):
        with self.assertRaises(cca_io.GuardError) as cm:
            cca_io.resolve_claude_dir(str(self.tmp / "nope"))
        self.assertNotIsInstance(cm.exception, cca_io.MissingDefaultDir)

    def test_default_that_is_a_file_is_plain_guard_error(self):
        synth.put((self.tmp / ".claude"), b"x")
        with mock.patch.object(Path, "home", return_value=self.tmp):
            with self.assertRaises(cca_io.GuardError) as cm:
                cca_io.resolve_claude_dir(None)
        self.assertNotIsInstance(cm.exception, cca_io.MissingDefaultDir)


class IsLinkLikeTests(TmpCase):
    def test_plain_dir_and_file_not_link(self):
        f = self.tmp / "f"
        synth.put(f, b"x")
        self.assertFalse(cca_io.is_link_like(self.tmp))
        self.assertFalse(cca_io.is_link_like(f))

    def test_missing_path_not_link(self):
        self.assertFalse(cca_io.is_link_like(self.tmp / "missing"))

    def test_reparse_attribute_is_link_like(self):
        d = self.tmp / "j"
        d.mkdir()
        real_lstat = os.lstat

        def fake(p, *a, **k):
            st = real_lstat(p, *a, **k)
            return fake_reparse_stat(st) if Path(p) == d else st

        with mock.patch.object(cca_io.os, "lstat", fake):
            self.assertTrue(cca_io.is_link_like(d))

    def test_symlink_is_link_like(self):
        real = self.tmp / "real"
        real.mkdir()
        link = self.tmp / "link"
        try:
            os.symlink(real, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation not permitted here")
        self.assertTrue(cca_io.is_link_like(link))


class AnalyticsDirTests(TmpCase):
    def test_creates_and_returns(self):
        out = cca_io.analytics_dir(self.tmp)
        self.assertEqual(out, self.tmp / "analytics")
        self.assertTrue(out.is_dir())
        self.assertEqual(cca_io.analytics_dir(self.tmp), out)

    def test_refuses_link_like(self):
        (self.tmp / "analytics").mkdir()
        real_lstat = os.lstat
        target = self.tmp / "analytics"

        def fake(p, *a, **k):
            st = real_lstat(p, *a, **k)
            return fake_reparse_stat(st) if Path(p) == target else st

        with mock.patch.object(cca_io.os, "lstat", fake):
            with self.assertRaises(cca_io.GuardError):
                cca_io.analytics_dir(self.tmp)

    def test_refuses_file_named_analytics(self):
        synth.put((self.tmp / "analytics"), b"x")
        with self.assertRaises(cca_io.GuardError):
            cca_io.analytics_dir(self.tmp)


class AtomicWriteTests(TmpCase):
    def setUp(self):
        super().setUp()
        self.allowed = self.tmp / "analytics"
        self.allowed.mkdir()

    def test_writes_bytes(self):
        p = self.allowed / "a.json"
        cca_io.atomic_write(p, b"{}", self.allowed)
        self.assertEqual(p.read_bytes(), b"{}")
        self.assertEqual([x.name for x in self.allowed.iterdir()], ["a.json"])

    def test_overwrites_existing(self):
        p = self.allowed / "a.html"
        cca_io.atomic_write(p, b"one", self.allowed)
        cca_io.atomic_write(p, b"two", self.allowed)
        self.assertEqual(p.read_bytes(), b"two")

    def test_log_suffix_allowed(self):
        cca_io.atomic_write(self.allowed / "run.log", b"x", self.allowed)

    def test_outside_dir_rejected(self):
        with self.assertRaises(cca_io.GuardError):
            cca_io.atomic_write(self.tmp / "evil.json", b"x", self.allowed)
        self.assertFalse((self.tmp / "evil.json").exists())

    def test_sibling_prefix_dir_rejected(self):
        other = self.tmp / "analytics-evil"
        other.mkdir()
        with self.assertRaises(cca_io.GuardError):
            cca_io.atomic_write(other / "a.json", b"x", self.allowed)

    def test_wrong_suffix_rejected(self):
        for name in ("a.py", "a.txt", "a", "a.json.exe", "a.JSONX"):
            with self.assertRaises(cca_io.GuardError, msg=name):
                cca_io.atomic_write(self.allowed / name, b"x", self.allowed)

    def test_dotdot_rejected(self):
        p = self.allowed / ".." / "analytics" / "a.json"
        with self.assertRaises(cca_io.GuardError):
            cca_io.atomic_write(p, b"x", self.allowed)

    def test_missing_parent_rejected(self):
        with self.assertRaises(cca_io.GuardError):
            cca_io.atomic_write(self.allowed / "sub" / "a.json", b"x", self.allowed)

    def test_non_bytes_rejected(self):
        with self.assertRaises(cca_io.GuardError):
            cca_io.atomic_write(self.allowed / "a.json", "text", self.allowed)

    def test_temp_cleaned_when_replace_denied(self):
        p = self.allowed / "a.json"
        synth.put(p, b"old")
        with mock.patch.object(cca_io.os, "replace", side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                cca_io.atomic_write(p, b"new", self.allowed)
        self.assertEqual(p.read_bytes(), b"old")
        self.assertEqual([x.name for x in self.allowed.iterdir()], ["a.json"])

    def test_temp_cleaned_when_write_fails(self):
        p = self.allowed / "a.json"
        with mock.patch.object(cca_io.os, "fsync", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                cca_io.atomic_write(p, b"new", self.allowed)
        self.assertEqual(list(self.allowed.iterdir()), [])


class ReadJsonlTests(TmpCase):
    def write(self, data):
        p = self.tmp / "t.jsonl"
        synth.put(p, data)
        return p

    def test_empty_file(self):
        p = self.write(b"")
        self.assertEqual(cca_io.read_jsonl(p, 0, 1000), ([], 0, 0, 0))

    def test_one_complete_line(self):
        data = b'{"a":1}\n'
        recs, off, errs, long_ = cca_io.read_jsonl(self.write(data), 0, 1000)
        self.assertEqual((recs, off, errs, long_), ([{"a": 1}], len(data), 0, 0))

    def test_trailing_partial_line_left_for_next_run(self):
        first = b'{"a":1}\n'
        data = first + b'{"b":2'
        p = self.write(data)
        recs, off, errs, _ = cca_io.read_jsonl(p, 0, 1000)
        self.assertEqual(recs, [{"a": 1}])
        self.assertEqual(off, len(first))
        self.assertEqual(errs, 0)
        # The writer finishes the line; the next run picks it up exactly once.
        synth.put(p, data + b"}\n")
        recs2, off2, errs2, _ = cca_io.read_jsonl(p, off, 1000)
        self.assertEqual(recs2, [{"b": 2}])
        self.assertEqual(off2, len(data) + 2)
        self.assertEqual(errs2, 0)

    def test_only_partial_line_does_not_advance(self):
        recs, off, errs, long_ = cca_io.read_jsonl(self.write(b'{"a":'), 0, 1000)
        self.assertEqual((recs, off, errs, long_), ([], 0, 0, 0))

    def test_resume_from_offset(self):
        data = b'{"a":1}\n{"a":2}\n'
        recs, off, _, _ = cca_io.read_jsonl(self.write(data), 8, 1000)
        self.assertEqual(recs, [{"a": 2}])
        self.assertEqual(off, len(data))

    def test_offset_at_eof_returns_nothing(self):
        data = b'{"a":1}\n'
        recs, off, _, _ = cca_io.read_jsonl(self.write(data), len(data), 1000)
        self.assertEqual((recs, off), ([], len(data)))

    def test_offset_past_eof_restarts_at_zero(self):
        data = b'{"a":1}\n'
        recs, off, _, _ = cca_io.read_jsonl(self.write(data), 9999, 1000)
        self.assertEqual(recs, [{"a": 1}])
        self.assertEqual(off, len(data))

    def test_bool_offset_restarts_at_zero(self):
        recs, _, _, _ = cca_io.read_jsonl(self.write(b'{"a":1}\n{"a":2}\n'), True, 1000)
        self.assertEqual(recs, [{"a": 1}, {"a": 2}])

    def test_negative_offset_restarts_at_zero(self):
        recs, _, _, _ = cca_io.read_jsonl(self.write(b'{"a":1}\n'), -5, 1000)
        self.assertEqual(recs, [{"a": 1}])

    def test_over_long_line_skipped_and_counted(self):
        big = b'{"k":"' + b"x" * 300 + b'"}\n'
        data = b'{"a":1}\n' + big + b'{"a":2}\n'
        recs, off, errs, long_ = cca_io.read_jsonl(self.write(data), 0, 100)
        self.assertEqual(recs, [{"a": 1}, {"a": 2}])
        self.assertEqual((errs, long_), (0, 1))
        self.assertEqual(off, len(data))

    def test_line_exactly_at_limit_is_kept(self):
        body = b'{"k":"' + b"x" * 20 + b'"}'
        data = body + b"\n"
        recs, _, _, long_ = cca_io.read_jsonl(self.write(data), 0, len(body))
        self.assertEqual(len(recs), 1)
        self.assertEqual(long_, 0)

    def test_over_long_partial_tail_not_consumed(self):
        data = b'{"a":1}\n' + b"y" * 500
        recs, off, errs, long_ = cca_io.read_jsonl(self.write(data), 0, 100)
        self.assertEqual(recs, [{"a": 1}])
        self.assertEqual(off, 8)
        self.assertEqual((errs, long_), (0, 0))

    def test_binary_garbage_counted_as_parse_error(self):
        data = b'{"a":1}\n' + bytes(range(128, 256)) + b"\n" + b'{"a":2}\n'
        recs, off, errs, long_ = cca_io.read_jsonl(self.write(data), 0, 1000)
        self.assertEqual(recs, [{"a": 1}, {"a": 2}])
        self.assertEqual((errs, long_), (1, 0))
        self.assertEqual(off, len(data))

    def test_null_bytes_and_bad_json_counted(self):
        data = b'{"a":\x001}\n' + b"not json\n" + b'{"a":3}\n'
        recs, _, errs, _ = cca_io.read_jsonl(self.write(data), 0, 1000)
        self.assertEqual(recs, [{"a": 3}])
        self.assertEqual(errs, 2)

    def test_non_object_json_counted_as_error(self):
        data = b"[1,2]\n123\n\"s\"\nnull\n" + b'{"a":1}\n'
        recs, _, errs, _ = cca_io.read_jsonl(self.write(data), 0, 1000)
        self.assertEqual(recs, [{"a": 1}])
        self.assertEqual(errs, 4)

    def test_blank_lines_ignored_without_error(self):
        data = b'\n   \n{"a":1}\n\n'
        recs, off, errs, _ = cca_io.read_jsonl(self.write(data), 0, 1000)
        self.assertEqual((recs, errs, off), ([{"a": 1}], 0, len(data)))

    def test_crlf_lines(self):
        data = b'{"a":1}\r\n{"a":2}\r\n'
        recs, off, errs, _ = cca_io.read_jsonl(self.write(data), 0, 1000)
        self.assertEqual((recs, errs, off), ([{"a": 1}, {"a": 2}], 0, len(data)))

    def test_bom_at_start_stripped(self):
        data = b'\xef\xbb\xbf{"a":1}\n{"a":2}\n'
        recs, _, errs, _ = cca_io.read_jsonl(self.write(data), 0, 1000)
        self.assertEqual((recs, errs), ([{"a": 1}, {"a": 2}], 0))

    def test_deeply_nested_json_is_a_parse_error_not_a_crash(self):
        data = b"[" * 200000 + b"]" * 200000 + b"\n" + b'{"a":1}\n'
        recs, _, errs, _ = cca_io.read_jsonl(self.write(data), 0, 10 ** 7)
        self.assertEqual(recs, [{"a": 1}])
        self.assertEqual(errs, 1)

    def test_max_bytes_stops_at_line_boundary(self):
        data = b'{"a":1}\n{"a":2}\n{"a":3}\n'
        recs, off, _, _ = cca_io.read_jsonl(self.write(data), 0, 1000, max_bytes=10)
        self.assertEqual(recs, [{"a": 1}, {"a": 2}])
        self.assertEqual(off, 16)

    def test_make_transcript_round_trip(self):
        data = synth.make_transcript([{"a": 1}, b"garbage", "raw"])
        recs, off, errs, _ = cca_io.read_jsonl(self.write(data), 0, 1000)
        self.assertEqual(recs, [{"a": 1}])
        self.assertEqual(errs, 2)
        self.assertEqual(off, len(data))


if __name__ == "__main__":
    unittest.main()
