"""
Whole-SOP import / export.

The whole SOP is written as one text, in the same simple format the section
editor uses, plus one extra rule: a line starting with a single "# " starts a
new section. Right under it these optional lines set the section's details:

    # The first-call script
    Goal: Open well and get permission to ask questions
    Minutes: 10
    Training: yes          (no = reference only)
    Hidden: no
    ## Opening
    You: Namaste ...

Word (.docx) and PDF files are first turned into this text (Heading 1 /
biggest font = section, smaller headings = "## ", lists = "- ", tables = "| |"),
so every route ends in parse_text().
"""
import io
import re
import zipfile
from collections import Counter
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

META_RE = re.compile(r"^(goal|minutes|time|training|hidden)\s*:\s*(.*)$", re.I)
BULLET_RE = re.compile(r"^\s*(?:[•●▪◦■□➢➤►‣∙·\-–—*]|\d{1,2}[.)])\s+")
YES = {"yes", "y", "true", "1", "haan", "ha", "on"}


# --------------------------------------------------------------------------
# text <-> sections
# --------------------------------------------------------------------------
def export_text(sections):
    out = []
    for s in sections:
        out.append(f"# {s['title']}")
        if s.get("goal"):
            out.append(f"Goal: {s['goal']}")
        out.append(f"Minutes: {s.get('minutes') or 5}")
        out.append(f"Training: {'yes' if s.get('in_training') else 'no'}")
        if s.get("hidden"):
            out.append("Hidden: yes")
        out.append((s.get("body") or "").strip())
        out.append("")
    return "\n".join(out).strip() + "\n"


def parse_text(text, default_title="SOP"):
    """Whole-SOP text -> list of section dicts (title, goal, minutes, body, in_training, hidden).
    goal / minutes / in_training / hidden are None when the text does not say."""
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    heads = [(i, len(m.group(1))) for i, m in enumerate(re.match(r"^(#{1,6})\s+\S", ln.strip()) for ln in lines) if m]
    levels = [lv for _, lv in heads]
    top = min(levels) if levels else None
    # A single biggest heading at the start with smaller headings below it is the document's
    # title, not a section ("# Calling SOP 2027" then "## Greeting", "## Price"...)
    if top and levels.count(top) == 1 and heads[0][1] == top and len(set(levels)) > 1:
        nxt = next((ln.strip() for ln in lines[heads[0][0] + 1:] if ln.strip()), "")
        if not META_RE.match(nxt):
            lines = lines[:heads[0][0]] + lines[heads[0][0] + 1:]
            top = min(lv for lv in levels if lv != top)
    sections, cur, in_meta = [], None, False

    def new(title):
        title = re.sub(r"^\s*(?:(?:section|module|step)\s*)?\d{1,2}\s*[.):\-–]\s*", "", title, flags=re.I)
        return dict(title=title.strip()[:120] or "Untitled", goal=None, minutes=None, in_training=None,
                    hidden=None, lines=[])

    for raw in lines:
        line = raw.rstrip()
        m = re.match(r"^(#{1,6})\s+(.*)$", line.strip())
        if m and len(m.group(1)) == top:
            cur = new(m.group(2))
            sections.append(cur)
            in_meta = True
            continue
        if cur is None:
            if not line.strip():
                continue
            cur = new("Introduction" if top else default_title)
            sections.append(cur)
            in_meta = False
        if in_meta:
            mm = META_RE.match(line.strip())
            if mm:
                key, val = mm.group(1).lower(), mm.group(2).strip()
                if key == "goal":
                    cur["goal"] = val[:300]
                elif key in ("minutes", "time"):
                    digits = re.sub(r"\D", "", val)
                    cur["minutes"] = min(max(int(digits), 1), 180) if digits else None
                elif key == "training":
                    cur["in_training"] = val.lower() in YES
                elif key == "hidden":
                    cur["hidden"] = val.lower() in YES
                continue
            if line.strip():
                in_meta = False
        if m:  # deeper heading -> sub-heading inside the section
            line = "## " + m.group(2).strip()
        cur["lines"].append(line)
    out = []
    for s in sections:
        body = "\n".join(s.pop("lines")).strip()
        body = re.sub(r"\n{3,}", "\n\n", body)
        s["body"] = body + "\n" if body else ""
        out.append(s)
    return [s for s in out if s["body"] or s["goal"] or len(out) == 1]


def estimate_minutes(body):
    return max(2, min(60, round(len((body or "").split()) / 130) or 2))


# --------------------------------------------------------------------------
# Word (.docx) -> text
# --------------------------------------------------------------------------
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _w(tag):
    return W + tag


def docx_to_text(raw):
    z = zipfile.ZipFile(io.BytesIO(raw))
    names = {}
    if "word/styles.xml" in z.namelist():
        for st in ET.fromstring(z.read("word/styles.xml")).iter(_w("style")):
            sid = st.get(_w("styleId"))
            name_el = st.find(_w("name"))
            outline = st.find(f"{_w('pPr')}/{_w('outlineLvl')}")
            names[sid] = ((name_el.get(_w("val")) if name_el is not None else sid or "").lower(),
                          int(outline.get(_w("val"))) + 1 if outline is not None else None)
    body = ET.fromstring(z.read("word/document.xml")).find(_w("body"))

    def para_text(p):
        parts = []
        for el in p.iter():
            if el.tag == _w("t"):
                parts.append(el.text or "")
            elif el.tag in (_w("tab"), _w("br"), _w("cr")):
                parts.append(" ")
        return re.sub(r"[ \t]+", " ", "".join(parts)).strip()

    def all_bold(p):
        runs = [r for r in p.iter(_w("r")) if "".join(t.text or "" for t in r.iter(_w("t"))).strip()]
        if not runs:
            return False
        for r in runs:
            b = r.find(f"{_w('rPr')}/{_w('b')}")
            if b is None or b.get(_w("val")) in ("0", "false"):
                return False
        return True

    items = []   # (kind, level, text) kind: h | li | p | tip | row
    for el in body:
        if el.tag == _w("p"):
            text = para_text(el)
            if not text:
                continue
            ppr = el.find(_w("pPr"))
            sid = ppr.find(_w("pStyle")).get(_w("val")) if ppr is not None and ppr.find(_w("pStyle")) is not None else ""
            sname, slevel = names.get(sid, (sid.lower(), None))
            olvl = ppr.find(_w("outlineLvl")) if ppr is not None else None
            hm = re.match(r"heading\s*(\d)", sname)
            level = int(hm.group(1)) if hm else (int(olvl.get(_w("val"))) + 1 if olvl is not None else slevel)
            if sname in ("title", "instructions"):
                continue                          # the document's own title / our how-to note
            if level and level < 9:
                items.append(("h", level, text))
            elif "tip" in sname or "quote" in sname:
                items.append(("tip", None, text.lstrip("> ").strip()))
            elif (ppr is not None and ppr.find(_w("numPr")) is not None) or "list" in sname:
                items.append(("li", None, BULLET_RE.sub("", text)))
            else:
                items.append(("p", None, text, all_bold(el) and len(text) < 90 and not text.endswith((".", ":"))))
        elif el.tag == _w("tbl"):
            for tr in el.iter(_w("tr")):
                cells = [" ".join(para_text(p) for p in tc.iter(_w("p"))).strip().replace("|", "/")
                         for tc in tr.findall(_w("tc"))]
                if any(cells):
                    items.append(("row", None, cells))
            items.append(("end", None, ""))
    if not any(i[0] == "h" for i in items):       # no heading styles: bold short lines act as headings
        items = [("h", 1, i[2]) if i[0] == "p" and i[3] else i for i in items]
    return _items_to_text(items)


def _items_to_text(items):
    out = []
    for it in items:
        kind, level, text = it[0], it[1], it[2]
        if kind == "h":
            out += ["", "#" * min(level, 6) + " " + text]
        elif kind == "li":
            out.append("- " + text)
        elif kind == "tip":
            out += ["> " + text, ""]
        elif kind == "row":
            out.append("| " + " | ".join(text) + " |")
        elif kind == "end":
            out.append("")
        else:
            if BULLET_RE.match(text):
                out.append("- " + BULLET_RE.sub("", text))
            else:
                out += [text, ""]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip() + "\n"


# --------------------------------------------------------------------------
# PDF -> text (headings found by font size)
# --------------------------------------------------------------------------
def _starts_new(text):
    from training import _SPEAKER_RE, _DO_RE
    return bool(_SPEAKER_RE.match(text) or _DO_RE.match(text) or META_RE.match(text) or text.startswith(("|", ">")))


def pdf_to_text(raw):
    import pdfplumber
    lines = []   # dicts: text, size, bold, top, page, bottom
    with pdfplumber.open(io.BytesIO(raw)) as pdf:
        for pno, page in enumerate(pdf.pages[:200]):
            words = page.extract_words(extra_attrs=["size", "fontname"], use_text_flow=True, keep_blank_chars=False)
            rows = []
            for w in words:
                if rows and abs(w["top"] - rows[-1]["top"]) < 3:
                    rows[-1]["w"].append(w)
                else:
                    rows.append(dict(top=w["top"], w=[w]))
            for r in rows:
                ws = r["w"]
                text = " ".join(w["text"] for w in ws).strip()
                if not text:
                    continue
                lines.append(dict(text=text, size=round(max(w["size"] for w in ws), 1),
                                  bold=all(re.search(r"bold|black|heavy|semibold", w["fontname"], re.I) for w in ws),
                                  top=r["top"], bottom=max(w["bottom"] for w in ws), page=pno))
    if not lines:
        return ""
    # drop page numbers and lines repeated on most pages (headers / footers)
    pages = max(l["page"] for l in lines) + 1
    counts = Counter(l["text"] for l in lines)
    lines = [l for l in lines if not re.fullmatch(r"(page\s*)?\d+(\s*(of|/)\s*\d+)?", l["text"], re.I)
             and not (pages >= 3 and counts[l["text"]] >= pages * 0.6)]
    weight = Counter()
    for l in lines:
        weight[l["size"]] += len(l["text"])
    body = weight.most_common(1)[0][0]
    big = sorted({l["size"] for l in lines if l["size"] >= body + 1.5 and len(l["text"]) < 120}, reverse=True)
    level_of = {s: min(i + 1, 4) for i, s in enumerate(big[:4])}
    use_bold = not big
    items, prev = [], None
    for l in lines:
        text = l["text"]
        lvl = level_of.get(l["size"])
        if lvl is None and l["size"] in big:
            lvl = 4
        if lvl is None and use_bold and l["bold"] and len(text) < 90 and not text.endswith((".", ",")):
            lvl = 1
        gap = (l["top"] - prev["bottom"]) if prev and prev["page"] == l["page"] else 999
        if lvl:
            if items and items[-1][0] == "h" and items[-1][1] == lvl and 0 <= gap < l["size"]:
                items[-1] = ("h", lvl, items[-1][2] + " " + text)       # heading wrapped onto 2 lines
            else:
                items.append(("h", lvl, text))
        elif BULLET_RE.match(text):
            items.append(("li", None, BULLET_RE.sub("", text)))
        elif items and items[-1][0] in ("p", "li") and 0 <= gap < l["size"] * 0.9 and not _starts_new(text):
            items[-1] = (items[-1][0], None, items[-1][2] + " " + text, False)
        else:
            items.append(("p", None, text, False))
        prev = l
    return _items_to_text(items)


# --------------------------------------------------------------------------
# any uploaded file -> text
# --------------------------------------------------------------------------
def file_to_text(filename, raw):
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext == "docx":
        return docx_to_text(raw)
    if ext == "pdf":
        return pdf_to_text(raw)
    if ext in ("txt", "md", "text", "markdown"):
        for enc in ("utf-8-sig", "utf-16", "cp1252"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", "replace")
    if ext == "doc":
        raise ValueError("Old .doc files can't be read. In Word use File → Save As → Word Document (.docx).")
    raise ValueError("Upload a Word (.docx), PDF, or text (.txt / .md) file.")


# --------------------------------------------------------------------------
# sections -> Word (.docx), so the SOP can be edited in Word and uploaded back
# --------------------------------------------------------------------------
_STYLES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Mangal"/><w:sz w:val="22"/></w:rPr></w:rPrDefault>
<w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="276" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>
<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:pPr><w:spacing w:after="240"/></w:pPr><w:rPr><w:b/><w:color w:val="3B1F52"/><w:sz w:val="48"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:pPr><w:keepNext/><w:pageBreakBefore/><w:spacing w:before="240" w:after="120"/><w:outlineLvl w:val="0"/></w:pPr><w:rPr><w:b/><w:color w:val="EE6A1F"/><w:sz w:val="36"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="200" w:after="80"/><w:outlineLvl w:val="1"/></w:pPr><w:rPr><w:b/><w:color w:val="3B1F52"/><w:sz w:val="28"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Instructions"><w:name w:val="Instructions"/><w:basedOn w:val="Normal"/><w:pPr><w:shd w:val="clear" w:color="auto" w:fill="F2ECF7"/></w:pPr><w:rPr><w:color w:val="5A3278"/><w:sz w:val="20"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Meta"><w:name w:val="Meta"/><w:basedOn w:val="Normal"/><w:pPr><w:spacing w:after="40"/></w:pPr><w:rPr><w:i/><w:color w:val="7A6A86"/><w:sz w:val="20"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Tip"><w:name w:val="Tip"/><w:basedOn w:val="Normal"/><w:pPr><w:shd w:val="clear" w:color="auto" w:fill="FFF0E4"/><w:ind w:left="240" w:right="240"/></w:pPr><w:rPr><w:b/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Bullet"><w:name w:val="Bullet"/><w:basedOn w:val="Normal"/><w:pPr><w:spacing w:after="60"/><w:ind w:left="360" w:hanging="240"/></w:pPr></w:style>
<w:style w:type="table" w:styleId="Grid"><w:name w:val="SOP Grid"/><w:tblPr><w:tblBorders><w:top w:val="single" w:sz="4" w:color="CCCCCC"/><w:left w:val="single" w:sz="4" w:color="CCCCCC"/><w:bottom w:val="single" w:sz="4" w:color="CCCCCC"/><w:right w:val="single" w:sz="4" w:color="CCCCCC"/><w:insideH w:val="single" w:sz="4" w:color="CCCCCC"/><w:insideV w:val="single" w:sz="4" w:color="CCCCCC"/></w:tblBorders></w:tblPr></w:style>
</w:styles>"""
_CT = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>"""
_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""
_DOC_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"""


def _run(text, bold=False):
    rpr = "<w:rPr><w:b/></w:rPr>" if bold else ""
    return f'<w:r>{rpr}<w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def _p(text="", style=None, runs=None):
    ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f"<w:p>{ppr}{runs if runs is not None else _run(text)}</w:p>"


def export_docx(sections, heading="Divyanubhuti Calling SOP"):
    from training import _SPEAKER_RE, _DO_RE   # same rules as the section editor
    body = [_p(heading, "Title"),
            _p("Edit this file in Word and upload it back in the CRM (Calling SOP → Edit SOP → Change the entire SOP). "
               "Keep each section as “Heading 1”, sub-parts as “Heading 2”. The grey lines under each section "
               "(Goal / Minutes / Training) are its settings.", "Instructions")]
    for s in sections:
        body.append(_p(s["title"], "Heading1"))
        if s.get("goal"):
            body.append(_p(f"Goal: {s['goal']}", "Meta"))
        body.append(_p(f"Minutes: {s.get('minutes') or 5}", "Meta"))
        body.append(_p(f"Training: {'yes' if s.get('in_training') else 'no'}", "Meta"))
        if s.get("hidden"):
            body.append(_p("Hidden: yes", "Meta"))
        table = []

        def flush_table():
            if not table:
                return
            rows = "".join("<w:tr>" + "".join(
                f'<w:tc><w:tcPr><w:tcW w:w="0" w:type="auto"/></w:tcPr>{_p(runs=_run(c, bold=(i == 0)))}</w:tc>'
                for c in row) + "</w:tr>" for i, row in enumerate(table))
            body.append(f'<w:tbl><w:tblPr><w:tblStyle w:val="Grid"/><w:tblW w:w="5000" w:type="pct"/></w:tblPr>{rows}</w:tbl>')
            body.append(_p(""))
            table.clear()

        for line in (s.get("body") or "").split("\n"):
            t = line.strip()
            if t.startswith("|"):
                cells = [c.strip() for c in re.sub(r"^\||\|$", "", t).split("|")]
                if not all(set(c) <= set("-: ") for c in cells):
                    table.append(cells)
                continue
            flush_table()
            if not t:
                continue
            if t.startswith("#"):
                body.append(_p(t.lstrip("#").strip(), "Heading2"))
            elif t[:2] in ("- ", "* ", "• "):
                body.append(_p("• " + t[2:].strip(), "Bullet"))
            elif t.startswith(">"):
                body.append(_p(runs=_run("> ", True) + _run(t.lstrip("> ").strip()), style="Tip"))
            elif _SPEAKER_RE.match(t) or _DO_RE.match(t):
                label, rest = t.split(":", 1)
                body.append(_p(runs=_run(label + ":", True) + _run(rest)))
            else:
                body.append(_p(t))
        flush_table()
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
           + "".join(body) +
           '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134" '
           'w:header="708" w:footer="708" w:gutter="0"/></w:sectPr></w:body></w:document>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CT)
        z.writestr("_rels/.rels", _RELS)
        z.writestr("word/_rels/document.xml.rels", _DOC_RELS)
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", _STYLES)
    return buf.getvalue()
