"""Render the Code Session Analytics dashboard as one script-free, ASCII-only HTML page.

The page has no script element, no event attributes, no style attributes, no external
references and no form. Scope switching uses plain anchors and the :target selector.
A Content-Security-Policy meta tag allows only the single style block, by SHA-256 hash.
Every value that comes from a snapshot is escaped. Standard library only.
"""

import base64
import hashlib
import html
import unicodedata

SCOPES = ("current", "project", "all")
SCOPE_NAMES = {"current": "Current session", "project": "This project", "all": "All sessions"}
DAY_CAP = 30
MODEL_CAP = 8
TOOL_CAP = 10
LABEL_CAP = 48
NA = "n/a"

CSS = """
:root{--paper:#EDF0E8;--sheet:#F7F9F3;--ink:#1B2A41;--muted:#4F5D69;--rule:#B5C0AF;--grid:#DDE3D6;--blue:#2F5DA8;--pale:#A9BEDF;--amber:#8F5206;--amber-bg:#F6E7C9}
@media (prefers-color-scheme: dark){:root{--paper:#111A21;--sheet:#18232C;--ink:#E4EAF0;--muted:#A2AFBA;--rule:#34444F;--grid:#1D2A33;--blue:#86A9E6;--pale:#3A5679;--amber:#E6A650;--amber-bg:#3A2D14}}
*{box-sizing:border-box}
body{margin:0;padding:1.5rem 1.25rem 3rem;background-color:var(--paper);background-image:linear-gradient(var(--grid) 1px,transparent 1px),linear-gradient(90deg,var(--grid) 1px,transparent 1px);background-size:24px 24px;color:var(--ink);font-family:"Palatino Linotype",Palatino,"Book Antiqua","Iowan Old Style",Georgia,serif;font-size:1rem;line-height:1.55;font-variant-numeric:tabular-nums lining-nums}
.skip{position:absolute;left:-999px;top:0;background:var(--ink);color:var(--paper);padding:.5rem .9rem}
.skip:focus-visible{left:.5rem;top:.5rem;z-index:5}
.top,main,footer{max-width:62rem;margin:0 auto}
.top{padding-bottom:.5rem}
h1{font-size:2.1rem;line-height:1.15;margin:0 0 .25rem;font-weight:600;letter-spacing:-.01em}
h2{font-size:1.35rem;margin:1.5rem 0 .75rem;font-weight:600}
h3{font-size:1.05rem;margin:1.75rem 0 .5rem;font-weight:600}
.lede{margin:0;max-width:40rem;color:var(--muted)}
.stamp{margin:.35rem 0 1rem;color:var(--muted);font-size:.92rem}
nav{display:flex;flex-wrap:wrap;gap:.25rem 1.5rem;border-bottom:1px solid var(--rule)}
nav a{color:var(--ink);text-decoration:none;padding:.45rem 0;border-bottom:3px solid transparent;margin-bottom:-1px}
nav a:hover{border-bottom-color:var(--rule)}
nav a:focus-visible,.skip:focus-visible,a:focus-visible{outline:3px solid var(--blue);outline-offset:3px}
nav a[aria-current="page"]{border-bottom-color:var(--ink);font-weight:600}
body:has(.scope:target) nav a[aria-current="page"]{border-bottom-color:transparent;font-weight:400}
body:has(#scope-current:target) nav a[href="#scope-current"],body:has(#scope-project:target) nav a[href="#scope-project"],body:has(#scope-all:target) nav a[href="#scope-all"]{border-bottom-color:var(--ink);font-weight:600}
.scope{display:none}
.scope.is-default{display:block}
body:has(.scope:target) .scope.is-default{display:none}
.scope:target,body:has(.scope:target) .scope.is-default:target{display:block}
.readouts{display:grid;grid-template-columns:minmax(14rem,1.5fr) repeat(auto-fit,minmax(9rem,1fr));border:1px solid var(--rule);background:var(--sheet)}
.readout{padding:.9rem 1rem;border-left:1px solid var(--rule);border-top:1px solid var(--rule);margin:-1px 0 0 -1px}
.readout.is-lead{padding:1.1rem 1.25rem}
.r-label{margin:0;color:var(--muted);font-size:.92rem}
.r-value{margin:.1rem 0 0;font-size:1.7rem;line-height:1.2;font-weight:600}
.is-lead .r-value{font-size:3rem;line-height:1.05}
.r-note{margin:.1rem 0 0;color:var(--muted);font-size:.85rem}
.badge{display:inline-block;margin-left:.4rem;padding:0 .4rem;border:1px solid var(--muted);border-radius:2px;font-size:.78rem;line-height:1.4;color:var(--muted);vertical-align:.08em}
.badge.is-estimated{border-style:dashed}
.badge.is-reported{border-color:var(--blue);color:var(--blue)}
.panel{border:1px solid var(--rule);background:var(--sheet);padding:.75rem}
.panel svg{display:block;width:100%;height:auto}
.b-out{fill:var(--ink)}.b-in{fill:var(--blue)}.b-cr{fill:var(--pale)}
.gridline{stroke:var(--grid);stroke-width:1}.axis{stroke:var(--rule);stroke-width:1}
.tick{fill:var(--muted);font-size:11px;font-family:inherit}
.key{display:flex;flex-wrap:wrap;gap:.25rem 1.25rem;margin:.5rem 0 0;padding:0;list-style:none;color:var(--muted);font-size:.88rem}
.key svg{display:inline-block;width:.8rem;height:.8rem;margin-right:.35rem;vertical-align:-.1rem}
.notice,.callout{margin:1rem 0;padding:.6rem .9rem;border-left:5px solid var(--amber);background:var(--amber-bg)}
.notice{margin-top:.75rem}
.callout h3{margin:0 0 .25rem;font-size:1rem}
.callout ul{margin:0;padding-left:1.1rem}
.empty{margin:1.5rem 0;padding:1rem 1.25rem;border:1px dashed var(--rule);background:var(--sheet)}
.source{color:var(--muted);font-size:.9rem;margin:.75rem 0 0}
table{width:100%;border-collapse:collapse;background:var(--sheet);font-size:.95rem}
caption{text-align:left;color:var(--muted);padding:0 0 .35rem;font-size:.9rem}
th,td{text-align:right;padding:.35rem .6rem;border-bottom:1px solid var(--rule)}
th:first-child,td:first-child{text-align:left}
th{font-weight:600;border-bottom:2px solid var(--ink)}
.wide{overflow-x:auto}
.session{display:grid;grid-template-columns:max-content 1fr;gap:.15rem 1rem;margin:1rem 0 0;padding:.75rem 1rem;border:1px solid var(--rule);background:var(--sheet)}
.session dt{color:var(--muted)}.session dd{margin:0;overflow-wrap:anywhere}
.bar-out{fill:var(--blue)}
footer{margin-top:2.5rem;padding-top:1rem;border-top:1px solid var(--rule);color:var(--muted);font-size:.9rem}
footer p{margin:.35rem 0;max-width:46rem}
@media (prefers-reduced-motion: reduce){html{scroll-behavior:auto}}
@media (max-width:40rem){h1{font-size:1.7rem}.is-lead .r-value{font-size:2.4rem}.readouts{grid-template-columns:1fr 1fr}.readout.is-lead{grid-column:1 / -1}}
"""


def _clean(value):
    text = str(value)
    return "".join("?" if unicodedata.category(c).startswith("C") else c for c in text)


def esc(value):
    safe = html.escape(_clean(value), quote=True)
    return safe.encode("ascii", "xmlcharrefreplace").decode("ascii")


def short(value, cap=LABEL_CAP):
    text = _clean(value)
    return text if len(text) <= cap else text[: cap - 3] + "..."


def _num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def fmt_int(value):
    return "{:,}".format(int(value)) if _num(value) else NA


def fmt_usd(value):
    return "${:,.2f}".format(value) if _num(value) else NA


def fmt_ratio(value):
    return "{:.2f}".format(value) if _num(value) else NA


def fmt_pct(value):
    if not _num(value):
        return NA
    return "{:g}%".format(round(value, 1))


def compact(value):
    if not _num(value):
        return NA
    v = float(value)
    if abs(v) >= 1000000:
        return "{:.1f}M".format(v / 1000000)
    if abs(v) >= 1000:
        return "{:.1f}k".format(v / 1000)
    return "{:g}".format(v)


def _get(snap, *path):
    cur = snap
    for key in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def is_empty(snap):
    return not isinstance(snap, dict) or not (_get(snap, "totals", "sessions") or 0)


def daily_rows(series):
    """Group series rows by date; dated rows ascending, then the undated row last."""
    acc = {}
    for row in series or []:
        if not isinstance(row, dict):
            continue
        key = row.get("date")
        cur = acc.setdefault(key, {"date": key, "input": 0, "output": 0, "cache_read": 0,
                                   "cache_creation": 0, "cost": 0.0, "has_cost": False})
        cur["input"] += int(row.get("input_tokens") or 0)
        cur["output"] += int(row.get("output_tokens") or 0)
        cur["cache_read"] += int(row.get("cache_read_tokens") or 0)
        cur["cache_creation"] += int(row.get("cache_creation_tokens") or 0)
        if _num(row.get("estimated_cost_usd")):
            cur["cost"] += row["estimated_cost_usd"]
            cur["has_cost"] = True
    dated = sorted((v for k, v in acc.items() if k is not None), key=lambda r: str(r["date"]))
    undated = [v for k, v in acc.items() if k is None]
    return dated + undated


def kpis(snap):
    totals = snap.get("totals") or {}
    items = [
        {"label": "Estimated cost", "value": fmt_usd(totals.get("estimated_cost_usd")),
         "note": "list price, not billed", "badge": "estimated", "lead": True},
        {"label": "Sessions", "value": fmt_int(totals.get("sessions")),
         "note": "with token use", "badge": "derived", "lead": False},
        {"label": "Input tokens", "value": fmt_int(totals.get("input_tokens")),
         "note": "not served from cache", "badge": "derived", "lead": False},
        {"label": "Output tokens", "value": fmt_int(totals.get("output_tokens")),
         "note": "written by the model", "badge": "derived", "lead": False},
        {"label": "Cache hit ratio", "value": fmt_ratio(totals.get("cache_hit_ratio")),
         "note": "cache reads / (cache reads + input)", "badge": "derived", "lead": False},
        {"label": "Tool calls", "value": fmt_int(totals.get("tool_calls")),
         "note": "errors: " + fmt_int(totals.get("errors")), "badge": "derived", "lead": False},
    ]
    cur = snap.get("current_session")
    if isinstance(cur, dict) and _num(cur.get("context_used_pct")):
        size = cur.get("context_window_size")
        items.append({"label": "Context used", "value": fmt_pct(cur.get("context_used_pct")),
                      "note": "of " + fmt_int(size) + " tokens", "badge": "reported",
                      "lead": False})
    return items


def bars_svg(rows, title, uid):
    """Stacked daily bars on recorder paper. Returns an inline SVG string, or "" for no rows."""
    rows = rows[-DAY_CAP:] if rows else rows
    if not rows:
        return ""
    width, height, left, right, top, bottom = 640, 230, 52, 10, 12, 28
    plot_w, plot_h = width - left - right, height - top - bottom
    totals = [r["output"] + r["input"] + r["cache_read"] for r in rows]
    peak = max(totals) or 1
    step = plot_w / len(rows)
    bar_w = max(2.0, min(34.0, step * 0.68))
    parts = []
    tid = "t-" + esc(uid)
    parts.append('<svg viewBox="0 0 %d %d" role="img" aria-labelledby="%s">' % (width, height, tid))
    parts.append('<title id="%s">%s</title>' % (tid, esc(title)))
    for i in range(5):
        y = top + plot_h * i / 4.0
        label = compact(peak * (4 - i) / 4.0)
        parts.append('<line class="gridline" x1="%d" y1="%.1f" x2="%d" y2="%.1f"/>'
                     % (left, y, width - right, y))
        parts.append('<text class="tick" x="%d" y="%.1f" text-anchor="end">%s</text>'
                     % (left - 6, y + 4, esc(label)))
    parts.append('<line class="axis" x1="%d" y1="%d" x2="%d" y2="%d"/>'
                 % (left, top + plot_h, width - right, top + plot_h))
    for i, r in enumerate(rows):
        x = left + step * i + (step - bar_w) / 2.0
        base = top + plot_h
        for cls, key in (("b-out", "output"), ("b-in", "input"), ("b-cr", "cache_read")):
            h = plot_h * r[key] / peak
            if h <= 0:
                continue
            base -= h
            parts.append('<rect class="%s" x="%.1f" y="%.1f" width="%.1f" height="%.1f"/>'
                         % (cls, x, base, bar_w, h))
    marks = sorted({0, len(rows) // 2, len(rows) - 1})
    for i in marks:
        d = rows[i]["date"]
        text = str(d)[5:] if d else "no date"
        x = left + step * i + step / 2.0
        parts.append('<text class="tick" x="%.1f" y="%d" text-anchor="middle">%s</text>'
                     % (x, height - 8, esc(text)))
    parts.append("</svg>")
    return "".join(parts)


def _key_svg(cls):
    return '<svg viewBox="0 0 10 10" aria-hidden="true"><rect class="%s" width="10" height="10"/></svg>' % cls


def _badge(name):
    return '<span class="badge is-%s">%s</span>' % (esc(name), esc(name))


def _kpi_html(item):
    cls = "readout is-lead" if item.get("lead") else "readout"
    return ('<div class="%s"><p class="r-label">%s%s</p><p class="r-value">%s</p>'
            '<p class="r-note">%s</p></div>'
            % (cls, esc(item["label"]), _badge(item["badge"]), esc(item["value"]),
               esc(item["note"])))


def _anomaly_text(a):
    kind = a.get("kind")
    sid = short(a.get("session_id", ""), 14)
    value, threshold = a.get("value"), a.get("threshold")
    if kind == "cost":
        return "High cost: %s in session %s (threshold %s)" % (fmt_usd(value), sid, fmt_usd(threshold))
    if kind == "cache":
        return "Low cache use: ratio %s in session %s (below %s)" % (fmt_ratio(value), sid, fmt_ratio(threshold))
    if kind == "tool_errors":
        return "Many tool errors: %s of calls failed in session %s (threshold %s)" % (
            fmt_ratio(value), sid, fmt_ratio(threshold))
    return "Unusual session %s (%s)" % (sid, short(kind or "unknown", 20))


def _table(caption, headers, rows):
    head = "".join('<th scope="col">%s</th>' % esc(h) for h in headers)
    body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % c for c in r) for r in rows)
    return ('<div class="wide"><table><caption>%s</caption><thead><tr>%s</tr></thead>'
            "<tbody>%s</tbody></table></div>" % (esc(caption), head, body))


def _daily_table(rows):
    shown = list(reversed(rows[-DAY_CAP:]))
    cells = [[esc(r["date"] or "no date"), esc(fmt_int(r["input"])), esc(fmt_int(r["output"])),
              esc(fmt_int(r["cache_read"])), esc(fmt_usd(r["cost"]) if r["has_cost"] else NA)]
             for r in shown]
    return _table("Daily tokens and estimated cost", ["Date", "Input", "Output", "Cache read",
                                                      "Est. cost"], cells)


def _model_table(model_totals):
    items = sorted((model_totals or {}).items(),
                   key=lambda kv: -(kv[1].get("estimated_cost_usd") or 0)
                   if isinstance(kv[1], dict) else 0)[:MODEL_CAP]
    cells = [[esc(short(name)), esc(fmt_int(v.get("input"))),
              esc(fmt_int(v.get("output"))), esc(fmt_int(v.get("cache_read"))),
              esc(fmt_usd(v.get("estimated_cost_usd")))] for name, v in items if isinstance(v, dict)]
    return _table("Models", ["Model", "Input", "Output", "Cache read", "Est. cost"], cells)


def _tool_table(tool_counts):
    items = sorted((tool_counts or {}).items(), key=lambda kv: (-(kv[1] or 0), str(kv[0])))[:TOOL_CAP]
    peak = max([v for _, v in items if _num(v)] or [1]) or 1
    cells = []
    for name, count in items:
        w = 120.0 * (count / peak if _num(count) else 0)
        bar = ('<svg viewBox="0 0 120 10" role="img" aria-label="%s calls" width="120" height="10">'
               '<rect class="bar-out" x="0" y="1" width="%.1f" height="8"/></svg>'
               % (esc(fmt_int(count)), w))
        cells.append([esc(short(name)), esc(fmt_int(count)), bar])
    return _table("Tool calls by name", ["Tool", "Calls", "Share"], cells)


def _session_block(cur):
    if not isinstance(cur, dict):
        return ""
    def text(key):
        value = cur.get(key)
        return NA if value in (None, "") else short(value)

    rows = [("Project", text("project_label")), ("Branch", text("branch")),
            ("Model", text("model")), ("Started", text("started_at")),
            ("Last activity", text("last_at")),
            ("Estimated cost", fmt_usd(cur.get("estimated_cost_usd")))]
    inner = "".join("<dt>%s</dt><dd>%s</dd>" % (esc(k), esc(v)) for k, v in rows)
    return '<dl class="session">%s</dl>' % inner


def _heading(scope, snap):
    name = SCOPE_NAMES[scope]
    label = _get(snap, "filters", "project", "label") if isinstance(snap, dict) else None
    if scope == "project" and label:
        return "%s: %s" % (name, short(label))
    return name


def _scope_html(scope, snap, is_default):
    cls = "scope is-default" if is_default else "scope"
    head = '<section class="%s" id="scope-%s" aria-labelledby="h-%s">' % (cls, scope, scope)
    title = '<h2 id="h-%s">%s</h2>' % (scope, esc(_heading(scope, snap)))
    if is_empty(snap):
        return (head + title + '<p class="empty">No Claude Code usage found for this scope yet. '
                "Run a Claude Code session, then run the indexer again.</p></section>")
    out = [head, title]
    prov = snap.get("source_provenance") or {}
    if prov.get("completeness") != "complete":
        notes = " ".join(esc(short(n, 160)) for n in (snap.get("notes") or []))
        out.append('<p class="notice" role="note">Some figures are partial. %s</p>' % notes)
    anomalies = [a for a in (snap.get("anomalies") or []) if isinstance(a, dict)]
    if anomalies:
        lis = "".join("<li>%s</li>" % esc(_anomaly_text(a)) for a in anomalies)
        out.append('<aside class="callout" aria-label="Unusual sessions"><h3>Worth a look</h3>'
                   "<ul>%s</ul></aside>" % lis)
    out.append('<div class="readouts">%s</div>' % "".join(_kpi_html(k) for k in kpis(snap)))
    out.append(_session_block(snap.get("current_session")))
    rows = daily_rows(snap.get("series"))
    chart = bars_svg(rows, "Daily token use, %s" % SCOPE_NAMES[scope], scope)
    if chart:
        out.append("<h3>Daily tokens</h3>")
        out.append('<div class="panel">%s<ul class="key"><li>%s Output</li><li>%s Input</li>'
                   "<li>%s Cache read</li></ul></div>"
                   % (chart, _key_svg("b-out"), _key_svg("b-in"), _key_svg("b-cr")))
        out.append(_daily_table(rows))
    if snap.get("model_totals"):
        out.append("<h3>Models</h3>")
        out.append(_model_table(snap.get("model_totals")))
    if snap.get("tool_counts"):
        out.append("<h3>Tools</h3>")
        out.append(_tool_table(snap.get("tool_counts")))
    adapter = prov.get("transcript_adapter") or "unknown"
    out.append('<p class="source">Counted from local transcripts (reader %s). Completeness: %s.</p>'
               % (esc(adapter), esc(prov.get("completeness") or "unknown")))
    out.append("</section>")
    return "".join(out)


def render_dashboard(snapshots, default_scope, now):
    """snapshots maps current, project and all to snapshot dicts (or None)."""
    default = default_scope if default_scope in SCOPES else "project"
    digest = base64.b64encode(hashlib.sha256(CSS.encode("utf-8")).digest()).decode("ascii")
    csp = ("default-src 'none'; style-src 'sha256-%s'; base-uri 'none'; form-action 'none'" % digest)
    nav = "".join('<a href="#scope-%s"%s>%s</a>' % (
        s, ' aria-current="page"' if s == default else "", esc(SCOPE_NAMES[s])) for s in SCOPES)
    sections = "".join(_scope_html(s, (snapshots or {}).get(s), s == default) for s in SCOPES)
    base_notes = ""
    for s in (default,) + SCOPES:
        snap = (snapshots or {}).get(s)
        if isinstance(snap, dict) and snap.get("notes"):
            base_notes = " ".join(esc(short(n, 160)) for n in snap["notes"][:2])
            break
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="%s">'
        "<title>Claude Code usage</title><style>%s</style></head>\n"
        '<body><a class="skip" href="#readouts">Skip to the numbers</a>'
        '<header class="top"><h1>Claude Code usage</h1>'
        '<p class="lede">Counted from files on this computer. Nothing is sent anywhere, '
        "and no prompt, answer or file content is kept.</p>"
        '<p class="stamp">Last refreshed <time>%s</time>. Run the indexer again to refresh.</p>'
        '<nav aria-label="Scope">%s</nav></header>\n'
        '<main id="readouts">%s</main>\n'
        "<footer><p>%s</p>"
        "<p>estimated: a list-price estimate, not a bill. derived: counted from local transcripts, "
        "best effort, because that file format is not documented. reported: a value Claude Code "
        "itself reported.</p></footer></body></html>\n"
    ) % (csp, CSS, esc(now), nav, sections, base_notes)
