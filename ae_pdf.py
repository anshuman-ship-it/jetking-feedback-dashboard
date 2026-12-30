"""
One-page-per-observation PDF report for the Academic Excellence (AE) class
observations — the downloadable version of the "Class observation dashboard"
layout (headline score, four key numbers, every rating, what was observed,
suggestions, session details).

Used by academic_excellence.py: build_observation_pdf(raw_row, qmap) returns
the PDF as bytes for st.download_button. Works for both the Technical and the
Employability (PD) forms — the questions come from the qmap passed in.

Pure reportlab, no Streamlit imports, so it can be tested on its own.
"""

import io
import re
from datetime import datetime

import pandas as pd
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    KeepTogether, ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

INK = colors.HexColor("#1f1f1f")
MUTED = colors.HexColor("#5f5f5f")
RULE = colors.HexColor("#dedede")
STRONG_RULE = colors.HexColor("#1f1f1f")
LOW = colors.HexColor("#d9480f")  # scores of 1 or 2, and "Not rated"
LOW_HEX = "#d9480f"

# Longer, plain-English labels for the report (the dashboard uses shorter
# chart labels). Anything missing falls back to the qmap's short label.
PDF_LABELS = {
    "T1": "Started class on time",
    "T2": "Conducted SLP activities",
    "T3": "Provided pre-read materials",
    "T4": "Displayed LMS content on the classroom TV",
    "T5": "Showed technical expertise in the topic",
    "T6": "Asked questions at regular intervals",
    "P1": "Started class on time",
    "P2": "Conducted the class according to the logsheet",
    "P3": "Students applied the concepts confidently",
    "P4": "Session was engaging and interactive",
    "P5": "Activities helped students participate actively",
    "P6": "Students expressed their thoughts and opinions",
    "P7": "Followed the EFER model",
    "B1": "Treated students with respect and professionalism",
    "B2": "Encouraged participation and interaction",
    "B3": "Approachable and willing to clarify doubts",
    "B4": "Created a positive, motivating environment",
    "B5": "Provided constructive feedback",
    "B6": "Patient while explaining difficult concepts",
    "B7": "Maintained discipline in a friendly atmosphere",
    "B8": "Encouraged teamwork and peer learning",
    "B10": "Properly groomed and professionally dressed",
    "B9": "Overall satisfaction with teaching and mentoring",
}

# Plain-language versions for the headline sentence ("... scored lowest").
SUMMARY_WORDS = {
    "T1": "punctuality", "P1": "punctuality",
    "T2": "SLP activities", "T3": "pre-read materials", "T4": "classroom TV content",
    "T5": "technical expertise", "T6": "asking questions",
    "P2": "following the logsheet", "P3": "applying concepts", "P4": "engagement",
    "P5": "participation in activities", "P6": "students sharing opinions", "P7": "the EFER model",
    "B1": "respect", "B2": "encouraging participation", "B3": "approachability",
    "B4": "a motivating environment", "B5": "constructive feedback", "B6": "patience",
    "B7": "discipline", "B8": "teamwork", "B10": "grooming", "B9": "overall satisfaction",
}

CAT_TITLES = {"cat1": None, "cat2": "Behavioural"}  # cat1 title depends on the form


def _clean(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    s = str(v).strip()
    return "" if s.lower() in ("nan", "nat", "none") else s


def _esc(s):
    """Escape for reportlab's mini-markup and drop characters the built-in
    Helvetica font can't draw (they'd show as black boxes)."""
    s = (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
    try:
        s.encode("cp1252")
        return s
    except UnicodeEncodeError:
        return "".join(ch if _cp1252_ok(ch) else "?" for ch in s)


def _cp1252_ok(ch):
    try:
        ch.encode("cp1252")
        return True
    except UnicodeEncodeError:
        return False


def _score(v):
    """'4', 4, 4.0 or '4 - Agree' -> 4. Anything else -> None (not rated)."""
    s = _clean(v)
    m = re.match(r"^\s*([1-5])(?:\.0+)?\b", s)
    return int(m.group(1)) if m else None


def _fmt(x):
    return f"{x:.1f}" if x is not None else "—"


def _date(v, with_time=False):
    s = _clean(v)
    if not s:
        return ""
    ts = pd.to_datetime(s, errors="coerce", dayfirst=False)
    if pd.isna(ts):
        return s
    out = f"{ts.day} {ts.strftime('%B %Y')}"
    if with_time and (ts.hour or ts.minute):
        out += ", " + ts.strftime("%I:%M %p").lstrip("0")
    return out


def _join_words(words):
    words = list(words)
    if len(words) == 1:
        return words[0]
    return ", ".join(words[:-1]) + " and " + words[-1]


def _cap(s):
    return s[:1].upper() + s[1:] if s else s


def parse_comment(text):
    """Split the free-text comment into (observations, suggestions), each a
    list of (label, body). Understands the AE team's usual format:

        Observations:
        1. Punctuality: The class started late ...
        Suggestions for improvement:
        1. Share the screen ...

    Anything that doesn't follow it still comes through as plain items."""
    text = _clean(text)
    if not text:
        return [], []
    obs, sug = [], []
    target = obs
    current = None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        low = line.lower().rstrip(":").strip()
        if re.match(r"^suggestions?( for improvements?)?$", low):
            target, current = sug, None
            continue
        if re.match(r"^observations?$", low):
            target, current = obs, None
            continue
        m = re.match(r"^(?:\d+[.)]|[-•*])\s*(.+)$", line)
        if m:
            body = m.group(1).strip()
            lab = ""
            lm = re.match(r"^([^:]{2,40}):\s+(.+)$", body)
            if lm:
                lab, body = lm.group(1).strip(), lm.group(2).strip()
            current = [lab, body]
            target.append(current)
        elif current is not None:
            current[1] += " " + line  # continuation of the previous item
        else:
            current = ["", line]
            target.append(current)
    return [tuple(x) for x in obs], [tuple(x) for x in sug]


def observation_summary(raw_row, qmap, cat1_title="Technical"):
    """Everything the PDF shows, as plain data (also handy for testing)."""
    rated = []
    for code, full_q, short, cat in qmap:
        rated.append(dict(code=code, cat=cat, label=PDF_LABELS.get(code, short),
                          score=_score(raw_row.get(full_q))))
    scored = [r for r in rated if r["score"] is not None]
    total = sum(r["score"] for r in scored)
    overall = total / len(scored) if scored else None
    cats = {}
    for cat in ("cat1", "cat2"):
        rows = [r for r in rated if r["cat"] == cat]
        got = [r["score"] for r in rows if r["score"] is not None]
        cats[cat] = dict(
            title=cat1_title if cat == "cat1" else "Behavioural",
            rows=rows, avg=(sum(got) / len(got)) if got else None,
            n_rated=len(got), n=len(rows),
        )

    headline = ""
    if scored:
        lo, hi = min(r["score"] for r in scored), max(r["score"] for r in scored)
        if lo < hi:
            low_words = [SUMMARY_WORDS.get(r["code"], r["label"]) for r in scored if r["score"] == lo][:3]
            high_words = [SUMMARY_WORDS.get(r["code"], r["label"]) for r in scored if r["score"] == hi][:3]
            headline = (f"{_cap(_join_words(low_words))} scored lowest. "
                        f"{_cap(_join_words(high_words))} scored highest.")
        else:
            headline = f"Every rated question scored {lo}."
    return dict(rated=rated, total=total, n_scored=len(scored), overall=overall,
                cats=cats, headline=headline)


def build_observation_pdf(raw_row, qmap, *, trainer, centre, auditor, course="", batch="",
                          cat1_title="Technical", form_label="Technical class observation",
                          date_col="Observation Date & Time",
                          attendance_col="Total attendance in class",
                          topic_col="Activity / Session Topic",
                          comment_col="Observations / Comments for improvements (if any):",
                          email_col="Email Address", new_trainer=False):
    """Returns the PDF for one observation (one response row) as bytes.
    raw_row is the untouched response row (a pandas Series or dict)."""
    get = raw_row.get if hasattr(raw_row, "get") else (lambda k, d=None: d)
    s = observation_summary(raw_row, qmap, cat1_title)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
        topMargin=18 * mm, bottomMargin=18 * mm,
        title=f"Class observation – {trainer}", author="Jetking Academic Excellence",
    )
    W = doc.width

    st_title = ParagraphStyle("t", fontName="Helvetica-Bold", fontSize=24, leading=28, textColor=INK, spaceAfter=8)
    st_lead = ParagraphStyle("l", fontName="Helvetica", fontSize=11, leading=15, textColor=INK, spaceAfter=4)
    st_meta = ParagraphStyle("m", fontName="Helvetica", fontSize=9.5, leading=13, textColor=MUTED)
    st_h2 = ParagraphStyle("h2", fontName="Helvetica-Bold", fontSize=15, leading=19, textColor=INK, spaceBefore=14, spaceAfter=4)
    st_small = ParagraphStyle("s", fontName="Helvetica", fontSize=9, leading=12, textColor=MUTED, spaceAfter=6)
    st_cell = ParagraphStyle("c", fontName="Helvetica", fontSize=10, leading=13, textColor=INK)
    st_cell_b = ParagraphStyle("cb", parent=st_cell, fontName="Helvetica-Bold")
    st_num = ParagraphStyle("n", parent=st_cell, alignment=TA_RIGHT, fontName="Helvetica-Bold")
    st_body = ParagraphStyle("b", fontName="Helvetica", fontSize=10, leading=14, textColor=INK, spaceAfter=4)
    st_kbig = ParagraphStyle("kb", fontName="Helvetica-Bold", fontSize=22, leading=26, textColor=INK)
    st_klab = ParagraphStyle("kl", fontName="Helvetica", fontSize=9, leading=12, textColor=INK)
    st_ksub = ParagraphStyle("ks", fontName="Helvetica", fontSize=9, leading=12, textColor=MUTED)

    story = []
    first = trainer.split()[0] if trainer else "This"
    possessive = f"{first}'s" if trainer else "This"
    if s["overall"] is not None:
        story.append(Paragraph(_esc(f"{possessive} class scored {_fmt(s['overall'])} out of 5"), st_title))
    else:
        story.append(Paragraph(_esc(f"{possessive} class observation"), st_title))
    if s["headline"]:
        story.append(Paragraph(_esc(s["headline"]), st_lead))
    obs_date = _date(get(date_col))
    meta = ", ".join(x for x in [centre, obs_date] if x)
    meta = (meta + "." if meta else "") + (f" Observed by {auditor}." if auditor else "")
    story.append(Paragraph(_esc(meta.strip()) + f"<br/>{_esc(form_label)}", st_meta))
    story.append(Spacer(1, 12))

    # --- Four key numbers ---
    def kpi(value, label, sub, low=False):
        col = LOW_HEX if low else "#1f1f1f"
        return [Paragraph(f'<font color="{col}">{_esc(value)}</font>', st_kbig),
                Paragraph(_esc(label), st_klab), Paragraph(_esc(sub), st_ksub)]
    c1, c2 = s["cats"]["cat1"], s["cats"]["cat2"]
    attendance = _clean(get(attendance_col))
    att = attendance.split(".")[0] if re.match(r"^\d+(\.0+)?$", attendance) else (attendance or "—")
    kpis = [
        kpi(_fmt(s["overall"]), "Overall average",
            f"{s['total']} of {s['n_scored'] * 5} points" if s["n_scored"] else "No ratings",
            low=s["overall"] is not None and s["overall"] < 3),
        kpi(_fmt(c1["avg"]), f"{c1['title']} average", f"{c1['n_rated']} of {c1['n']} rated",
            low=c1["avg"] is not None and c1["avg"] < 3),
        kpi(_fmt(c2["avg"]), "Behavioural average", f"{c2['n_rated']} of {c2['n']} rated",
            low=c2["avg"] is not None and c2["avg"] < 3),
        kpi(att, "Students in class", ""),
    ]
    kt = Table([[k for k in kpis]], colWidths=[W / 4] * 4)
    kt.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    story.append(kt)

    # --- Ratings by question ---
    story.append(Paragraph("Ratings by question", st_h2))
    story.append(Paragraph("1 = Strongly Disagree, 5 = Strongly Agree. Orange marks scores of 1 or 2.", st_small))
    for cat in ("cat1", "cat2"):
        c = s["cats"][cat]
        data = [[Paragraph(_esc(c["title"]), st_cell_b), Paragraph(_fmt(c["avg"]), st_num)]]
        for r in c["rows"]:
            if r["score"] is None:
                val = f'<font color="{LOW_HEX}">Not rated</font>'
            elif r["score"] <= 2:
                val = f'<font color="{LOW_HEX}">{r["score"]}</font>'
            else:
                val = str(r["score"])
            data.append([Paragraph(_esc(r["label"]), st_cell), Paragraph(val, st_num)])
        t = Table(data, colWidths=[W - 28 * mm, 28 * mm], repeatRows=1)
        t.setStyle(TableStyle([
            ("LINEBELOW", (0, 0), (-1, 0), 1.2, STRONG_RULE),
            ("LINEBELOW", (0, 1), (-1, -1), 0.5, RULE),
            ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        story.append(t)
        story.append(Spacer(1, 10))

    # --- What was observed / suggestions ---
    obs, sug = parse_comment(get(comment_col))

    if obs:
        # Heading kept with the first item so it never sits alone at a page end.
        story.append(KeepTogether([Paragraph("What was observed", st_h2),
                                   _renumber(obs[:1], st_body, start=1)]))
        if len(obs) > 1:
            story.append(_renumber(obs[1:], st_body, start=2))
    if sug:
        story.append(KeepTogether([Paragraph("Suggestions for improvement", st_h2),
                                   _renumber(sug, st_body, start=1)]))
    if not obs and not sug:
        story.append(Paragraph("What was observed", st_h2))
        story.append(Paragraph("No written observations were added for this class.", st_small))

    # --- Session details ---
    rows = [
        ("Mentor", trainer + (" (new trainer, not in the list)" if new_trainer else "")),
        ("Centre", centre),
        ("Topic", _clean(get(topic_col))),
        ("Date and time", _date(get(date_col), with_time=True)),
        ("Attendance", att if att != "—" else ""),
        ("Course", course),
        ("Batch code", batch),
        ("Observer", auditor),
        ("Observer email", _clean(get(email_col))),
        ("Submitted", _date(get("Timestamp"), with_time=True)),
    ]
    rows = [(k, v) for k, v in rows if _clean(v)]
    dt = Table([[Paragraph(_esc(k), st_cell_b), Paragraph(_esc(v), st_cell)] for k, v in rows],
               colWidths=[42 * mm, W - 42 * mm])
    dt.setStyle(TableStyle([
        ("LINEBELOW", (0, 0), (-1, -1), 0.5, RULE),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    story.append(KeepTogether([Paragraph("Session details", st_h2), dt]))

    generated = datetime.now().strftime("%d %b %Y")

    def footer(canvas, d):
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(MUTED)
        canvas.drawString(d.leftMargin, 10 * mm,
                          f"Jetking Academic Excellence · Class observation · generated {generated}")
        canvas.drawRightString(A4[0] - d.rightMargin, 10 * mm, f"Page {d.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


def _renumber(items, style, start=1):
    flow = []
    for i, (lab, body) in enumerate(items, start=start):
        txt = (f"<b>{_esc(lab)}:</b> " if lab else "") + _esc(body)
        flow.append(ListItem(Paragraph(txt, style), leftIndent=14, value=i))
    return ListFlowable(flow, bulletType="1", bulletFormat="%s.", bulletFontName="Helvetica",
                        bulletFontSize=10, leftIndent=16, start=start, spaceBefore=2)


def pdf_file_name(trainer, obs_date_value, centre=""):
    d = pd.to_datetime(_clean(obs_date_value), errors="coerce")
    ds = d.strftime("%Y-%m-%d") if not pd.isna(d) else "undated"
    slug = re.sub(r"[^A-Za-z0-9]+", "_", f"{trainer}_{centre}").strip("_")
    return f"Class_observation_{slug}_{ds}.pdf"
