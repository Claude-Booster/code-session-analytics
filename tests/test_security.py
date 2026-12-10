"""Static security rules and shipped-tree hygiene for the skill. Standard library only.

Banned names are never written as literals in this file; they are joined from
fragments so the tree scan can run over this file as well.
"""

import ast
import re
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
SCRIPTS = SKILL / "scripts"

# ---- banned names, assembled from fragments -----------------------------
EVAL = "ev" + "al"
EXEC = "ex" + "ec"
COMPILE = "comp" + "ile"
DUNDER_IMPORT = "__imp" + "ort__"
ENVIRON = "env" + "iron"
GETENV = "get" + "env"
PUTENV = "put" + "env"
SOCKET = "soc" + "ket"
SUBPROC = "sub" + "process"
URL_LIB = "url" + "lib"
HTTP = "ht" + "tp"
GETATTR = "get" + "attr"
SETATTR = "set" + "attr"
DELATTR = "del" + "attr"
GLOBALS = "glo" + "bals"
LOCALS = "loc" + "als"
IMPORTLIB = "import" + "lib"
SHELL = "sh" + "ell"
WRITE_B = "write_" + "bytes"
WRITE_T = "write_" + "text"
REQ = "req" + "uests"

BANNED_CALL_NAMES = {EVAL, EXEC, COMPILE, DUNDER_IMPORT, GETATTR, SETATTR, DELATTR, GLOBALS, LOCALS}
ENV_NAMES = {ENVIRON, GETENV, PUTENV, ENVIRON + "b"}
PROCESS_ATTRS = {"sys" + "tem", "po" + "pen", "start" + "file", "fo" + "rk", "spa" + "wn", "spa" + "wnl",
                 "spa" + "wnv", "exec" + "v", "exec" + "l", "exec" + "ve"}
# Only cca_io may change the file system.
WRITE_ATTRS = {"mkdir", "makedirs", "rename", "unlink", "rmdir", "rmtree", WRITE_B,
               WRITE_T, "touch", "chmod", "symlink_to", "hardlink_to", "copyfile",
               "copytree", "mkstemp", "mkdtemp", "NamedTemporaryFile",
               "TemporaryFile", "TemporaryDirectory"}
OPEN_ATTRS = {"open", "fdopen"}
IO_MODULE = "cca_io"
ALLOWED_IMPORTS = {"argparse", "base64", "datetime", "decimal", "hashlib", "html", "json", "math", "unicodedata",
                   "os", "pathlib", "re", "stat", "sys", "tempfile"}
ONLY_IO_IMPORTS = {"os", "tempfile"}


def local_modules():
    return {p.stem for p in SCRIPTS.glob("*.py")}


def _const_str(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


class Checker(ast.NodeVisitor):
    def __init__(self, module):
        self.module = module
        self.problems = []
        self.stack = []
        self.imports = set()

    def bad(self, node, text):
        self.problems.append("%s:%s %s" % (self.module, getattr(node, "lineno", "?"), text))

    def in_atomic_write(self):
        return self.module == IO_MODULE and "atomic_write" in self.stack

    def visit_FunctionDef(self, node):
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Import(self, node):
        for alias in node.names:
            self.note_import(node, alias.name)

    def visit_ImportFrom(self, node):
        if node.level:
            self.bad(node, "relative import")
        self.note_import(node, node.module or "")
        for alias in node.names:
            if alias.name in ENV_NAMES:
                self.bad(node, "environment import")

    def note_import(self, node, name):
        top = name.split(".")[0]
        self.imports.add(top)
        if top not in ALLOWED_IMPORTS and top not in local_modules():
            self.bad(node, "import not on the allowlist: " + top)
        if top in ONLY_IO_IMPORTS and self.module != IO_MODULE:
            self.bad(node, "only " + IO_MODULE + " may import " + top)

    def visit_Name(self, node):
        if node.id in ENV_NAMES:
            self.bad(node, "environment read")
        if node.id in BANNED_CALL_NAMES and isinstance(node.ctx, ast.Load):
            self.bad(node, "banned name " + node.id)
        self.generic_visit(node)

    def visit_Constant(self, node):
        if isinstance(node.value, str) and re.match(r"^\s*" + HTTP + "s?://", node.value):
            self.bad(node, "URL literal")

    def visit_Attribute(self, node):
        name = node.attr
        base = node.value.id if isinstance(node.value, ast.Name) else None
        if name in ENV_NAMES:
            self.bad(node, "environment read")
        if name in PROCESS_ATTRS:
            self.bad(node, "process call")
        if name in (EVAL, EXEC, COMPILE, DUNDER_IMPORT):
            self.bad(node, "banned attribute " + name)
        if name == "replace" and base == "os" and self.module != IO_MODULE:
            self.bad(node, "only " + IO_MODULE + " may call os.replace")
        if name in WRITE_ATTRS and self.module != IO_MODULE:
            self.bad(node, "only " + IO_MODULE + " may change the file system: " + name)
        if base in (SOCKET, SUBPROC, URL_LIB, IMPORTLIB):
            self.bad(node, "banned module use")
        self.generic_visit(node)

    def visit_keyword(self, node):
        if node.arg == SHELL:
            self.bad(node, "shell keyword")
        self.generic_visit(node)

    def visit_Call(self, node):
        func = node.func
        name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
        if name in ("open",) + tuple(OPEN_ATTRS):
            mode_node = None
            index = 1
            if isinstance(func, ast.Attribute) and func.attr == "open" and \
                    not (isinstance(func.value, ast.Name) and func.value.id in ("io", "os", "codecs")):
                index = 0  # Path.open(mode)
            if len(node.args) > index:
                mode_node = node.args[index]
            for kw in node.keywords:
                if kw.arg == "mode":
                    mode_node = kw.value
            mode = _const_str(mode_node) if mode_node is not None else None
            want = "wb" if self.in_atomic_write() else "rb"
            if mode != want:
                self.bad(node, "open must use the literal mode %r" % want)
        self.generic_visit(node)


def check_source(module, source):
    tree = ast.parse(source)
    checker = Checker(module)
    checker.visit(tree)
    return checker.problems


class ScriptRuleTests(unittest.TestCase):
    def test_scripts_exist(self):
        names = {p.stem for p in SCRIPTS.glob("*.py")}
        for needed in ("cc_analytics_index", "cca_io", "cca_parse", "cca_agg", "cca_schema", "cca_html"):
            self.assertIn(needed, names)

    def test_every_script_passes_the_rules(self):
        for path in sorted(SCRIPTS.glob("*.py")):
            with self.subTest(script=path.name):
                source = path.read_bytes().decode("utf-8")
                self.assertEqual(check_source(path.stem, source), [])

    def test_only_cca_io_imports_os_and_tempfile(self):
        for path in sorted(SCRIPTS.glob("*.py")):
            tree = ast.parse(path.read_bytes().decode("utf-8"))
            checker = Checker(path.stem)
            checker.visit(tree)
            if path.stem != IO_MODULE:
                self.assertFalse(checker.imports & ONLY_IO_IMPORTS, path.name)

    def test_no_import_inside_functions(self):
        for path in sorted(SCRIPTS.glob("*.py")):
            tree = ast.parse(path.read_bytes().decode("utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for inner in ast.walk(node):
                        self.assertNotIsInstance(inner, (ast.Import, ast.ImportFrom), path.name)

    def test_scripts_are_ascii_only(self):
        for path in sorted(SCRIPTS.glob("*.py")):
            path.read_bytes().decode("ascii")


class CheckerSelfTests(unittest.TestCase):
    """The rules must flag violations built in memory."""

    def flagged(self, source, module="cca_x"):
        return check_source(module, source)

    def test_clean_source_passes(self):
        self.assertEqual(self.flagged("import json\nwith open(p, 'rb') as f:\n    f.read()\n"), [])
        self.assertEqual(self.flagged("from pathlib import Path\nx = Path('a').read_bytes()\n"), [])

    def test_open_modes(self):
        self.assertTrue(self.flagged("open(p)\n"))
        self.assertTrue(self.flagged("open(p, 'r')\n"))
        self.assertTrue(self.flagged("open(p, 'wb')\n"))
        self.assertTrue(self.flagged("open(p, mode=m)\n"))
        self.assertTrue(self.flagged("p.open()\n"))
        self.assertEqual(self.flagged("open(p, mode='rb')\n"), [])
        self.assertEqual(self.flagged("p.open('rb')\n"), [])

    def test_write_open_only_inside_atomic_write(self):
        src = "import os\ndef atomic_write(fd):\n    os.fdopen(fd, 'wb')\n"
        self.assertEqual(self.flagged(src, IO_MODULE), [])
        self.assertTrue(self.flagged(src, "cca_other"))
        self.assertTrue(self.flagged("import os\ndef other(fd):\n    os.fdopen(fd, 'wb')\n", IO_MODULE))

    def test_file_system_changes_only_in_io(self):
        self.assertTrue(self.flagged("p.mkdir()\n"))
        self.assertTrue(self.flagged("import os\nos.replace(a, b)\n"))
        self.assertTrue(self.flagged("p.%s(b'')\n" % WRITE_B))
        self.assertTrue(self.flagged("p.unlink()\n"))
        self.assertEqual(self.flagged("import os\nos.replace(a, b)\np.mkdir()\n", IO_MODULE), [])
        self.assertEqual(self.flagged("x = 'a'.replace('a', 'b')\n"), [])

    def test_tempfile_import_only_in_io(self):
        self.assertTrue(self.flagged("import tempfile\n"))
        self.assertEqual(self.flagged("import tempfile\n", IO_MODULE), [])

    def test_environment_reads(self):
        self.assertTrue(self.flagged("import os\nx = os.%s['A']\n" % ENVIRON, IO_MODULE))
        self.assertTrue(self.flagged("import os\nx = os.%s('A')\n" % GETENV, IO_MODULE))
        self.assertTrue(self.flagged("from os import %s\n" % ENVIRON, IO_MODULE))

    def test_dynamic_code_and_reflection(self):
        for name in (EVAL, EXEC, COMPILE, DUNDER_IMPORT, GETATTR, SETATTR, GLOBALS):
            self.assertTrue(self.flagged("%s('x')\n" % name), name)
        self.assertTrue(self.flagged("import re\nre.%s('x')\n" % COMPILE))

    def test_network_process_and_import_allowlist(self):
        for mod in (SOCKET, SUBPROC, URL_LIB, HTTP + ".client", IMPORTLIB, "ctypes", "pickle", REQ):
            self.assertTrue(self.flagged("import %s\n" % mod), mod)
        self.assertTrue(self.flagged("from %s import run\n" % SUBPROC))
        self.assertTrue(self.flagged("import os\nos.%s('x')\n" % ("sys" + "tem"), IO_MODULE))
        self.assertTrue(self.flagged("f(%s=True)\n" % SHELL))
        self.assertTrue(self.flagged("u = '%s://example.org'\n" % (HTTP + "s")))

    def test_relative_import_flagged(self):
        self.assertTrue(self.flagged("from . import x\n"))


class SkillMdTests(unittest.TestCase):
    def load(self):
        path = SKILL / "SKILL.md"
        if not path.exists():
            self.fail("SKILL.md is missing")
        return path.read_bytes().decode("utf-8")

    def front(self, text):
        lines = text.split("\n")
        self.assertEqual(lines[0].strip(), "---")
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
        return lines[1:end]

    def field(self, lines, key):
        for i, line in enumerate(lines):
            if line.startswith(key + ":"):
                value = line[len(key) + 1:].strip()
                j = i + 1
                while j < len(lines) and lines[j].startswith((" ", "\t")):
                    value += " " + lines[j].strip()
                    j += 1
                if value[:1] in ("'", '"') and value[-1:] == value[:1]:
                    value = value[1:-1]
                return value
        return None

    def test_name_and_length(self):
        text = self.load()
        self.assertLess(len(text.split("\n")), 500)
        self.assertEqual(self.field(self.front(text), "name"), "code-session-analytics")

    def test_description_rules(self):
        desc = self.field(self.front(self.load()), "description")
        self.assertTrue(desc)
        self.assertLessEqual(len(desc), 1024)
        desc.encode("ascii")
        self.assertNotIn("<", desc)
        self.assertNotIn(">", desc)
        self.assertNotIn("\u2014", desc)
        self.assertIn("Use when", desc)
        self.assertIsNone(re.search(r"\b(I|you|your|my|me)\b", desc), "third person only")

    def test_description_has_no_steering_phrases(self):
        desc = self.field(self.front(self.load()), "description").lower()
        for phrase in ("ignore previous", "always use this skill", "do not use any other",
                       "must be used", "override"):
            self.assertNotIn(phrase, desc)

    def test_allowed_tools_exact(self):
        want = 'Read, Bash(python -B "*/code-session-analytics/scripts/cc_analytics_index.py" *)'
        self.assertEqual(self.field(self.front(self.load()), "allowed-tools"), want)

    def test_allowed_tools_has_no_colon_star_form(self):
        # Claude Code refuses a Bash pattern that starts with a wildcard and ends in
        # the legacy ":*" suffix, and it matches the raw command text, quotes included.
        # The skill writes the script path in double quotes, so the pattern quotes it
        # too and uses the space-star form.
        value = self.field(self.front(self.load()), "allowed-tools")
        self.assertNotIn(":*)", value)
        self.assertIsNone(re.search(r"Bash\([^)]*\*[^)]*:\*\)", value))
        self.assertIn('/cc_analytics_index.py" *)', value)

    def test_skill_md_is_ascii(self):
        self.load().encode("ascii")


class TreeHygieneTests(unittest.TestCase):
    # Folders that exist in a git clone but are not part of the shipped release set
    # (the release export leaves them out).
    NOT_SHIPPED = (".git", ".githooks", ".github")

    def files(self):
        return [p for p in sorted(SKILL.rglob("*"))
                if p.is_file() and p.relative_to(SKILL).parts[0] not in self.NOT_SHIPPED]

    def test_no_bytecode_or_cache(self):
        for path in SKILL.rglob("*"):
            self.assertNotEqual(path.suffix, ".pyc", str(path.relative_to(SKILL)))
            self.assertNotEqual(path.name, "__pycache__", str(path.relative_to(SKILL)))

    def test_no_non_ascii_or_hidden_characters(self):
        for path in self.files():
            if path.stat().st_size > 8 * 1024 * 1024:
                continue
            data = path.read_bytes()
            rel = str(path.relative_to(SKILL))
            try:
                text = data.decode("ascii")
            except UnicodeDecodeError:
                self.fail("non-ASCII byte in " + rel)
            for ch in text:
                self.assertFalse(ord(ch) < 32 and ch not in "\t\n\r", "control character in " + rel)
                self.assertNotEqual(ord(ch), 127, rel)

    def test_no_banned_name_literals_anywhere(self):
        patterns = [
            r"\b%s\b" % SOCKET, r"\b%s\b" % SUBPROC, r"\b%s\b" % URL_LIB, r"\b%s\b" % ENVIRON,
            r"\b%s\b" % GETENV, re.escape(DUNDER_IMPORT), r"%s\s*=\s*True" % SHELL,
            r"\b(?:%s|%s|%s)\s*\(" % (EVAL, EXEC, COMPILE),
            r"\.%s\(" % WRITE_B, r"\.%s\(" % WRITE_T, r"\b%s\b" % REQ,
        ]
        for path in self.files():
            if path.stat().st_size > 8 * 1024 * 1024:
                continue
            text = path.read_bytes().decode("ascii", "replace")
            for pattern in patterns:
                match = re.search(pattern, text)
                self.assertIsNone(match, "banned name in %s" % path.relative_to(SKILL))

    def test_no_baseline_or_scan_leftovers(self):
        for path in self.files():
            self.assertNotIn("baseline", path.name.lower())

    def test_tests_folder_has_no_temp_files(self):
        for path in HERE.iterdir():
            self.assertFalse(path.name.endswith(".tmp"), path.name)


if __name__ == "__main__":
    unittest.main()
