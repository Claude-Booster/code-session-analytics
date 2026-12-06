"""Generate the README graphics from synthetic data (no real transcripts, no network).

Run from the skill folder:  python -B tests/make_examples.py
The pictures share their data helpers with scripts/cca_html.py (kpis, daily_rows, bars_svg),
but use a separate SVG emitter, so they cannot drift from the real dashboard numbers.
Output is deterministic: running it twice gives identical bytes.
"""

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tests"))

import cca_html  # noqa: E402
import example_snapshots as ex  # noqa: E402

ASSETS = os.path.join(ROOT, "assets")
FONT = "'Palatino Linotype', Palatino, 'Book Antiqua', Georgia, serif"
esc = cca_html.esc
NS = "http:" + "//www.w3.org/2000/svg"

STYLE = """
.bg{fill:#EDF0E8}.sheet{fill:#F7F9F3}.rule{stroke:#B5C0AF;fill:none}.grid{stroke:#DDE3D6}
.ink{fill:#1B2A41}.muted{fill:#4F5D69}.blue{fill:#2F5DA8}.amber{fill:#8F5206}
.amberbg{fill:#F6E7C9}.pale{fill:#A9BEDF}.line{stroke:#1B2A41;fill:none}
.b-out{fill:#1B2A41}.b-in{fill:#2F5DA8}.b-cr{fill:#A9BEDF}
.gridline{stroke:#DDE3D6}.axis{stroke:#B5C0AF}.tick{fill:#4F5D69;font-size:11px}
text{font-family:%s}
.h1{font-size:34px;font-weight:600}.h2{font-size:20px;font-weight:600}.p{font-size:15px}
.s{font-size:13px}.big{font-size:44px;font-weight:600}.mid{font-size:24px;font-weight:600}
@media (prefers-color-scheme: dark){.bg{fill:#111A21}.sheet{fill:#18232C}.rule{stroke:#34444F}
.grid{stroke:#1D2A33}.ink{fill:#E4EAF0}.muted{fill:#A2AFBA}.blue{fill:#86A9E6}.amber{fill:#E6A650}
.amberbg{fill:#3A2D14}.pale{fill:#3A5679}.line{stroke:#E4EAF0}.b-out{fill:#E4EAF0}.b-in{fill:#86A9E6}
.b-cr{fill:#3A5679}.gridline{stroke:#1D2A33}.axis{stroke:#34444F}.tick{fill:#A2AFBA}}
""" % FONT


def open_svg(w, h, title, desc):
    return ('<svg xmlns="' + NS + '" viewBox="0 0 %d %d" width="%d" height="%d" role="img" aria-labelledby="t d">'
            "<title id=\"t\">%s</title><desc id=\"d\">%s</desc><style>%s</style>"
            '<defs><pattern id="g" width="24" height="24" patternUnits="userSpaceOnUse">'
            '<path class="grid" d="M24 0H0V24" fill="none" stroke-width="1"/></pattern></defs>'
            '<rect class="bg" width="%d" height="%d"/><rect width="%d" height="%d" fill="url(#g)"/>'
            % (w, h, w, h, esc(title), esc(desc), STYLE, w, h, w, h))


def text(x, y, s, cls="p ink", anchor=None):
    a = ' text-anchor="%s"' % anchor if anchor else ""
    return '<text x="%s" y="%s" class="%s"%s>%s</text>' % (x, y, cls, a, esc(s))


def dashboard_picture(scope, snap):
    w, h = 960, 640
    out = [open_svg(w, h, "Code Session Analytics dashboard, %s scope" % cca_html.SCOPE_NAMES[scope],
                    "Synthetic example: cost, tokens, cache hit ratio and a daily token chart.")]
    out.append(text(40, 62, "Claude Code usage", "h1 ink"))
    out.append(text(40, 88, "Counted from files on this computer. Nothing is sent anywhere.", "p muted"))
    x = 40
    for s in cca_html.SCOPES:
        name = cca_html.SCOPE_NAMES[s]
        out.append(text(x, 126, name, "p ink" if s == scope else "p muted"))
        width = 8.2 * len(name)
        if s == scope:
            out.append('<rect class="ink" x="%d" y="134" width="%d" height="3"/>' % (x, width))
        x += int(width) + 32
    out.append('<rect class="rule" x="40" y="140" width="880" height="1" fill="none"/>')
    items = cca_html.kpis(snap)[:6]
    out.append('<rect class="sheet rule" x="40" y="160" width="880" height="104" stroke-width="1"/>')
    out.append(text(60, 186, items[0]["label"], "s muted"))
    out.append(text(60, 236, items[0]["value"], "big ink"))
    out.append(text(60, 256, items[0]["note"] + " (estimated)", "s muted"))
    col = 330
    for it in items[1:]:
        out.append('<rect class="rule" x="%d" y="160" width="1" height="104"/>' % (col - 14))
        out.append(text(col, 186, it["label"], "s muted"))
        out.append(text(col, 224, it["value"], "mid ink"))
        out.append(text(col, 246, it["badge"], "s blue"))
        col += 118
    rows = cca_html.daily_rows(snap["series"])
    chart = cca_html.bars_svg(rows, "Daily token use", "pic-" + scope)
    chart = chart.replace("<svg ", '<svg x="40" y="300" width="880" height="316" ', 1)
    chart = re.sub(r' role="img" aria-labelledby="[^"]*"', "", chart, count=1)
    chart = re.sub(r'<title id="[^"]*">[^<]*</title>', "", chart, count=1)
    out.append('<rect class="sheet rule" x="40" y="292" width="880" height="332" stroke-width="1"/>')
    out.append(text(56, 318, "Daily tokens", "h2 ink"))
    kx = 640
    for cls, label in (("b-out", "Output"), ("b-in", "Input"), ("b-cr", "Cache read")):
        out.append('<rect class="%s" x="%d" y="306" width="12" height="12"/>' % (cls, kx))
        out.append(text(kx + 18, 317, label, "s muted"))
        kx += 18 + int(7.4 * len(label)) + 22
    out.append(chart.replace('x="40" y="300" width="880" height="316"',
                             'x="56" y="324" width="848" height="290"'))
    out.append("</svg>")
    return "".join(out)


def banner():
    out = [open_svg(1200, 320, "Code Session Analytics",
                    "A view, built from files read read-only, of Claude Code tokens, estimated cost and context.")]
    out.append(text(60, 112, "Code Session Analytics", "h1 ink").replace('class="h1 ink"', 'class="big ink"'))
    out.append(text(60, 160, "See what your Claude Code sessions cost, before the bill does.", "h2 ink"))
    out.append(text(60, 200, "Tokens, estimated cost, cache use and tool activity for one session,", "p muted"))
    out.append(text(60, 224, "one project or everything on this machine. Reads your files read-only, no network.", "p muted"))
    out.append(text(60, 276, "estimated cost  |  derived counts  |  metadata only", "s blue"))
    rows = cca_html.daily_rows(ex.example_snapshot("all")["series"])
    chart = cca_html.bars_svg(rows, "Daily tokens", "banner")
    chart = re.sub(r' role="img" aria-labelledby="[^"]*"', "", chart, count=1)
    chart = re.sub(r'<title id="[^"]*">[^<]*</title>', "", chart, count=1)
    chart = chart.replace("<svg ", '<svg x="660" y="40" width="500" height="240" ', 1)
    out.append('<rect class="sheet rule" x="650" y="30" width="520" height="260" stroke-width="1"/>')
    out.append(chart)
    out.append("</svg>")
    return "".join(out)


def box(x, y, w, h, title, lines, accent="ink"):
    out = ['<rect class="sheet rule" x="%d" y="%d" width="%d" height="%d" stroke-width="1"/>' % (x, y, w, h),
           '<rect class="%s" x="%d" y="%d" width="4" height="%d"/>' % (accent, x, y, h),
           text(x + 18, y + 28, title, "h2 ink")]
    for i, line in enumerate(lines):
        out.append(text(x + 18, y + 54 + 20 * i, line, "s muted"))
    return "".join(out)


def arrow(x1, y, x2):
    return ('<path class="line" d="M%d %d H%d" stroke-width="2"/>'
            '<path class="line" d="M%d %d L%d %d L%d %d" stroke-width="2"/>'
            % (x1, y, x2, x2 - 9, y - 6, x2, y, x2 - 9, y + 6))


def flow():
    out = [open_svg(1100, 380, "How Code Session Analytics works",
                    "Local files are read by the indexer, which writes a snapshot and a dashboard.")]
    out.append(box(30, 40, 290, 150, "On your machine", ["Claude Code transcripts", "status-line ledger (optional)",
                                                          "hook ledger (optional)", "read-only, never changed"]))
    out.append(arrow(322, 115, 388))
    out.append(box(390, 40, 290, 150, "Indexer", ["Python, standard library only", "counts tokens, cost, tools",
                                                  "no network, no stored text", "writes only its own folder"], "blue"))
    out.append(arrow(682, 115, 748))
    out.append(box(750, 40, 320, 150, "Your folder: analytics", ["analytics_snapshot.json", "dashboard.html (no script)",
                                                                  "index.json, run.log (counts only)"]))
    out.append(text(30, 236, "Other skills read the snapshot. This skill never calls them.", "h2 ink"))
    out.append(box(30, 256, 320, 100, "Visual output", ["draws the daily series as a chart"], "pale"))
    out.append(box(390, 256, 320, 100, "Structured reports", ["weekly totals as a report section"], "pale"))
    out.append(box(750, 256, 320, 100, "Incident triage", ["cost spike windows by UTC time"], "pale"))
    out.append("</svg>")
    return "".join(out)


def privacy():
    out = [open_svg(960, 400, "What the snapshot holds and what it never holds",
                    "Left: a metrics-only snapshot excerpt. Right: items the skill never stores or does.")]
    out.append('<rect class="sheet rule" x="30" y="30" width="440" height="340" stroke-width="1"/>')
    out.append(text(50, 64, "analytics_snapshot.json (excerpt)", "h2 ink"))
    lines = ['"scope": "project",', '"project": {"id": "a1b2c3d4e5", "label": "demo-api"},',
             '"totals": {', '  "sessions": 3, "input_tokens": 120000,', '  "output_tokens": 18000,',
             '  "cache_hit_ratio": 0.43,', '  "estimated_cost_usd": 1.52', '},',
             '"labels": {"cost": "estimated", "tokens": "derived"}']
    for i, line in enumerate(lines):
        out.append(text(50, 100 + 24 * i, line, "s ink"))
    out.append(text(50, 340, "Counts, ids and labels only. Synthetic data.", "s muted"))
    out.append('<rect class="amberbg rule" x="500" y="30" width="430" height="340" stroke-width="1"/>')
    out.append('<rect class="amber" x="500" y="30" width="5" height="340"/>')
    out.append(text(525, 64, "What it never does", "h2 amber"))
    never = ["stores prompts or answers", "stores file contents", "stores full paths or usernames",
             "makes a network request", "changes a Claude Code session", "runs in the background"]
    for i, line in enumerate(never):
        out.append('<path class="line" d="M525 %d l12 12 m0 -12 l-12 12" stroke-width="2"/>' % (92 + 36 * i))
        out.append(text(552, 104 + 36 * i, line, "p ink"))
    out.append("</svg>")
    return "".join(out)


def build_all():
    return {
        "banner.svg": banner(),
        "flow.svg": flow(),
        "privacy.svg": privacy(),
        "dashboard-current.svg": dashboard_picture("current", ex.example_snapshot("current")),
        "dashboard-project.svg": dashboard_picture("project", ex.example_snapshot("project")),
        "dashboard-all.svg": dashboard_picture("all", ex.example_snapshot("all")),
    }


def main():
    os.makedirs(ASSETS, exist_ok=True)
    for name, body in sorted(build_all().items()):
        body.encode("ascii")
        with open(os.path.join(ASSETS, name), "w", encoding="ascii", newline="\n") as fh:
            fh.write(body + "\n")
        print("wrote assets/" + name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
