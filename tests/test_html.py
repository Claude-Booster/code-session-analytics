"""Tests for the dashboard renderer (scripts/cca_html.py). Standard library only."""

import base64
import hashlib
from html.parser import HTMLParser
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tests"))

import cca_html  # noqa: E402
import example_snapshots as ex  # noqa: E402

LT = chr(60)
TAG = "scr" + "ipt"
NOW = "2026-12-05T08:00:00Z"


def hostile():
    return [
        LT + TAG + ">alert(1)" + LT + "/" + TAG + ">",
        '">' + LT + "img src=x on" + "error=alert(1)>",
        "name&amp;" + LT + "b>bold" + LT + "/b>",
        "x' onmouse" + "over='alert(1)",
        "caf" + chr(233) + " " + chr(0x4E2D) + chr(0x6587),
        "a" * 300,
    ]


def three(snap_fn=ex.example_snapshot):
    return {s: snap_fn(s) for s in ("current", "project", "all")}


def page(snaps=None, default="project"):
    return cca_html.render_dashboard(snaps or three(), default, NOW)


class _Tags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []
        self.attrs = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attrs.extend(name for name, _ in attrs)


def parsed(text):
    p = _Tags()
    p.feed(text)
    return p


def style_block(text):
    m = re.search(r"<style>(.*?)</style>", text, re.S)
    assert m, "no style block"
    return m.group(1)


class TestSafetyShape(unittest.TestCase):
    def test_no_script_element(self):
        self.assertNotIn(LT + TAG, page().lower())

    def test_no_event_attributes(self):
        names = parsed(page()).attrs
        self.assertFalse([n for n in names if n.startswith("on")])

    def test_no_style_attributes(self):
        self.assertNotIn("style", parsed(page()).attrs)

    def test_no_external_urls_or_forms(self):
        text = page().lower().replace("http-equiv", "")
        self.assertNotIn("http", text)
        self.assertNotIn("//", text.replace("<!--", ""))
        self.assertNotIn(LT + "form", text)
        self.assertNotIn(LT + "iframe", text)
        self.assertNotIn(LT + "link", text)
        self.assertNotIn(LT + "img", text)

    def test_csp_hash_matches_style_block(self):
        text = page()
        m = re.search(r'http-equiv="Content-Security-Policy" content="([^"]*)"', text)
        self.assertIsNotNone(m)
        csp = m.group(1)
        self.assertIn("default-src 'none'", csp)
        digest = base64.b64encode(hashlib.sha256(style_block(text).encode("utf-8")).digest())
        self.assertIn("style-src 'sha256-%s'" % digest.decode("ascii"), csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertNotIn("script-src", csp)

    def test_output_is_ascii(self):
        snaps = three(lambda s: ex.hostile_snapshot(hostile()))
        text = page(snaps)
        text.encode("ascii")

    def test_deterministic(self):
        self.assertEqual(page(), page())

    def test_hostile_strings_are_escaped(self):
        snaps = three(lambda s: ex.hostile_snapshot(hostile()))
        text = page(snaps)
        self.assertNotIn(LT + TAG, text.lower())
        self.assertNotIn(LT + "img", text.lower())
        self.assertNotIn(LT + "b>", text)
        found = parsed(text)
        self.assertFalse([n for n in found.attrs if n.startswith("on") or n == "style"])
        self.assertNotIn("img", found.tags)
        self.assertNotIn(TAG, found.tags)
        self.assertNotIn("b", found.tags)
        self.assertIn("&lt;", text)
        self.assertIn("&amp;amp;", text)
        self.assertIn("&#233;", text)

    def test_very_long_names_are_shortened(self):
        text = page(three(lambda s: ex.hostile_snapshot(hostile())))
        self.assertNotIn("a" * 100, text)


class TestStructure(unittest.TestCase):
    def test_document_basics(self):
        text = page()
        self.assertTrue(text.startswith("<!DOCTYPE html>"))
        self.assertIn('<html lang="en">', text)
        self.assertIn('<meta charset="utf-8">', text)
        self.assertIn('name="viewport"', text)
        self.assertIn("<title>", text)

    def test_landmarks_and_skip_link(self):
        text = page()
        for needle in ("<header", "<main", "<footer", '<nav aria-label="Scope"'):
            self.assertIn(needle, text)
        self.assertRegex(text, r'<a class="skip" href="#readouts">')
        self.assertIn('id="readouts"', text)

    def test_three_scope_sections_and_default(self):
        text = page(default="all")
        for s in ("current", "project", "all"):
            self.assertIn('id="scope-%s"' % s, text)
            self.assertIn('href="#scope-%s"' % s, text)
        self.assertEqual(len(re.findall(r'class="scope is-default"', text)), 1)
        self.assertRegex(text, r'<section class="scope is-default" id="scope-all"')
        self.assertRegex(text, r'aria-current="page"')

    def test_css_supports_target_switching_without_script(self):
        css = style_block(page())
        self.assertIn(":target", css)
        self.assertIn(":focus-visible", css)
        self.assertIn("prefers-color-scheme: dark", css)
        self.assertIn("prefers-reduced-motion", css)
        self.assertNotIn("@import", css)
        self.assertNotIn("url(", css)

    def test_tables_have_headers_and_captions(self):
        text = page()
        self.assertIn('<th scope="col">', text)
        self.assertIn("<caption>", text)

    def test_charts_are_labelled(self):
        text = page()
        self.assertRegex(text, r'<svg[^>]*role="img"[^>]*aria-labelledby=')
        self.assertIn("<title", text)
        self.assertNotIn("xmlns", text)

    def test_provenance_badges_present(self):
        text = page()
        self.assertIn(">estimated<", text)
        self.assertIn(">derived<", text)

    def test_readouts_show_known_numbers(self):
        text = page()
        self.assertIn("$1.52", text)
        self.assertIn("120,000", text)
        self.assertIn("18,000", text)
        self.assertIn("0.43", text)
        self.assertIn("210", text)

    def test_null_values_render_as_na(self):
        snap = ex.example_snapshot("project")
        snap["totals"]["cache_hit_ratio"] = None
        snap["totals"]["estimated_cost_usd"] = None
        text = page({"current": None, "project": snap, "all": None}, "project")
        self.assertIn("n/a", text)

    def test_model_table_shows_token_counts(self):
        text = page()
        models = text.split("<caption>Models</caption>")[1].split("</table>")[0]
        for needle in ("120,000", "18,000", "90,000", "$1.52"):
            self.assertIn(needle, models)

    def test_example_snapshots_follow_the_real_schema(self):
        import cca_schema
        for scope in ("current", "project", "all"):
            result = cca_schema.validate_snapshot(ex.example_snapshot(scope))
            self.assertEqual(list(result), [], result)

    def test_session_block_null_fields_are_na(self):
        snap = ex.example_snapshot("current")
        snap["current_session"]["branch"] = None
        snap["current_session"]["model"] = None
        text = page({"current": snap, "project": None, "all": None}, "current")
        block = text.split('<dl class="session">')[1].split("</dl>")[0]
        self.assertNotIn("None", block)
        self.assertIn("<dd>n/a</dd>", block)

    def test_format_characters_are_replaced(self):
        for ch in (chr(0x200B), chr(0x202E), chr(0x2066), chr(0x85)):
            self.assertNotIn(ch, cca_html.short("a" + ch + "b"))
            self.assertEqual(cca_html.short("a" + ch + "b"), "a?b")
            self.assertNotIn("&#8238;", cca_html.esc("a" + chr(0x202E) + "b"))

    def test_current_session_block(self):
        text = page()
        self.assertIn("76%", text)
        self.assertIn("200,000", text)
        self.assertIn("feature/demo", text)

    def test_last_refreshed_shown(self):
        self.assertIn("Last refreshed", page())
        self.assertIn(NOW, page())


class TestStates(unittest.TestCase):
    def test_empty_state(self):
        snaps = {s: ex.empty_snapshot(s) for s in ("current", "project", "all")}
        text = page(snaps)
        self.assertIn("No Claude Code usage found", text)
        self.assertNotIn("<svg", text.split('id="scope-project"')[1].split("</section>")[0])

    def test_missing_scope_is_empty_state_not_error(self):
        text = page({"current": None, "project": ex.example_snapshot("project"), "all": None})
        self.assertGreaterEqual(text.count("No Claude Code usage found"), 2)

    def test_partial_state_notice(self):
        snaps = {s: ex.partial_snapshot() for s in ("current", "project", "all")}
        text = page(snaps)
        self.assertIn("Some figures are partial", text)
        self.assertIn("no price entry", text)

    def test_anomaly_callout(self):
        snaps = {s: ex.anomaly_snapshot() for s in ("current", "project", "all")}
        text = page(snaps)
        self.assertIn("High cost", text)
        self.assertIn("Low cache use", text)
        self.assertIn("Many tool errors", text)

    def test_no_anomaly_means_no_callout(self):
        self.assertNotIn("High cost", page())

    def test_unknown_default_scope_falls_back(self):
        text = cca_html.render_dashboard(three(), "bogus", NOW)
        self.assertEqual(len(re.findall(r'class="scope is-default"', text)), 1)

    def test_large_series_is_capped(self):
        snap = ex.example_snapshot("project")
        base = snap["series"][0]
        snap["series"] = [dict(base, date="2026-10-%02d" % (1 + i % 28) if i < 28
                               else "2026-09-%02d" % (1 + i % 28)) for i in range(200)]
        text = page({"current": None, "project": snap, "all": None})
        self.assertLess(len(text), 400000)


class TestHelpers(unittest.TestCase):
    def test_daily_rows_group_and_sort(self):
        rows = cca_html.daily_rows(ex.example_snapshot("project")["series"])
        dates = [r["date"] for r in rows]
        self.assertEqual(dates, sorted(dates))
        mixed = ex.example_snapshot("project")["series"] + [dict(ex.example_snapshot("project")["series"][0], date=None)]
        again = [r["date"] for r in cca_html.daily_rows(mixed)]
        self.assertIsNone(again[-1])
        self.assertEqual(again[:-1], sorted(again[:-1]))
        self.assertEqual(sum(r["output"] for r in rows),
                         sum(x["output_tokens"] for x in ex.example_snapshot("project")["series"]))

    def test_kpis_shape(self):
        items = cca_html.kpis(ex.example_snapshot("project"))
        labels = [i["label"] for i in items]
        self.assertEqual(labels[0], "Estimated cost")
        for i in items:
            self.assertIn("value", i)
            self.assertIn("badge", i)

    def test_formatters(self):
        self.assertEqual(cca_html.fmt_int(1234567), "1,234,567")
        self.assertEqual(cca_html.fmt_int(None), "n/a")
        self.assertEqual(cca_html.fmt_usd(1.5), "$1.50")
        self.assertEqual(cca_html.fmt_usd(None), "n/a")
        self.assertEqual(cca_html.fmt_ratio(0.4286), "0.43")
        self.assertEqual(cca_html.compact(12345), "12.3k")
        self.assertEqual(cca_html.compact(999), "999")
        self.assertEqual(cca_html.compact(2500000), "2.5M")

    def test_bars_svg_without_rows_is_empty(self):
        self.assertEqual(cca_html.bars_svg([], "Daily tokens", "t1"), "")


class TestExamples(unittest.TestCase):
    def test_assets_match_generator(self):
        import make_examples
        for name, body in make_examples.build_all().items():
            path = os.path.join(ROOT, "assets", name)
            with open(path, "rb") as fh:
                self.assertEqual(fh.read(), (body + chr(10)).encode("ascii"), name)


if __name__ == "__main__":
    unittest.main()
