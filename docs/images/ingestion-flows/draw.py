"""Draws the images of docs/ingestion-flows-design.md. Run: python3 docs/images/ingestion-flows/draw.py docs/images/ingestion-flows"""

import sys
from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)

INK, MUTED, LINE, CARD = "#0F172A", "#64748B", "#E2E8F0", "#FFFFFF"
BLUE, BLUE_D, BLUE_L, SKY = "#378ADD", "#1D4ED8", "#EAF3FC", "#0EA5E9"
OK, WARN, BAD = "#16A34A", "#D97706", "#DC2626"
# one colour per step kind: (edge, fill, ink)
KIND = {
    "ingest": ("#378ADD", "#EAF3FC", "#1E4F86"),
    "code": ("#7C3AED", "#F3EEFE", "#5B21B6"),
    "pipeline": ("#0D9488", "#E6F6F4", "#115E59"),
}
LAYER = {"bronze": ("#C98A5A", "#FBF1E9", "#8A5530"), "silver": ("#94A3B8", "#F1F5F9", "#475569")}
MONO = "'JetBrains Mono',Menlo,Consolas,monospace"


def t(x, y, s, size=13, fill=INK, weight=400, anchor="start", family=None, extra=""):
    fam = f' style="font-family:{family}"' if family else ""  # style beats the sheet's font-family
    return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" font-weight="{weight}" '
            f'text-anchor="{anchor}" xml:space="preserve"{fam} {extra}>{escape(str(s))}</text>')


def mono(x, y, s, size=12, fill=INK, weight=400, anchor="start"):
    return t(x, y, s, size, fill, weight, anchor, family=MONO)


def rect(x, y, w, h, fill=CARD, stroke=LINE, rx=10, sw=1, extra=""):
    return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="{stroke}" '
            f'stroke-width="{sw}" {extra}/>')


def arrow(x1, y1, x2, y2, color="#64748B", marker="ar", dash=False, sw=2):
    d = ' stroke-dasharray="5 5"' if dash else ""
    return (f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="{sw}"{d} '
            f'marker-end="url(#{marker})"/>')


def path(d, color="#64748B", marker="ar", dash=False, sw=2):
    da = ' stroke-dasharray="5 5"' if dash else ""
    return f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{sw}"{da} marker-end="url(#{marker})"/>'


def pill(x, y, label, fill, ink, stroke=None, size=11):
    w = 16 + len(label) * size * 0.58
    return (rect(x, y, round(w), 20, fill, stroke or fill, 10)
            + t(x + w / 2, y + 14, label, size, ink, 600, "middle")), w


def chip(x, y, label):
    """A reference chip, as fields show ${...} values."""
    w = 14 + len(label) * 7.2
    return (rect(x, y, round(w), 22, "#EEF2FF", "#C7D2FE", 6)
            + mono(x + 7, y + 15, label, 11.5, "#4338CA", 600)), w


def icon(kind, x, y, size=36):
    """The step kind's icon tile: a database, code brackets or a nested graph."""
    edge, fill, ink = KIND[kind]
    k = size / 36
    g = [f'<g transform="translate({x},{y}) scale({k})">', f'<rect width="36" height="36" rx="9" fill="{edge}"/>']
    if kind == "ingest":
        g.append('<ellipse cx="18" cy="11" rx="9" ry="3.5" fill="none" stroke="#fff" stroke-width="2"/>'
                 '<path d="M9 11v13c0 2 4 3.5 9 3.5s9-1.5 9-3.5V11M9 17.5c0 2 4 3.5 9 3.5s9-1.5 9-3.5" '
                 'fill="none" stroke="#fff" stroke-width="2"/>')
    elif kind == "code":
        g.append('<path d="M14 11l-6 7 6 7M22 11l6 7-6 7" fill="none" stroke="#fff" stroke-width="2.4" '
                 'stroke-linecap="round" stroke-linejoin="round"/>')
    else:
        g.append('<rect x="7" y="8" width="9" height="7" rx="2" fill="#fff"/><rect x="20" y="21" width="9" height="7" '
                 'rx="2" fill="#fff"/><path d="M11.5 15v5a2 2 0 0 0 2 2H20" fill="none" stroke="#fff" stroke-width="2"/>')
    g.append("</g>")
    return "".join(g)


def ingest_icon(x, y, size=28):
    k = size / 48
    return (f'<g transform="translate({x},{y}) scale({k})"><rect width="48" height="48" rx="12" fill="url(#iq)"/>'
            '<path d="M14 16h20M14 24h14M14 32h8" stroke="#fff" stroke-width="3" stroke-linecap="round"/>'
            '<path d="M30 28l6 6-6 6" stroke="#fff" stroke-width="3" fill="none" stroke-linecap="round" '
            'stroke-linejoin="round"/></g>')


DEFS = f"""
<defs>
  <linearGradient id="iq" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{SKY}"/><stop offset="1" stop-color="{BLUE_D}"/></linearGradient>
  <linearGradient id="iqh" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="{BLUE}"/><stop offset="1" stop-color="{BLUE_D}"/></linearGradient>
  <linearGradient id="sky" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#F0F7FF"/><stop offset="1" stop-color="#F8FAFC"/></linearGradient>
  <linearGradient id="lake" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#0EA5E9"/><stop offset="1" stop-color="#1E3A8A"/></linearGradient>
  <linearGradient id="slate" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#475569"/><stop offset="1" stop-color="#0F172A"/></linearGradient>
  <filter id="sh" x="-10%" y="-10%" width="120%" height="130%"><feDropShadow dx="0" dy="3" stdDeviation="5" flood-color="#0F172A" flood-opacity="0.10"/></filter>
  <filter id="sh2" x="-10%" y="-10%" width="120%" height="130%"><feDropShadow dx="0" dy="10" stdDeviation="14" flood-color="#1E3A8A" flood-opacity="0.16"/></filter>
  <marker id="ar" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="#64748B"/></marker>
  <marker id="arb" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="{BLUE}"/></marker>
  <marker id="ari" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="#6366F1"/></marker>
</defs>
<style>text{{font-family:Inter,'Segoe UI',system-ui,-apple-system,Helvetica,Arial,sans-serif}}</style>
"""


def svg(name, w, h, body, bg="url(#sky)"):
    s = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">' + DEFS
         + f'<rect width="{w}" height="{h}" fill="{bg}"/>' + body + "</svg>\n")
    (OUT / name).write_text(s)


def heading(title, sub, y=46):
    return t(40, y, title, 22, INK, 700) + t(40, y + 24, sub, 13.5, MUTED)


def frame(w, h, url, title=None, active="Ingestion"):
    """A browser window with IngestIQ's top bar; returns the body and the content top."""
    out = [f'<g filter="url(#sh2)">{rect(24, 20, w - 48, h - 40, CARD, LINE, 14)}</g>']
    out.append(f'<path d="M24 34a14 14 0 0 1 14-14h{w - 76}a14 14 0 0 1 14 14v14H24z" fill="#F1F5F9"/>')
    for i, c in enumerate(["#F87171", "#FBBF24", "#34D399"]):
        out.append(f'<circle cx="{46 + i * 18}" cy="34" r="5.5" fill="{c}"/>')
    out.append(rect(w / 2 - 190, 25, 380, 18, CARD, LINE, 9))
    out.append(t(w / 2, 38, url, 11, MUTED, 500, "middle"))
    y = 48
    out.append(f'<line x1="24" y1="{y + 52}" x2="{w - 24}" y2="{y + 52}" stroke="{LINE}"/>')
    out.append(ingest_icon(44, y + 12, 28))
    out.append(t(82, y + 31, "IngestIQ", 15, INK, 700))
    x = 180
    for tab in ("Ingestion", "Pipelines", "Runs", "Catalog", "SQL Editor"):
        tw = len(tab) * 7.6 + 22
        if tab == active:
            out.append(rect(x - 4, y + 13, tw, 28, BLUE_L, BLUE_L, 8))
            out.append(t(x + tw / 2 - 4, y + 31, tab, 13, BLUE_D, 600, "middle"))
        else:
            out.append(t(x + tw / 2 - 4, y + 31, tab, 13, "#334155", 500, "middle"))
        x += tw + 6
    out.append(rect(w - 330, y + 13, 210, 28, CARD, LINE, 8))
    out.append(t(w - 314, y + 31, "Search or run a command", 12, MUTED))
    out.append(t(w - 140, y + 31, "⌘K", 11, MUTED, 600, "end"))
    out.append(f'<circle cx="{w - 70}" cy="{y + 27}" r="14" fill="{BLUE_L}"/>'
               + t(w - 70, y + 32, "DA", 11, BLUE_D, 700, "middle"))
    top = y + 52
    if title:
        out.append(t(48, top + 34, title, 18, INK, 700))
        top += 46
    return "".join(out), top


def button(x, y, label, primary=False, w=None):
    w = w or len(label) * 7.6 + 30
    if primary:
        return rect(x, y, w, 32, "url(#iqh)", "none", 8, 0) + t(x + w / 2, y + 21, label, 13, "#fff", 700, "middle"), w
    return rect(x, y, w, 32, CARD, "#CBD5E1", 8) + t(x + w / 2, y + 21, label, 13, INK, 600, "middle"), w


# ================================================================ 1. overview
def overview():
    W, H = 1240, 620
    b = [heading("Ingestion flows, end to end",
                 "Built in the Ingestion tab → saved as a generated pipeline → run by the existing engine, step by step")]

    # 1. the editor
    b.append(f'<g filter="url(#sh)">{rect(40, 110, 250, 230, CARD, LINE, 14)}</g>')
    b.append(ingest_icon(58, 128, 30) + t(98, 149, "Ingestion tab", 15, INK, 700))
    b.append(t(58, 178, "Flow editor", 12, MUTED, 600))
    for i, (kind, label) in enumerate((("ingest", "Ingest tables"), ("code", "Run workspace code"),
                                       ("pipeline", "Run pipeline"))):
        y = 192 + i * 44
        edge, fill, ink = KIND[kind]
        b.append(rect(58, y, 214, 36, fill, edge, 8))
        b.append(icon(kind, 66, y + 6, 24) + t(100, y + 23, f"{i + 1}  {label}", 12.5, ink, 600))

    # 2. the generated YAML
    b.append(arrow(296, 225, 352, 225, BLUE, "arb"))
    b.append(t(324, 214, "Save", 11, BLUE_D, 600, "middle"))
    b.append(f'<g filter="url(#sh)">{rect(358, 110, 300, 230, "url(#slate)", "none", 14, 0)}</g>')
    b.append(mono(376, 138, "pipelines/daily_bank_flow.yaml", 11.5, "#E2E8F0", 600))
    b.append(mono(376, 160, "# Managed by the Ingestion tab", 11, "#94A3B8"))
    lines = [("tasks:", "#E2E8F0"), ("  - key: ingest_core", "#93C5FD"), ("    type: python", "#CBD5E1"),
             ("  - key: enrich", "#C4B5FD"), ("    entrypoint: bank.enrich:accounts", "#CBD5E1"),
             ("  - key: build_silver", "#5EEAD4"), ("    type: pipeline", "#CBD5E1"),
             ("    pipeline: silver_accounts", "#CBD5E1")]
    for i, (s, c) in enumerate(lines):
        b.append(mono(376, 184 + i * 18, s, 11, c))

    # 3. the engine
    b.append(arrow(664, 225, 720, 225, BLUE, "arb"))
    b.append(f'<g filter="url(#sh)">{rect(726, 110, 220, 230, CARD, LINE, 14)}</g>')
    b.append(t(744, 140, "Pipeline engine", 15, INK, 700))
    (p, _) = pill(744, 152, "unchanged", "#DCFCE7", "#166534")
    b.append(p)
    for i, s in enumerate(("Scheduler (cron)", "DAG + depends_on", "Retries, timeouts, Stop", "${...} references",
                           "Child runs, run log")):
        y = 200 + i * 26
        b.append(f'<circle cx="{752}" cy="{y - 4}" r="3.5" fill="{BLUE}"/>' + t(764, y, s, 12.5, "#334155"))

    # 4. what each step runs
    b.append(arrow(952, 225, 1000, 225, BLUE, "arb"))
    runs = [("ingest", "Platform task", "jdbc_ingest · Spark"), ("code", "Workspace code", "src/bank/enrich.py"),
            ("pipeline", "Child run", "silver_accounts")]
    for i, (kind, title, sub) in enumerate(runs):
        y = 110 + i * 80
        edge, fill, ink = KIND[kind]
        b.append(f'<g filter="url(#sh)">{rect(1006, y, 194, 68, CARD, edge, 12, 1.5)}</g>')
        b.append(icon(kind, 1018, y + 16, 36))
        b.append(t(1064, y + 30, title, 13.5, INK, 700) + mono(1064, y + 50, sub, 11, ink))
        if i < 2:
            b.append(arrow(1103, y + 70, 1103, y + 78, "#94A3B8"))

    # the lake
    b.append(f'<g filter="url(#sh)">{rect(726, 400, 474, 100, "url(#lake)", "none", 14, 0)}</g>')
    b.append(t(746, 430, "Delta lake in Unity Catalog", 15, "#fff", 700))
    b.append(t(746, 452, "written by Spark only (principles 1 and 3)", 12, "#BAE6FD"))
    for i, (layer, word, tbl) in enumerate((("bronze", "raw", "bronze.accounts"),
                                            ("silver", "cleaned", "silver.accounts"))):
        edge, fill, ink = LAYER[layer]
        x = 746 + i * 218
        b.append(rect(x, 464, 200, 26, fill, edge, 13))
        b.append(f'<circle cx="{x + 14}" cy="477" r="4" fill="{edge}"/>' + mono(x + 26, 481, tbl, 11.5, ink, 600))
    b.append(path("M1103 336 V 394", BLUE, "arb"))
    b.append(t(1110, 372, "writes", 11, BLUE_D, 600))

    # the step catalog loop
    b.append(f'<g filter="url(#sh)">{rect(40, 400, 618, 100, CARD, LINE, 14)}</g>')
    b.append(t(60, 430, "Step catalog", 15, INK, 700))
    b.append(mono(170, 430, "GET /api/ingestion/step-catalog", 11.5, BLUE_D, 600))
    b.append(t(60, 455, "Functions in each project's src/: read with ast, never imported (principle 14)", 12.5, "#334155"))
    b.append(t(60, 478, "Pipelines with their declared parameters · output keys from the last successful run", 12.5,
               "#334155"))
    b.append(path("M165 396 V 346", "#6366F1", "ari", dash=True))
    b.append(t(174, 378, "fills the pickers", 11, "#4338CA", 600))

    b.append(t(40, 560, "Only the Ingestion tab, the generator and the catalog are new. Runs, schedules, alerts and the Runs "
                        "screens are the ones every pipeline uses.", 13, MUTED))
    svg("overview.svg", W, H, "".join(b))


# ================================================================ 2. step types
def step_types():
    W, H = 1240, 470
    b = [heading("Three step types, three existing task types", "Every step becomes a task the engine already runs")]
    cards = [
        ("ingest", "Ingest tables", "Database, CDC, Kafka, folder or cloud: the existing method forms.",
         ["- key: ingest_core", "  type: python", "  entrypoint:", "    prooflix.tasks.jdbc_ingest:run",
          "  parameters:", "    connection: bankdb"], "Writes bronze through Spark"),
        ("code", "Run workspace code", "A Python function from a project's src/, with its arguments.",
         ["- key: enrich", "  type: python", "  entrypoint:", "    bank.enrich:accounts", "  parameters:",
          "    run_date: ${params.run_date}"], "Returns a dict: the step's output"),
        ("pipeline", "Run pipeline", "Another pipeline as a child run, with parameters.",
         ["- key: build_silver", "  type: pipeline", "  pipeline: silver_accounts", "  parameters:",
          "    rows: ${tasks.enrich", "      .output.rows}"], "Output: the child's outputs"),
    ]
    for i, (kind, title, desc, code, foot) in enumerate(cards):
        x = 40 + i * 394
        edge, fill, ink = KIND[kind]
        b.append(f'<g filter="url(#sh)">{rect(x, 110, 374, 320, CARD, LINE, 14)}</g>')
        b.append(f'<path d="M{x} 124a14 14 0 0 1 14-14h346a14 14 0 0 1 14 14v6H{x}z" fill="{edge}"/>')
        b.append(icon(kind, x + 20, 146, 44))
        b.append(t(x + 76, 166, title, 17, INK, 700))
        b.append(t(x + 76, 186, desc if len(desc) < 44 else desc[:desc.rfind(" ", 0, 44)], 12, MUTED))
        if len(desc) >= 44:
            b.append(t(x + 76, 202, desc[desc.rfind(" ", 0, 44) + 1:], 12, MUTED))
        b.append(rect(x + 20, 222, 334, 148, "#0F172A", "none", 10, 0))
        for j, s in enumerate(code):
            col = "#93C5FD" if j == 0 else ("#FDE68A" if "${" in s or s.strip().startswith(".output") else "#CBD5E1")
            b.append(mono(x + 36, 248 + j * 20, s, 12, col))
        b.append(rect(x + 20, 384, 334, 30, fill, fill, 8))
        b.append(t(x + 36, 404, foot, 12.5, ink, 600))
    svg("step-types.svg", W, H, "".join(b))


# ================================================================ 3. the flow editor
def step_card(x, y, w, n, kind, title, detail, rows, selected=False):
    edge, fill, ink = KIND[kind]
    h = 58 + len(rows) * 28
    if selected:
        b = [rect(x - 3, y - 3, w + 6, h + 6, "none", BLUE, 13, 2, 'stroke-opacity="0.35"')]
    else:
        b = []
    b.append(rect(x, y, w, h, CARD, edge if selected else LINE, 10, 1.5 if selected else 1))
    b.append(f'<rect x="{x}" y="{y}" width="5" height="{h}" rx="2.5" fill="{edge}"/>')
    b.append(t(x + 20, y + 26, "⠿", 14, "#CBD5E1"))
    b.append(f'<circle cx="{x + 48}" cy="{y + 21}" r="11" fill="{fill}" stroke="{edge}"/>'
             + t(x + 48, y + 25.5, n, 11.5, ink, 700, "middle"))
    b.append(icon(kind, x + 66, y + 9, 24) + t(x + 98, y + 26, title, 13.5, INK, 700))
    b.append(mono(x + 98, y + 45, detail, 11.5, ink))
    for i, (k, v) in enumerate(rows):
        ry = y + 58 + i * 28
        b.append(t(x + 98, ry + 15, k, 12, MUTED))
        if v.startswith("{"):
            c, _ = chip(x + 210, ry, v)
            b.append(c)
        else:
            b.append(mono(x + 210, ry + 15, v, 12, INK))
    meta = "2 retries · 30 min" if kind == "code" else "after previous step"
    b.append(t(x + w - 16, y + 26, meta, 11.5, MUTED, 500, "end"))
    return "".join(b), h


def graph_node(x, y, kind, key, status=None):
    edge, fill, ink = KIND[kind]
    b = [rect(x, y, 150, 50, CARD, edge, 10, 1.5), icon(kind, x + 10, y + 13, 24),
         mono(x + 42, y + 22, key, 12, INK, 600)]
    label = {"ingest": "ingest", "code": "workspace code", "pipeline": "pipeline"}[kind]
    b.append(t(x + 42, y + 39, label, 11, MUTED))
    if status:
        col = {"ok": OK, "run": BLUE, "wait": "#94A3B8"}[status]
        b.append(f'<circle cx="{x + 138}" cy="{y + 12}" r="5" fill="{col}"/>')
    return "".join(b)


def flow_editor():
    W, H = 1240, 880
    body, top = frame(W, H, "prooflix.local/ingestiq/ingestion/flow/daily_bank_flow")
    b = [body]
    b.append(t(48, top + 34, "← Flows", 12.5, BLUE_D, 600))
    b.append(t(48, top + 64, "Daily bank flow", 20, INK, 700))
    (p, _) = pill(220, top + 49, "Flow · 3 steps", BLUE_L, BLUE_D)
    b.append(p)
    x = W - 48
    for label, primary in (("Run ▸", True), ("Save", False), ("Validate", False)):
        btn, bw = button(x - (len(label) * 7.6 + 30), top + 44, label, primary)
        b.append(btn)
        x -= bw + 10

    # parameters and schedule
    y = top + 86
    b.append(rect(48, y, W - 96, 56, "#F8FAFC", LINE, 10))
    b.append(t(66, y + 33, "Parameters", 12.5, "#334155", 700))
    c, cw = chip(152, y + 17, "run_date")
    b.append(c + t(152 + cw + 8, y + 33, "date · required", 12, MUTED))
    b.append(rect(390, y + 16, 26, 24, CARD, "#CBD5E1", 6) + t(403, y + 33, "+", 14, MUTED, 600, "middle"))
    b.append(t(560, y + 33, "Schedule", 12.5, "#334155", 700))
    b.append(rect(630, y + 14, 230, 28, CARD, "#CBD5E1", 7) + mono(642, y + 33, "0 2 * * *", 12.5)
             + t(848, y + 33, "UTC · daily 02:00", 11.5, MUTED, 400, "end"))
    b.append(t(900, y + 33, "Next run", 12.5, "#334155", 700) + t(964, y + 33, "Tomorrow 02:00 · in 7 h 52 min",
                                                                     12, MUTED))

    # steps
    y += 76
    b.append(t(48, y + 14, "STEPS", 11, MUTED, 700, extra='letter-spacing="1"'))
    sy = y + 28
    steps = [
        ("ingest", "Ingest tables", "bankdb · query · 4 tables", [("tables", "accounts, customers, +2")], False),
        ("code", "Run workspace code", "bank.enrich:accounts",
         [("run_date", "{params.run_date}"), ("min_balance", "1000")], True),
        ("pipeline", "Run pipeline", "silver_accounts",
         [("run_date", "{params.run_date}"), ("rows", "{enrich.rows}")], False),
    ]
    for i, (kind, title, detail, rows, sel) in enumerate(steps):
        card, h = step_card(48, sy, 600, i + 1, kind, title, detail, rows, sel)
        b.append(card)
        sy += h
        if i < len(steps) - 1:
            b.append(arrow(348, sy + 2, 348, sy + 16, "#CBD5E1"))
            sy += 20
    b.append(rect(48, sy + 16, 600, 40, CARD, "#93C5FD", 10, 1.5, 'stroke-dasharray="6 5"'))
    b.append(t(348, sy + 41, "+  Add step ▾", 13, BLUE_D, 700, "middle"))

    # add-step menu
    my = sy + 62
    b.append(f'<g filter="url(#sh)">{rect(250, my, 250, 128, CARD, LINE, 10)}</g>')
    for i, (kind, label, note) in enumerate((("ingest", "Ingest tables", "a method's form"),
                                             ("code", "Run workspace code", "a function in src/"),
                                             ("pipeline", "Run pipeline", "with parameters"))):
        iy = my + 10 + i * 38
        if i == 1:
            b.append(rect(256, iy - 2, 238, 36, "#F8FAFC", "#F8FAFC", 7))
        b.append(icon(kind, 266, iy + 4, 24) + t(300, iy + 15, label, 12.5, INK, 600) + t(300, iy + 29, note, 11, MUTED))

    # graph preview
    gx = 676
    b.append(rect(gx, y, W - 48 - gx, 330, "#F8FAFC", LINE, 12))
    b.append(t(gx + 18, y + 26, "Graph", 13, INK, 700) + t(gx + 66, y + 26, "updates as you edit", 11.5, MUTED))
    b.append(graph_node(gx + 24, y + 70, "ingest", "ingest_core"))
    b.append(graph_node(gx + 182, y + 150, "code", "enrich"))
    b.append(graph_node(gx + 340, y + 230, "pipeline", "build_silver"))
    b.append(path(f"M{gx + 174} {y + 95} C {gx + 186} {y + 95}, {gx + 168} {y + 175}, {gx + 180} {y + 175}"))
    b.append(path(f"M{gx + 332} {y + 175} C {gx + 344} {y + 175}, {gx + 326} {y + 255}, {gx + 338} {y + 255}"))
    btn, _ = button(gx + 18, y + 284, "View YAML")
    b.append(btn)

    # validation
    vy = y + 348
    b.append(rect(gx, vy, W - 48 - gx, 80, "#F0FDF4", "#BBF7D0", 12))
    b.append(f'<circle cx="{gx + 28}" cy="{vy + 30}" r="9" fill="{OK}"/>'
             f'<path d="M{gx + 23.5} {vy + 30}l3 3 5.5-6" stroke="#fff" stroke-width="2" fill="none" '
             'stroke-linecap="round" stroke-linejoin="round"/>')
    b.append(t(gx + 46, vy + 35, "Valid", 13.5, "#166534", 700))
    b.append(t(gx + 46, vy + 58, "Entrypoints inside src/ · references resolve · no cycles", 12, "#15803D"))
    svg("flow-editor.svg", W, H, "".join(b))


# ================================================================ 4. the workspace-code step
def code_step():
    W, H = 1240, 640
    b = [heading("Run workspace code: the form comes from the function",
                 "The step catalog reads src/ with ast (never imports it) and turns each argument into a field")]

    # source file
    b.append(f'<g filter="url(#sh)">{rect(40, 110, 470, 330, "url(#slate)", "none", 14, 0)}</g>')
    b.append(mono(60, 138, "src/bank/enrich.py", 12, "#E2E8F0", 600))
    code = [
        ([("def ", "#F472B6"), ("accounts", "#93C5FD"), ("(", "#E2E8F0")], 0),
        ([("run_date", "#FDE68A"), (": date,", "#CBD5E1")], 1),
        ([("min_balance", "#FDE68A"), (": int = 1000,", "#CBD5E1")], 1),
        ([("flag_closed", "#FDE68A"), (": bool = False,", "#CBD5E1")], 1),
        ([("ctx", "#94A3B8"), ("=None,", "#94A3B8")], 1),
        ([(") -> dict:", "#E2E8F0")], 0),
        ([('"""Flag accounts above a balance', "#86EFAC")], 1),
        ([('for the run date."""', "#86EFAC")], 1),
        ([("spark = runtime.spark_session()", "#CBD5E1")], 1),
        ([("...", "#64748B")], 1),
        ([("return ", "#F472B6"), ('{"rows": ', "#CBD5E1"), ("n", "#FDE68A"), ("}", "#CBD5E1")], 1),
    ]
    for i, (parts, ind) in enumerate(code):
        x = 60 + ind * 28
        for s, c in parts:
            b.append(mono(x, 170 + i * 23, s, 13, c))
            x += len(s) * 7.8

    # mapping arrows
    b.append(path("M515 220 C 580 220, 590 260, 650 262", "#6366F1", "ari", dash=True))
    b.append(t(640, 204, "argument → field", 11.5, "#4338CA", 600, "end"))
    b.append(path("M515 400 C 580 400, 590 520, 650 520", "#6366F1", "ari", dash=True))
    b.append(t(646, 550, "return keys → output", 11.5, "#4338CA", 600, "end"))

    # panel
    px, pw = 656, 544
    b.append(f'<g filter="url(#sh2)">{rect(px, 110, pw, 490, CARD, LINE, 14)}</g>')
    b.append(icon("code", px + 20, 128, 32) + t(px + 62, 150, "Run workspace code", 16, INK, 700))
    b.append(t(px + pw - 20, 150, "✕", 14, MUTED, 400, "end"))
    b.append(t(px + 20, 186, "Function", 12, "#334155", 600))
    b.append(rect(px + 20, 194, pw - 40, 36, CARD, BLUE, 8, 1.5))
    b.append(mono(px + 34, 217, "bank.enrich:accounts", 13, INK, 600) + t(px + pw - 34, 217, "▾", 12, MUTED, 400, "end"))
    b.append(t(px + 20, 248, "Flag accounts above a balance for the run date.", 12, MUTED))

    fields = [("run_date", "date · required", "{params.run_date}"), ("min_balance", "integer", "1000"),
              ("flag_closed", "boolean", "toggle")]
    fy = 268
    for name, typ, val in fields:
        b.append(mono(px + 20, fy + 14, name, 12.5, INK, 600) + t(px + 20 + len(name) * 7.8 + 10, fy + 14, typ, 11.5, MUTED))
        if val == "toggle":
            b.append(rect(px + 20, fy + 24, 40, 22, "#CBD5E1", "none", 11, 0) + f'<circle cx="{px + 32}" cy="{fy + 35}" r="8" fill="#fff"/>')
            b.append(t(px + 70, fy + 40, "default: off", 12, MUTED))
        else:
            b.append(rect(px + 20, fy + 22, pw - 84, 34, CARD, "#CBD5E1", 8))
            if val.startswith("{"):
                c, _ = chip(px + 28, fy + 28, val)
                b.append(c)
            else:
                b.append(mono(px + 32, fy + 44, val, 13))
            b.append(rect(px + pw - 56, fy + 22, 36, 34, "#EEF2FF", "#C7D2FE", 8)
                     + mono(px + pw - 38, fy + 44, "{x}", 12, "#4338CA", 700, "middle"))
        fy += 72

    b.append(rect(px + 20, fy + 4, pw - 40, 44, "#F3EEFE", "#F3EEFE", 8))
    b.append(t(px + 34, fy + 23, "Output", 12, "#5B21B6", 700))
    c, cw = chip(px + 90, fy + 11, "rows")
    b.append(c + t(px + 98 + cw, fy + 27, "from the last successful run", 11.5, "#6D28D9"))
    by = fy + 64
    btn, w1 = button(px + 20, by, "View code")
    b.append(btn)
    btn, _ = button(px + 30 + w1, by, "Edit in Workspace ↗")
    b.append(btn)
    b.append(t(40, 480, "Code is changed only in the Workspace tab (an admin-level power, principle 14).", 13, MUTED))
    b.append(t(40, 502, "The flow calls a function by its entrypoint; secrets come from ctx.connection(name).", 13, MUTED))
    svg("code-step.svg", W, H, "".join(b))


# ================================================================ 5. references between steps
def references():
    W, H = 1240, 470
    b = [heading("Values flow from step to step", "The {x} button lists the flow's parameters and earlier steps' outputs; "
                 "nobody types ${...} by hand")]
    # flow parameters box
    b.append(f'<g filter="url(#sh)">{rect(40, 120, 220, 130, CARD, LINE, 12)}</g>')
    b.append(t(58, 148, "Run form", 14, INK, 700))
    b.append(t(58, 174, "run_date", 12, "#334155", 600))
    b.append(rect(58, 182, 184, 30, CARD, "#CBD5E1", 7) + mono(70, 202, "2026-12-09", 12.5))
    b.append(t(58, 236, "or the schedule's date", 11.5, MUTED))

    nodes = [(330, "ingest", "ingest_core", ["rows: 52 310"]), (620, "code", "enrich", ["rows: 1 234"]),
             (910, "pipeline", "build_silver", ["tables: 2"])]
    for x, kind, key, outs in nodes:
        edge, fill, ink = KIND[kind]
        b.append(f'<g filter="url(#sh)">{rect(x, 120, 250, 130, CARD, edge, 12, 1.5)}</g>')
        b.append(icon(kind, x + 16, 136, 32) + mono(x + 58, 158, key, 13.5, INK, 700))
        b.append(t(x + 16, 196, "output", 11.5, MUTED, 600))
        for i, o in enumerate(outs):
            b.append(rect(x + 16, 206 + i * 28, 218, 26, fill, fill, 6) + mono(x + 26, 223 + i * 28, o, 12, ink))
    b.append(arrow(264, 185, 324, 185, "#94A3B8"))
    b.append(arrow(584, 185, 614, 185, "#94A3B8"))
    b.append(arrow(874, 185, 904, 185, "#94A3B8"))

    # the picker popover on build_silver
    b.append(path("M950 254 V 286", "#6366F1", "ari"))
    px = 690
    b.append(f'<g filter="url(#sh2)">{rect(px, 290, 510, 150, CARD, LINE, 12)}</g>')
    b.append(t(px + 18, 316, "Insert a value", 13, INK, 700))
    opts = [("Parameters", "params.run_date", "${params.run_date}", False),
            ("enrich", "enrich.rows", "${tasks.enrich.output.rows}", True),
            ("ingest_core", "ingest_core.rows", "${tasks.ingest_core.output.rows}", False)]
    for i, (group, label, raw, sel) in enumerate(opts):
        oy = 330 + i * 34
        if sel:
            b.append(rect(px + 10, oy - 2, 490, 32, "#EEF2FF", "#EEF2FF", 7))
        b.append(t(px + 20, oy + 18, group, 11.5, MUTED, 600))
        c, _ = chip(px + 112, oy + 3, label)
        b.append(c + mono(px + 494, oy + 18, raw, 10.5, "#64748B", 400, "end"))

    # how it is saved
    b.append(rect(40, 300, 620, 140, "#0F172A", "none", 12, 0))
    b.append(mono(60, 328, "# what Save writes", 12, "#64748B"))
    for i, (s, c) in enumerate((("- key: build_silver", "#5EEAD4"), ("  type: pipeline", "#CBD5E1"),
                                ("  pipeline: silver_accounts", "#CBD5E1"), ("  parameters:", "#CBD5E1"),
                                ("    run_date: ${params.run_date}", "#FDE68A"),
                                ("    rows: ${tasks.enrich.output.rows}", "#FDE68A"))):
        b.append(mono(60 + (0 if i < 4 else 0), 350 + i * 15, s, 12, c))
    svg("references.svg", W, H, "".join(b))


# ================================================================ 6. a run
def run_view():
    W, H = 1240, 540
    body, top = frame(W, H, "prooflix.local/ingestiq/runs/7c1e09a4b2d1", active="Runs")
    b = [body]
    b.append(t(48, top + 38, "Daily bank flow", 19, INK, 700))
    (p, pw) = pill(212, top + 23, "Running", BLUE_L, BLUE_D)
    b.append(p + t(222 + pw, top + 38, "schedule · run_date 2026-12-09 · started 02:00:00", 12.5, MUTED))
    btn, _ = button(W - 120, top + 18, "Stop", w=72)
    b.append(btn)

    # tree
    y = top + 64
    b.append(rect(48, y, 560, 330, CARD, LINE, 12))
    b.append(t(66, y + 28, "Steps", 13.5, INK, 700))
    rows = [(0, "ingest", "ingest_core", "ok", "Succeeded", "2 min 14 s"),
            (0, "code", "enrich", "ok", "Succeeded", "48 s"),
            (0, "pipeline", "build_silver", "run", "Running", "1 min 03 s"),
            (1, "code", "silver_accounts › clean", "ok", "Succeeded", "31 s"),
            (1, "code", "silver_accounts › merge", "run", "Running", "32 s")]
    for i, (ind, kind, key, st, label, dur) in enumerate(rows):
        ry = y + 46 + i * 52
        if i == 1:
            b.append(rect(56, ry - 4, 544, 46, BLUE_L, BLUE_L, 8))
        x = 70 + ind * 28
        if ind:
            b.append(f'<path d="M{x - 14} {ry - 10} V {ry + 18} H {x - 4}" fill="none" stroke="#CBD5E1" stroke-width="1.5"/>')
        b.append(icon(kind, x, ry + 2, 28) + mono(x + 38, ry + 21, key, 12.5, INK, 600))
        col = OK if st == "ok" else BLUE
        b.append(f'<circle cx="440" cy="{ry + 16}" r="5" fill="{col}"/>' + t(452, ry + 21, label, 12, col, 600))
        b.append(t(588, ry + 21, dur, 12, MUTED, 400, "end"))

    # log panel
    lx = 628
    b.append(rect(lx, y, W - 48 - lx, 330, "#0F172A", "none", 12, 0))
    b.append(t(lx + 18, y + 28, "enrich · log", 13.5, "#E2E8F0", 700))
    (p, _) = pill(lx + 120, y + 14, "attempt 1", "#1E293B", "#94A3B8")
    b.append(p)
    log = [("02:02:15", "enriching 2026-12-09", "#CBD5E1"), ("02:02:16", "connection crm: ********", "#CBD5E1"),
           ("02:02:41", "read 52 310 rows from bronze.accounts", "#CBD5E1"),
           ("02:02:58", "flagged 1 234 accounts over 1000", "#CBD5E1"), ("02:03:03", "done", "#86EFAC")]
    for i, (ts, s, c) in enumerate(log):
        b.append(mono(lx + 18, y + 62 + i * 24, ts, 12, "#64748B") + mono(lx + 96, y + 62 + i * 24, s, 12, c))
    b.append(rect(lx + 18, y + 196, W - 48 - lx - 36, 116, "#1E293B", "none", 8, 0))
    b.append(t(lx + 34, y + 220, "Output", 12, "#94A3B8", 700))
    b.append(mono(lx + 34, y + 246, '{"rows": 1234}', 13, "#FDE68A"))
    b.append(t(lx + 34, y + 276, "used by build_silver as rows", 12, "#94A3B8"))
    b.append(t(lx + 34, y + 298, "(${tasks.enrich.output.rows})", 11.5, "#64748B", family=MONO))
    svg("run-view.svg", W, H, "".join(b))


overview()
step_types()
flow_editor()
code_step()
references()
run_view()
print("drew", ", ".join(sorted(p.name for p in OUT.glob("*.svg"))))
