"""Google Sheets / online Excel: connect a sheet by its link, import new rows as leads (or Super Admin tasks), keep syncing.

How it works
- Google Sheets must be shared as "Anyone with the link - Viewer" (or "File - Share - Publish to web").
  No Google login or API key is needed: the CRM downloads each tab as CSV.
- Excel files work when they are online: OneDrive / SharePoint ("Anyone with the link can view") or an .xlsx in
  Google Drive. Every worksheet is a tab. A file kept only on someone's computer cannot sync.
- Only these Google / Microsoft addresses are fetched (redirects elsewhere are refused).
- Each row is imported once. Leads are matched on phone number, so a lead already in the CRM is never doubled;
  editing a row in the sheet later does not change the CRM.
- Every tab can become its own lead list ("Sheet name · Tab name"), with its own caller if wanted.
- Auto-sync: a background clock in the server checks every minute. "Every day" sheets sync once a day at the
  time chosen (default 09:00), even when nobody is using the CRM. Admins get a pop-up with what was added.
"""
import base64
import csv
import hashlib
import io
import json
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import html as _html
from datetime import datetime, timedelta

from flask import abort, flash, redirect, render_template, request, url_for

core = None
TARGETS = {"leads": "Leads (Business development)", "tasks": "My tasks (Super Admin)"}
EVERY = {0: "Manual only", 15: "Every 15 minutes", 60: "Every hour", 360: "Every 6 hours", 1440: "Every day"}
DAILY = 1440
DEFAULT_AT = "09:00"
MAX_BYTES = 5 * 1024 * 1024
MAX_XLSX = 15 * 1024 * 1024
_last_check = [0.0]
_sched = {"started": False}
SCHEDULER_ON = os.environ.get("CRM_SHEET_SCHEDULER", "1") != "0"
LINK_HELP = ("Paste a Google Sheets link (https://docs.google.com/spreadsheets/…) or an online Excel link "
             "from OneDrive, SharePoint or Google Drive.")
# hosts an Excel download may come from or be redirected to
DL_DOMAINS = ("sharepoint.com", "onedrive.live.com", "1drv.ms", "1drv.com", "onedrive.com", "livefilestore.com",
              "drive.google.com", "drive.usercontent.google.com", "googleusercontent.com", "docs.google.com")

SCHEMA = """
CREATE TABLE IF NOT EXISTS sheet_sources (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    url         TEXT NOT NULL,
    target      TEXT NOT NULL DEFAULT 'leads',
    batch       TEXT,
    allot       TEXT NOT NULL DEFAULT 'none',
    every_min   INTEGER NOT NULL DEFAULT 60,
    active      INTEGER NOT NULL DEFAULT 1,
    last_sync   TEXT,
    last_status TEXT,
    last_added  INTEGER NOT NULL DEFAULT 0,
    total_added INTEGER NOT NULL DEFAULT 0,
    created_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sheet_rows (
    source_id INTEGER NOT NULL REFERENCES sheet_sources(id) ON DELETE CASCADE,
    row_key   TEXT NOT NULL,
    PRIMARY KEY (source_id, row_key)
);
CREATE TABLE IF NOT EXISTS sheet_sync_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER NOT NULL REFERENCES sheet_sources(id) ON DELETE CASCADE,
    at        TEXT NOT NULL,
    auto      INTEGER NOT NULL DEFAULT 0,
    added     INTEGER NOT NULL DEFAULT 0,
    status    TEXT,
    detail    TEXT
);
CREATE INDEX IF NOT EXISTS idx_sheet_sync_log_at ON sheet_sync_log(at);
"""


def csv_url(url):
    """Turn any Google Sheets link into its CSV download link, or raise ValueError."""
    url = (url or "").strip()
    m = re.match(r"^https://docs\.google\.com/spreadsheets/d/e/([A-Za-z0-9_-]+)/pub(?:html)?(?:\?(.*))?$", url)
    if m:     # "Publish to web" link
        gid = re.search(r"gid=(\d+)", m.group(2) or "")
        return f"https://docs.google.com/spreadsheets/d/e/{m.group(1)}/pub?output=csv" + (f"&gid={gid.group(1)}" if gid else "")
    m = re.match(r"^https://docs\.google\.com/spreadsheets/d/([A-Za-z0-9_-]{20,})(/.*)?$", url.split("#")[0].split("?")[0] if "/d/e/" not in url else "")
    if m:
        gid = re.search(r"[#&?]gid=(\d+)", url)
        return f"https://docs.google.com/spreadsheets/d/{m.group(1)}/export?format=csv" + (f"&gid={gid.group(1)}" if gid else "")
    raise ValueError("Paste a Google Sheets link (it starts with https://docs.google.com/spreadsheets/).")


def _sheet_id(url):
    """('pub', id) for a "Publish to web" link, ('doc', id) for a normal link; ValueError otherwise."""
    url = (url or "").strip()
    m = re.match(r"^https://docs\.google\.com/spreadsheets/d/e/([A-Za-z0-9_-]+)/", url)
    if m:
        return "pub", m.group(1)
    m = re.match(r"^https://docs\.google\.com/spreadsheets/d/([A-Za-z0-9_-]{20,})", url)
    if m:
        return "doc", m.group(1)
    raise ValueError("Paste a Google Sheets link (it starts with https://docs.google.com/spreadsheets/).")


def tab_csv_url(url, gid):
    kind, sid = _sheet_id(url)
    if kind == "pub":
        return f"https://docs.google.com/spreadsheets/d/e/{sid}/pub?output=csv&gid={int(gid)}"
    return f"https://docs.google.com/spreadsheets/d/{sid}/export?format=csv&gid={int(gid)}"


def url_gid(url):
    m = re.search(r"[#&?]gid=(\d+)", url or "")
    return m.group(1) if m else None


def _unjs(text):
    """Undo JavaScript string escapes (\\x27, \\u0026 ...) without breaking Hindi or other UTF-8 text."""
    def one(m):
        if m.group(1):
            return chr(int(m.group(1), 16))
        if m.group(2):
            return chr(int(m.group(2), 16))
        return m.group(3)
    return re.sub(r"\\x([0-9a-fA-F]{2})|\\u([0-9a-fA-F]{4})|\\(.)", one, text)


def list_tabs(url):
    """The sheet's tabs as [{'gid': '0', 'name': 'Sheet1'}, ...]. Empty list if Google does not say."""
    kind, sid = _sheet_id(url)
    page = (f"https://docs.google.com/spreadsheets/d/e/{sid}/pubhtml" if kind == "pub"
            else f"https://docs.google.com/spreadsheets/d/{sid}/htmlview")
    req = urllib.request.Request(page, headers={"User-Agent": "Mozilla/5.0 (DivyanubhutiCRM)"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            final = r.geturl()
            body = r.read(8 * 1024 * 1024).decode("utf-8", errors="replace")
    except Exception as e:
        raise ValueError("Could not open the sheet. Share it as “Anyone with the link: Viewer” and try again.") from e
    if "accounts.google.com" in final:
        raise ValueError("The sheet is private. In Google Sheets: Share → General access → “Anyone with the link” → Viewer.")
    t = re.search(r"<title>(.*?)</title>", body, re.S | re.I)
    if t:
        title = re.sub(r"\s*-\s*Google (Sheets|Drive|Docs)\s*$", "", _html.unescape(t.group(1)).strip())
        if title and title.lower() not in ("google sheets", "google drive", "sign in"):
            _titles[url] = title[:80]
    tabs, seen = [], set()
    for name, gid in re.findall(r'\{name:\s*"((?:[^"\\]|\\.)*)",\s*pageUrl:\s*"(?:[^"\\]|\\.)*",\s*gid:\s*"(\d+)"', body):
        if gid not in seen:
            seen.add(gid)
            tabs.append(dict(gid=gid, name=_unjs(name)[:100]))
    if not tabs:   # "Publish to web" page
        for gid, name in re.findall(r'id="sheet-button-(\d+)"[^>]*>\s*<a[^>]*>([^<]+)</a>', body):
            if gid not in seen:
                seen.add(gid)
                tabs.append(dict(gid=gid, name=_html.unescape(name).strip()[:100]))
    return tabs[:60]


def fetch_csv(csv_link):
    """All rows of one tab, blank rows kept, so list index + 1 is the row number in the sheet."""
    req = urllib.request.Request(csv_link, headers={"User-Agent": "DivyanubhutiCRM/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            final = r.geturl()
            body = r.read(MAX_BYTES + 1)
    except Exception as e:
        raise ValueError("Could not open the sheet. Share it as “Anyone with the link: Viewer” and try again.") from e
    if len(body) > MAX_BYTES:
        raise ValueError("The sheet is too big (over 5 MB). Split it into smaller sheets.")
    if "accounts.google.com" in final or body[:200].lstrip().lower().startswith(b"<!doctype html") or b"<html" in body[:300].lower():
        raise ValueError("The sheet is private. In Google Sheets: Share → General access → “Anyone with the link” → Viewer.")
    text = body.decode("utf-8-sig", errors="replace")
    return [[c.strip() for c in row] for row in csv.reader(io.StringIO(text))]


def fetch_rows(url):
    rows = fetch_csv(csv_url(url))
    return [r for r in rows if any(c for c in r)]


# --------------------------------------------------------------------------
# online Excel (OneDrive / SharePoint / .xlsx in Google Drive)
# --------------------------------------------------------------------------
def _host_ok(url):
    p = urllib.parse.urlsplit(url)
    host = (p.hostname or "").lower()
    return p.scheme == "https" and any(host == d or host.endswith("." + d) for d in DL_DOMAINS)


def _drive_file_id(url):
    m = re.search(r"/(?:file/)?d/([A-Za-z0-9_-]{20,})", urllib.parse.urlsplit(url).path)
    if not m:
        m = re.search(r"[?&]id=([A-Za-z0-9_-]{20,})", url)
    return m.group(1) if m else None


def link_kind(url):
    """'google' (a Google Sheet) or 'excel' (an .xlsx file online). ValueError for anything else."""
    url = (url or "").strip()
    p = urllib.parse.urlsplit(url)
    host = (p.hostname or "").lower()
    if p.scheme != "https" or not host:
        raise ValueError(LINK_HELP)
    if host == "docs.google.com" and p.path.startswith("/spreadsheets/"):
        if "rtpof=true" in (p.query or "") and _drive_file_id(url):     # an .xlsx opened in Google Sheets
            return "excel"
        _sheet_id(url)
        return "google"
    if host == "drive.google.com" and _drive_file_id(url):
        return "excel"
    if host in ("1drv.ms", "onedrive.live.com") or host.endswith(".sharepoint.com"):
        return "excel"
    raise ValueError(LINK_HELP)


def _excel_download_urls(url):
    p = urllib.parse.urlsplit(url)
    host = (p.hostname or "").lower()
    if host in ("docs.google.com", "drive.google.com"):
        return [f"https://drive.google.com/uc?export=download&id={_drive_file_id(url)}"]
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True) if k.lower() != "download"]
    with_dl = urllib.parse.urlunsplit((p.scheme, p.netloc, p.path, urllib.parse.urlencode(q + [("download", "1")]), ""))
    if host.endswith(".sharepoint.com"):
        return [with_dl]
    share = base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
    out = [f"https://api.onedrive.com/v1.0/shares/u!{share}/root/content", with_dl]
    qd = dict(q)
    if host == "onedrive.live.com" and (qd.get("resid") or qd.get("id")):
        out.insert(0, "https://onedrive.live.com/download?" + urllib.parse.urlencode(
            {k: v for k, v in (("resid", qd.get("resid") or qd.get("id")), ("authkey", qd.get("authkey"))) if v}))
    return out


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _host_ok(newurl):
            raise urllib.error.HTTPError(newurl, code, "redirect outside Google / Microsoft refused", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_SafeRedirect)
_wb_cache = {}
_titles = {}       # sheet link -> the file's own name, read while listing its tabs


def sheet_title(url):
    return _titles.get(url, "")


def fetch_workbook(url):
    """Download an online .xlsx and return [(worksheet name, rows)], blank rows kept. Cached for 2 minutes."""
    hit = _wb_cache.get(url)
    if hit and time.time() - hit[0] < 120:
        return hit[1]
    body, last_err = None, None
    for dl in _excel_download_urls(url):
        try:
            req = urllib.request.Request(dl, headers={"User-Agent": "Mozilla/5.0 (DivyanubhutiCRM)"})
            with _opener.open(req, timeout=40) as r:
                data = r.read(MAX_XLSX + 1)
        except Exception as e:      # try the next way of downloading
            last_err = e
            continue
        if len(data) > MAX_XLSX:
            raise ValueError("The Excel file is too big (over 15 MB). Split it into smaller files.")
        if data[:2] == b"PK":
            body = data
            break
    if body is None:
        core.log.info("excel download failed for %s: %s", url[:80], last_err)
        raise ValueError("Could not download the Excel file. Share it as “Anyone with the link can view” "
                         "(OneDrive / SharePoint / Google Drive) and paste that link. Only .xlsx files work.")
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(body), read_only=True, data_only=True)
        book = [(ws.title[:100], [[core._cell(c) for c in row] for row in ws.iter_rows(values_only=True)])
                for ws in wb.worksheets]
    except Exception as e:
        raise ValueError("That file could not be opened as an Excel (.xlsx) file.") from e
    _wb_cache.clear()
    _wb_cache[url] = (time.time(), book)
    return book


def get_tabs(url):
    """Tabs of a Google Sheet or worksheets of an Excel file: [{'gid': .., 'name': ..}]."""
    if link_kind(url) == "excel":
        return [dict(gid=str(i), name=name) for i, (name, _rows) in enumerate(fetch_workbook(url))]
    return list_tabs(url)


def read_tab(url, tab):
    """All rows of one tab (None = the tab in the link / the first worksheet)."""
    if link_kind(url) == "excel":
        book = fetch_workbook(url)
        if not book:
            return []
        if tab:
            for name, rows in book:
                if name == tab["name"]:
                    return rows
            i = core.to_int(tab.get("gid"), -1)
            if 0 <= i < len(book):
                return book[i][1]
            raise ValueError(f"The worksheet “{tab['name']}” is no longer in the file.")
        return book[0][1]
    return fetch_csv(tab_csv_url(url, tab["gid"]) if tab else csv_url(url))


def link_label(url):
    try:
        return "Excel file" if link_kind(url) == "excel" else "Google Sheet"
    except ValueError:
        return "Sheet"


# --------------------------------------------------------------------------
# which tabs / rows / columns
# --------------------------------------------------------------------------
def col_index(letters):
    """'A' -> 0, 'AB' -> 27; None for blank or bad."""
    letters = (letters or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{1,2}", letters):
        return None
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def col_letter(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def settings_of(src):
    """Settings of a saved sheet with defaults for sheets connected before these options existed."""
    keys = src.keys() if hasattr(src, "keys") else src
    get = lambda k, d: (src[k] if k in keys and src[k] is not None else d)
    try:
        tabs = json.loads(get("tabs", "") or "[]")
    except ValueError:
        tabs = []
    return dict(tabs=tabs, header_row=int(get("header_row", -1)), first_row=int(get("first_row", 0)),
                last_row=int(get("last_row", 0)), col_from=get("col_from", "") or "", col_to=get("col_to", "") or "",
                split=bool(get("split_tabs", 0)), sync_at=get("sync_at", "") or DEFAULT_AT)


def auto_header_row(rows):
    """Row number (1-based) of the heading row among the first 15 filled rows, or 0 if none looks like headings.
    Skips title rows such as “December leads” above the real headings."""
    filled = 0
    for i, r in enumerate(rows, start=1):
        if not any(c for c in r):
            continue
        filled += 1
        if filled > 15:
            break
        m = core._map_headers(r)
        if ("phone" in m or len(m) >= 2) and not any(core._is_phone(c) for c in r):
            return i
    return 0


def select_rows(rows, st):
    """Apply header row / first row / last row / columns. Returns (header or None, data rows without blanks).
    header_row: -1 = find it automatically, 0 = no heading row, n = row n."""
    c0 = col_index(st["col_from"]) or 0
    c1 = col_index(st["col_to"])
    cut = lambda r: r[c0:(c1 + 1) if c1 is not None else None]
    h = st["header_row"]
    if h == -1:
        h = auto_header_row([cut(r) for r in rows])
        if not h:
            return "auto", [cut(r) for r in rows if any(c for c in r)]
    header = cut(rows[h - 1]) if 0 < h <= len(rows) else None
    first = max(st["first_row"] or (h + 1 if h > 0 else 1), h + 1 if h > 0 else 1)
    last = st["last_row"] or len(rows)
    data = [cut(r) for r in rows[first - 1:last]]
    return header, [r for r in data if any(c for c in r)]


def select_numbered(rows, st):
    """Like select_rows but keeps sheet row numbers. Returns (header or None, header row no., [(row no., row)])."""
    c0 = col_index(st["col_from"]) or 0
    c1 = col_index(st["col_to"])
    cut = lambda r: r[c0:(c1 + 1) if c1 is not None else None]
    h = st["header_row"]
    if h == -1:
        h = auto_header_row([cut(r) for r in rows])
    header = cut(rows[h - 1]) if 0 < h <= len(rows) else None
    first = max(st["first_row"] or (h + 1 if h > 0 else 1), h + 1 if h > 0 else 1)
    last = st["last_row"] or len(rows)
    data = [(n, cut(r)) for n, r in enumerate(rows[first - 1:last], start=first)]
    return header, (h if header else 0), [(n, r) for n, r in data if any(c for c in r)]


NOTES, SKIP = "+notes", "-"
# Facebook / Instagram lead-ad sheets: technical columns left out by default (they can still be switched on)
TECH_HEADS = {"id", "ad_id", "adset_id", "campaign_id", "form_id", "is_organic", "lead_status", "inbox_url",
              "retailer_item_id", "vehicle_id", "home_listing_id", "partner_name", "is_qualified", "is_quality",
              "platform"}      # platform (fb / ig) becomes the lead's source instead
PLATFORMS = {"fb": "Facebook", "facebook": "Facebook", "ig": "Instagram", "instagram": "Instagram",
             "an": "Facebook", "msg": "Facebook", "wa": "WhatsApp", "whatsapp": "WhatsApp"}


def pretty(text):
    """what_is_your_budget? -> What is your budget?   10-15_lakh -> 10-15 lakh"""
    t = (text or "").strip()
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})(:\d{2})?(\.\d+)?([+-]\d{2}:?\d{2}|Z)?", t)
    if m:                                  # 2026-12-10T10:22:33+05:30 -> 2026-12-10 10:22
        return f"{m.group(1)} {m.group(2)}"
    if "_" in t and " " not in t:
        t = t.replace("_", " ").strip()
        t = t[:1].upper() + t[1:]
    return t


def head_key(h, i):
    """How a column is remembered: its heading text, or its letter when there is no heading."""
    return (h or "").strip().lower()[:60] or f"#{col_letter(i)}"


_DATEY = re.compile(r"\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}")
_PLACEY = re.compile(r"[^\W\d_][^\d@_|\\]{1,80}", re.U)


def tab_mapping(header, data, tabmap=None):
    """Which column is which. Returns (mapping {field: col}, extras [(col, label)], choices per column).
    tabmap {head_key: field | NOTES | SKIP} holds what the admin chose; other columns are matched automatically.
    Columns that match no CRM field but have a heading are kept as they are, in the lead's notes."""
    hdr = list(header or [])
    width = max([len(hdr)] + [len(r) for r in data[:400]])
    auto = core._infer_mapping(data, dict(core._map_headers(hdr)) if hdr else {})
    blank = {}                            # columns with values but no heading: what they look like
    for i in range(width):
        if (hdr[i] if i < len(hdr) else "").strip() or i in auto.values():
            continue
        vals = [r[i].strip() for r in data[:400] if i < len(r) and r[i].strip()]
        if len(vals) < max(1, len(data[:400]) * 0.3):
            continue
        share = lambda test: sum(1 for v in vals if test(v)) / len(vals)
        if share(lambda v: bool(_DATEY.match(v))) >= 0.8:
            blank[i] = "date"
        elif "city" not in auto and share(lambda v: bool(_PLACEY.fullmatch(v))) >= 0.8:
            auto["city"] = i              # e.g. Meta forms copied without headings: "Osian, Jodhpur", "Varanasi"
        else:
            blank[i] = "text"
    by_col = {v: f for f, v in auto.items()}
    choices = []
    for i in range(width):
        h = hdr[i] if i < len(hdr) else ""
        ch = (tabmap or {}).get(head_key(h, i))
        if ch not in core.IMPORT_FIELDS and ch not in (NOTES, SKIP):
            ch = by_col.get(i) or (NOTES if i in blank else
                                   SKIP if not h.strip() or h.strip().lower() in TECH_HEADS else NOTES)
        choices.append(ch)
    mapping, extras = {}, []
    for i, ch in enumerate(choices):
        label = (pretty(hdr[i]) if i < len(hdr) and hdr[i].strip() else
                 "Date" if blank.get(i) == "date" else f"Column {col_letter(i)}")
        if ch in core.IMPORT_FIELDS and ch not in mapping:
            mapping[ch] = i
        elif ch != SKIP:
            extras.append((i, label))
            if ch in core.IMPORT_FIELDS:      # the same field chosen twice: the second one goes to notes
                choices[i] = NOTES
    return mapping, extras, choices


KEEP_CAPS = {"NCR", "UT", "PVT", "LTD", "LLP", "HUF", "NRI", "VR", "HQ"}


def _keep_caps(w):
    """Short forms that stay in capitals: two-letter ones (UP, MP, HP, JK …) except Mr / Ms / Dr, and KEEP_CAPS."""
    return w.isupper() and ((len(w) == 2 and w not in ("MR", "MS", "DR", "SH")) or w.strip(".,") in KEEP_CAPS)


def tidy(v):
    """Same format for every lead: single spaces, and names written in capitals or small letters → Title Case
    (short forms such as UP, MP, NCR stay in capitals)."""
    v = unicodedata.normalize("NFKC", v or "").replace("_", " ")     # 𝐻𝒶𝓇𝓈𝒽𝒶𝓁_𝒥𝒶𝒹𝒽𝒶𝓋 → Harshal Jadhav
    v = re.sub(r"\s+", " ", v).strip()
    if v and (v.isupper() or v.islower()) and any(ch.isalpha() for ch in v):
        v = " ".join(w if _keep_caps(w) else (w[:1].upper() + w[1:].lower())
                     if w.isalpha() or "." in w or "-" in w else w for w in v.split(" "))
    return v


def prepare_tab(rows, st, tab, seen=frozenset()):
    """Everything about one tab, exactly as it will be added: header, column choices and the lead records in
    sheet order, each with its sheet row number, key, status and notes (extra columns included)."""
    header, head_no, numbered = select_numbered(rows, st)
    data = [r for _n, r in numbered]
    width = max([len(header or [])] + [len(r) for r in data] + [1])
    data = [r + [""] * (width - len(r)) for r in data][:20000]
    hdr = (list(header) + [""] * (width - len(header))) if header else None
    mapping, extras, choices = tab_mapping(hdr, data, (tab or {}).get("map"))
    recs = core._import_records(dict(rows=([hdr] if hdr else []) + data, has_header=bool(hdr), mapping=mapping)) if data else []
    plat = next((i for i in range(width) if hdr and hdr[i].strip().lower() == "platform"), None)
    for r in recs:
        row = data[r["i"]]
        r["row"] = numbered[r["i"]][0]
        r["key"] = _key(r["phone"]) if r["phone"] else ""
        r["name"], r["city"], r["state"] = tidy(r["name"]), tidy(r["city"]), tidy(r["state"])
        more = "\n".join(f"{h}: {pretty(row[i])}" for i, h in extras if i < len(row) and row[i].strip())
        lt = mapping.get("location_type")
        if lt is not None and r["location_type"] in (None, "", "Other") and lt < len(row) and row[lt].strip():
            if re.search(r"\bother", pretty(row[lt]).lower()):
                r["location_type"] = "Other"     # "other_commercial_space", "other+"
            if not core._is_phone(row[lt]) and pretty(row[lt]).lower() != "other":   # keep the exact answer, e.g. "I don't have a location yet"
                lab = pretty(hdr[lt]) if hdr and hdr[lt].strip() else "Place type"
                more = (f"{lab}: {pretty(row[lt])}\n" + more).strip()
        if not r["source"] and plat is not None and plat < len(row):
            r["source"] = PLATFORMS.get(row[plat].strip().lower(), "")
        r["notes"] = ((r["notes"] or "") + "\n" + more).strip()[:5000] if more else (r["notes"] or "")
        r["more"] = more
        if r["key"] and r["key"] in seen:
            r.update(status="done", reason="Already added from this sheet")
    heads = [(hdr[i] if hdr and hdr[i].strip() else f"Column {col_letter(i)}") for i in range(width)] if data or hdr else []
    examples = [[r[i] for r in data[:3] if i < len(r) and r[i]] for i in range(len(heads))]
    return dict(header=hdr, head_no=head_no, records=recs, mapping=mapping, choices=choices, heads=heads,
                keys=[head_key(hdr[i] if hdr else "", i) for i in range(len(heads))], examples=examples,
                ready=sum(1 for r in recs if r["status"] in ("ok", "warn")))


def tab_links(src_url, st):
    """[(label, csv link)] for every tab this sheet should read (Google Sheets only)."""
    if st["tabs"]:
        return [(t["name"], tab_csv_url(src_url, t["gid"])) for t in st["tabs"]]
    return [("", csv_url(src_url))]


def tab_list_name(src, st, tab):
    """The lead list a tab's leads go into: its own name if set, else “Sheet · Tab” when tabs are split."""
    base = (src["batch"] or src["name"]) if src else ""
    if tab and (tab.get("list") or "").strip():
        return tab["list"].strip()[:80]
    if tab and st["split"] and len(st["tabs"]) > 1:
        return f"{base} · {tab['name']}"[:80]
    return base


def lists_of(src):
    """Lead lists this sheet fills, in tab order."""
    st = settings_of(src)
    out = []
    for t in (st["tabs"] or [None]):
        n = tab_list_name(src, st, t)
        if n and n not in out:
            out.append(n)
    return out


# --------------------------------------------------------------------------
# sync
# --------------------------------------------------------------------------
def _key(*parts):
    return hashlib.sha1("|".join(p or "" for p in parts).lower().encode()).hexdigest()[:20]


def _seen(db, sid):
    return {r[0] for r in db.execute("SELECT row_key FROM sheet_rows WHERE source_id=?", (sid,))}


def _sync_leads(db, src, prep, batch=None, allot=None, tab="", leave_out=()):
    """Add the new leads of one prepared tab, one by one in sheet order. leave_out: keys the admin unticked
    on the check page; they are remembered as done so they are never added later either."""
    if prep["records"] and "phone" not in prep["mapping"]:
        raise ValueError("No phone number column found. Choose the phone column under “Which column is which?”.")
    seen = _seen(db, src["id"])
    team = {m["id"]: m["full_name"] for m in core.team_members("stage1")}
    by_name = {v.lower(): k for k, v in team.items()}
    load = {k: db.execute("SELECT COUNT(*) FROM leads WHERE stage1_owner_id=? AND phase='stage1'", (k,)).fetchone()[0]
            for k in team}
    batch = batch if batch is not None else (src["batch"] or src["name"])
    allot = allot or src["allot"]
    what = link_label(src["url"])
    where = f"{what} “{src['name']}”" + (f", tab “{tab}”" if tab else "")
    ts = core.now_str()
    added = 0
    for r in prep["records"]:          # already in sheet order
        key = r["key"]
        if not key or key in seen:
            continue
        db.execute("INSERT OR IGNORE INTO sheet_rows (source_id, row_key) VALUES (?,?)", (src["id"], key))
        seen.add(key)
        if key in leave_out or r["status"] not in ("ok", "warn") or core.find_duplicate(r["phone"]):
            continue
        owner = None
        if allot == "even" and load:
            owner = min(load, key=lambda k: (load[k], team[k]))
        elif allot == "sheet":
            owner = by_name.get((r["owner"] or "").lower())
        elif allot.isdigit() and int(allot) in team:
            owner = int(allot)
        if owner:
            load[owner] = load.get(owner, 0) + 1
        origin = f"{where} · row {r['row']}"
        cur = db.execute(
            """INSERT INTO leads (name, phone, alt_phone, email, city, state, source, location_type, budget,
                   temperature, notes, batch, origin, stage1_owner_id, allotted_at, created_by, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (r["name"] or f"Lead {r['phone']}", r["phone"], r["alt_phone"], r["email"], r["city"], r["state"],
             r["source"] or what, r["location_type"], r["budget"], r["temperature"], r["notes"],
             batch or None, origin[:300], owner, ts if owner else None, src["created_by"], ts, ts))
        db.execute("INSERT INTO activities (lead_id, user_id, kind, text, created_at) VALUES (?,?,?,?,?)",
                   (cur.lastrowid, src["created_by"], "created",
                    f"Added from {where} (row {r['row']})" + (f" and allotted to {team[owner]}" if owner else ""), ts))
        added += 1
    return added


TASK_COLS = {"title": ("task", "title", "what", "to do", "todo", "work"), "notes": ("notes", "details", "description"),
             "due": ("due", "date", "deadline", "when"), "time": ("time",), "priority": ("priority",),
             "area": ("area", "team", "department")}


def _sync_tasks(db, src, rows):
    head = [c.lower() for c in rows[0]]
    col = {}
    for f, names in TASK_COLS.items():
        for i, h in enumerate(head):
            if f not in col and any(n == h or h.startswith(n) for n in names):
                col[f] = i
    if "title" not in col:
        raise ValueError("No task column found. Name the first row like: Task, Notes, Due date, Time, Priority.")
    seen = _seen(db, src["id"])
    get = lambda row, f: row[col[f]].strip() if f in col and col[f] < len(row) else ""
    added = 0
    for row in rows[1:]:
        title = core.clean(get(row, "title"), 200)
        if not title:
            continue
        due = None
        d, t = get(row, "due"), get(row, "time") or "18:00"
        if d:
            pd = core.parse_date(d)
            if pd:
                try:
                    due = datetime.strptime(f"{pd} {t[:5]}", "%Y-%m-%d %H:%M").strftime("%Y-%m-%d %H:%M:%S")
                except ValueError:
                    due = f"{pd} 18:00:00"
        key = _key(title, due or "")
        if key in seen:
            continue
        db.execute("INSERT OR IGNORE INTO sheet_rows (source_id, row_key) VALUES (?,?)", (src["id"], key))
        seen.add(key)
        pr = get(row, "priority").lower()
        pr = "high" if pr.startswith("h") else ("low" if pr.startswith("l") else "normal")
        ar = get(row, "area").lower()
        area = "ops" if ar.startswith("op") else ("bd" if ar.startswith(("b", "sales")) else ("admin" if ar.startswith("ad") else "general"))
        db.execute("""INSERT INTO admin_tasks (owner_id, title, notes, due_at, priority, area, created_at)
                      VALUES (?,?,?,?,?,?,?)""", (src["created_by"], title, core.clean(get(row, "notes"), 2000), due, pr, area,
                                                  core.now_str()))
        added += 1
    return added


def sync(src_id, auto=False, leave_out=None):
    """Run one sync. Returns (added, message). Safe to call from a background thread inside an app context.
    auto=True marks a scheduled run (used for the once-a-day clock and the admins' pop-up summary).
    leave_out {tab gid: set of row keys} = leads the admin unticked on the check page."""
    db = core.get_db()
    src = db.execute("SELECT * FROM sheet_sources WHERE id=?", (src_id,)).fetchone()
    if src is None:
        return 0, "Not found"
    per_list = {}
    try:
        st = settings_of(src)
        added, notes = 0, []
        for tab in (st["tabs"] or [None]):
            label = tab["name"] if tab else ""
            where = f"Tab “{label}”: " if label else ""
            try:
                raw = read_tab(src["url"], tab)
            except ValueError as e:
                if len(st["tabs"]) <= 1:
                    raise
                notes.append(where + str(e))
                continue
            if src["target"] == "leads":
                try:
                    prep = prepare_tab(raw, st, tab)
                    if not prep["records"]:
                        notes.append(f"{where}no rows in the chosen range")
                        continue
                    lst = tab_list_name(src, st, tab)
                    n = _sync_leads(db, src, prep, batch=lst, allot=(tab or {}).get("allot") or None, tab=label,
                                    leave_out=(leave_out or {}).get((tab or {}).get("gid", ""), ()))
                    if n:
                        per_list[lst] = per_list.get(lst, 0) + n
                    added += n
                except ValueError as e:
                    if len(st["tabs"]) <= 1:
                        raise
                    notes.append(where + str(e))
                continue
            header, data = select_rows(raw, st)
            if header == "auto":
                rows, has_header = data, None
            else:
                rows, has_header = ([header] if header else []) + data, bool(header)
            if not data:
                notes.append(f"{where}no rows in the chosen range")
                continue
            try:
                if has_header is False:
                    raise ValueError("Tasks need a heading row (Task, Notes, Due date …).")
                added += _sync_tasks(db, src, rows)
            except ValueError as e:
                if len(st["tabs"]) <= 1:
                    raise
                notes.append(where + str(e))
        msg = (f"OK · {added} new" if added else "OK · nothing new") + (" · " + "; ".join(notes) if notes else "")
    except ValueError as e:
        added, msg = 0, str(e)
    except Exception:
        core.log.exception("sheet sync failed")
        added, msg = 0, "Something went wrong reading the sheet."
    ts = core.now_str()
    db.execute("""UPDATE sheet_sources SET last_sync=?, last_status=?, last_added=?, total_added=total_added+? WHERE id=?""",
               (ts, msg, added, added, src_id))
    if auto:
        db.execute("UPDATE sheet_sources SET last_auto=? WHERE id=?", (ts, src_id))
    db.execute("INSERT INTO sheet_sync_log (source_id, at, auto, added, status, detail) VALUES (?,?,?,?,?,?)",
               (src_id, ts, 1 if auto else 0, added, msg, json.dumps(per_list, ensure_ascii=False)))
    db.execute("DELETE FROM sheet_sync_log WHERE at < ?", (core.fmt(core.now() - timedelta(days=60)),))
    db.commit()
    return added, msg


def due_sources(db):
    """Ids of sheets whose automatic sync is due now."""
    now = core.now()
    today, hm = now.strftime("%Y-%m-%d"), now.strftime("%H:%M")
    due = []
    for s in db.execute("SELECT id, every_min, last_sync, last_auto, sync_at FROM sheet_sources WHERE active=1 AND every_min>0"):
        if s["every_min"] == DAILY:
            if hm >= (s["sync_at"] or DEFAULT_AT) and (s["last_auto"] or "")[:10] < today:
                due.append(s["id"])
            continue
        try:
            last = datetime.strptime(s["last_sync"][:16], "%Y-%m-%d %H:%M") if s["last_sync"] else None
        except ValueError:
            last = None
        if last is None or (now - last).total_seconds() >= s["every_min"] * 60:
            due.append(s["id"])
    return due


def run_due():
    """Sync every sheet that is due (inside an app context). One process at a time, thanks to a lock file."""
    db = core.get_db()
    if not due_sources(db):
        return 0
    lock = os.path.join(core.DATA_DIR, ".sheet-sync.lock")
    if not core.ops.acquire_lock(lock, stale_seconds=1800):
        return 0
    try:
        ids = due_sources(db)          # again, now that we hold the lock: another worker may have just done them
        for sid in ids:
            sync(sid, auto=True)
        return len(ids)
    finally:
        core.ops.release_lock(lock)


def _clock():
    """Background clock: checks once a minute, so daily syncs happen on time even when nobody uses the CRM."""
    while True:
        try:
            with core.app.app_context():
                run_due()
        except Exception:
            core.log.exception("sheet clock failed")
        time.sleep(60)


def maybe_auto_sync():
    """Called on requests. Starts the background clock once per server process (Render's health checks keep
    requests coming, so it always starts). Without the clock, checks at most every 2 minutes in a thread."""
    if SCHEDULER_ON:
        if not _sched["started"]:
            _sched["started"] = True
            threading.Thread(target=_clock, name="sheet-clock", daemon=True).start()
        return
    if time.time() - _last_check[0] < 120:
        return
    _last_check[0] = time.time()
    if not due_sources(core.get_db()):
        return

    def run():
        with core.app.app_context():
            run_due()
    threading.Thread(target=run, daemon=True).start()


# --------------------------------------------------------------------------
# setup page: choose tabs, heading row, rows and columns, with a preview
# --------------------------------------------------------------------------
PREVIEW_ROWS = 12


def ampm(hm):
    """'09:00' -> '9:00 am', '18:30' -> '6:30 pm'."""
    try:
        h, m = (int(x) for x in (hm or DEFAULT_AT).split(":"))
    except ValueError:
        return hm or ""
    return f"{(h % 12) or 12}:{m:02d} {'am' if h < 12 else 'pm'}"


def _ok_allot(v, blank_ok=False):
    v = (v or "").strip()
    if blank_ok and not v:
        return ""
    return v if v in ("none", "even", "sheet") or v.isdigit() else ("" if blank_ok else "none")


def _ok_time(v):
    v = (v or "").strip()[:5]
    return v if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v) else DEFAULT_AT


def _form_settings(f, tabs_found, old_tabs=()):
    by_gid = {t["gid"]: t for t in tabs_found}
    before = {t["gid"]: t for t in old_tabs}
    picked = []
    for g in f.getlist("tab"):
        if g in by_gid:
            t = dict(gid=g, name=by_gid[g]["name"])
            if f.get(f"cols_{g}"):            # “Which column is which?” for this tab was on the page
                m = {}
                for i in range(min(core.to_int(f.get(f"cols_{g}")), 200)):
                    k, ch = (f.get(f"key_{g}_{i}") or "")[:60], f.get(f"map_{g}_{i}") or ""
                    if k and (ch in core.IMPORT_FIELDS or ch in (NOTES, SKIP)):
                        m[k] = ch
                if m:
                    t["map"] = m
            elif before.get(g, {}).get("map"):
                t["map"] = before[g]["map"]
            lst = core.clean(f.get(f"list_{g}"), 80)
            al = _ok_allot(f.get(f"allot_{g}"), blank_ok=True)
            if lst:
                t["list"] = lst
            if al:
                t["allot"] = al
            picked.append(t)
    hr = core.to_int(f.get("header_row"), 1)
    st = dict(tabs=picked, header_row=hr if -1 <= hr <= 100000 else 1,
              first_row=max(core.to_int(f.get("first_row")), 0), last_row=max(core.to_int(f.get("last_row")), 0),
              col_from=(f.get("col_from") or "").strip().upper()[:2], col_to=(f.get("col_to") or "").strip().upper()[:2],
              split=f.get("split") == "1", sync_at=_ok_time(f.get("sync_at")))
    for k in ("col_from", "col_to"):
        if st[k] and col_index(st[k]) is None:
            st[k] = ""
    return st


def _problems(st):
    out = []
    if st["last_row"] and st["last_row"] < max(st["first_row"], 1):
        out.append("The last row is before the first row.")
    if st["header_row"] > 0 and st["first_row"] and st["first_row"] <= st["header_row"]:
        out.append(f"Data starts after the heading row, so it will start at row {st['header_row'] + 1}.")
    a, b = col_index(st["col_from"]), col_index(st["col_to"])
    if a is not None and b is not None and b < a:
        out.append("The last column is before the first column.")
    return out


def _preview(url, st, tabs_found, src=None, info=None):
    """For each chosen tab (or the link's tab): first rows with what will be read marked."""
    tabs = st["tabs"] or ([t for t in tabs_found if t["gid"] == url_gid(url)] or tabs_found[:1])
    fake = dict(batch=(info or {}).get("batch") or "", name=(info or {}).get("name") or "")
    out = []
    for t in tabs[:6]:
        try:
            rows = read_tab(url, t)
        except ValueError as e:
            out.append(dict(name=t["name"], error=str(e)))
            continue
        header, data = select_rows(rows, st)
        width = min(max((len(r) for r in rows[:PREVIEW_ROWS]), default=0), 26)
        c0 = col_index(st["col_from"]) or 0
        c1 = col_index(st["col_to"])
        cut = lambda r: r[c0:(c1 + 1) if c1 is not None else None]
        h = st["header_row"]
        if h == -1:
            h = auto_header_row([cut(r) for r in rows]) or -1
        first = max(st["first_row"] or (h + 1 if h > 0 else 1), h + 1 if h > 0 else 1)
        last = st["last_row"] or len(rows)
        lines = []
        for i, r in enumerate(rows[:PREVIEW_ROWS], start=1):
            kind = ("head" if i == h else "in" if (h == -1 or first <= i <= last) and any(r) else "out")
            lines.append(dict(n=i, kind=kind, cells=[(r[j] if j < len(r) else "")[:40] for j in range(width)]))
        out.append(dict(name=t["name"] if t else "", total=len(rows), count=len(data), lines=lines,
                        list=tab_list_name(fake, st, t) if fake["name"] else "", head_found=h if h > 0 else 0,
                        cols=[dict(letter=col_letter(j), on=(j >= c0 and (c1 is None or j <= c1))) for j in range(width)],
                        more=max(len(rows) - PREVIEW_ROWS, 0)))
    return out


PREVIEW_LEADS = 300


def _lead_preview(url, st, tabs_found, src, info):
    """For the check page: every tab, and for ticked ones the leads exactly as they will be added."""
    seen = _seen(core.get_db(), src["id"]) if src else frozenset()
    fake = dict(batch=info.get("batch") or "", name=info.get("name") or "")
    picked = {t["gid"]: t for t in st["tabs"]}
    out, shown, phones = [], 0, {}
    for t in tabs_found:
        tab = picked.get(t["gid"])
        item = dict(gid=t["gid"], name=t["name"], on=bool(tab), tab=tab or {})
        if tab and shown < 10:
            shown += 1
            try:
                prep = prepare_tab(read_tab(url, tab), st, tab, seen)
            except ValueError as e:
                item["error"] = str(e)
            else:
                recs = prep["records"]
                for r in recs:          # the same person in an earlier ticked tab is added only once
                    if r["status"] in ("ok", "warn") and r["phone"]:
                        if r["phone"] in phones:
                            r.update(status="skip", reason="Also in tab “%s” (row %s): added once" % phones[r["phone"]])
                        else:
                            phones[r["phone"]] = (t["name"], r.get("row"))
                item.update(prep=prep, list=tab_list_name(fake, st, tab), records=recs[:PREVIEW_LEADS],
                            more=max(len(recs) - PREVIEW_LEADS, 0),
                            n=dict(total=len(recs), ok=sum(r["status"] == "ok" for r in recs),
                                   warn=sum(r["status"] == "warn" for r in recs),
                                   done=sum(r["status"] == "done" for r in recs),
                                   skip=sum(r["status"] == "skip" for r in recs)))
        elif tab:
            item["later"] = True
        out.append(item)
    return out


def _leave_out(f, preview):
    """Row keys the admin unticked on the check page, per tab."""
    out = {}
    for item in preview:
        if item.get("records") is not None and f.get(f"shown_{item['gid']}"):
            ticked = set(f.getlist(f"pick_{item['gid']}"))
            out[item["gid"]] = {r["key"] for r in item["records"] if r["status"] in ("ok", "warn") and r["key"] not in ticked}
    return out


def _save_source(src, url, info, st, u, leave_out=None):
    """Insert or update a sheet and run its first sync. Returns (id, sync message)."""
    db = core.get_db()
    vals = (info["name"], url, info["target"], info["batch"] or info["name"], info["allot"], info["every_min"],
            json.dumps(st["tabs"], ensure_ascii=False), st["header_row"], st["first_row"], st["last_row"],
            st["col_from"], st["col_to"], 1 if st["split"] else 0, st["sync_at"])
    if src:
        db.execute("""UPDATE sheet_sources SET name=?, url=?, target=?, batch=?, allot=?, every_min=?, tabs=?,
                      header_row=?, first_row=?, last_row=?, col_from=?, col_to=?, split_tabs=?, sync_at=? WHERE id=?""",
                   vals + (src["id"],))
        new_id = src["id"]
        core.audit("sheet_settings", info["name"])
    else:
        cur = db.execute("""INSERT INTO sheet_sources (name, url, target, batch, allot, every_min, tabs, header_row,
                            first_row, last_row, col_from, col_to, split_tabs, sync_at, created_by, created_at)
                            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", vals + (u["id"], core.now_str()))
        new_id = cur.lastrowid
        core.audit("sheet_connected", f"{info['name']} → {TARGETS[info['target']]}")
    db.commit()
    return new_id, sync(new_id, leave_out=leave_out)[1]


def setup_page():
    u = core.current_user()
    targets = {k: v for k, v in TARGETS.items() if k == "leads" or u["role"] == "admin"}
    db = core.get_db()
    f = request.form if request.method == "POST" else request.args
    action = f.get("action") if request.method == "POST" else ""
    src = None
    sid = core.to_int(f.get("sid"))
    if sid:
        src = db.execute("SELECT * FROM sheet_sources WHERE id=?", (sid,)).fetchone()
        if src is None or src["target"] not in targets:
            abort(404)
    url = (f.get("url") or (src["url"] if src else "")).strip()[:500]
    if action == "choose":        # step 1 "Choose tabs, rows & columns": show the page with the link filled in
        return redirect(url_for("sheet_setup", url=url, name=f.get("name") or None, target=f.get("target") or None,
                                allot=f.get("allot") or None, sync_at=f.get("sync_at") or None))
    try:
        kind = link_kind(url)
        tabs_found = get_tabs(url)
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for("sheets"))
    if not tabs_found:
        if kind == "excel":
            flash("That Excel file has no worksheets.", "error")
            return redirect(url_for("sheets"))
        gid = url_gid(url) or "0"
        tabs_found = [dict(gid=gid, name="The tab in your link")]
    default_name = core.clean(f.get("name"), 80) or sheet_title(url) or link_label(url)
    if action == "quick":         # one click: every tab, headings found automatically, each tab its own list, daily
        info = dict(name=default_name, target=f.get("target") if f.get("target") in targets else "leads",
                    batch="", allot=_ok_allot(f.get("allot")), every_min=DAILY)
        st = dict(tabs=[dict(gid=t["gid"], name=t["name"]) for t in tabs_found], header_row=-1, first_row=0, last_row=0,
                  col_from="", col_to="", split=True, sync_at=_ok_time(f.get("sync_at")))
        new_id, msg = _save_source(None, url, info, st, u)
        n_tabs = len(tabs_found)
        flash(f"Connected “{info['name']}”: {n_tabs} tab{'' if n_tabs == 1 else 's'}"
              + (", each as its own list" if n_tabs > 1 and info["target"] == "leads" else "")
              + f". New rows are added every day at {ampm(st['sync_at'])}. "
              + f"First sync: {msg}.", "ok" if msg.startswith("OK") else "error")
        return redirect(url_for("sheets"))
    if request.method == "POST":
        st = _form_settings(f, tabs_found, settings_of(src)["tabs"] if src else ())
        info = dict(name=core.clean(f.get("name"), 80) or sheet_title(url) or link_label(url),
                    target=f.get("target") if f.get("target") in targets else "leads",
                    batch=core.clean(f.get("batch"), 80), allot=_ok_allot(f.get("allot")),
                    every_min=core.to_int(f.get("every_min"), DAILY))
        if info["every_min"] not in EVERY:
            info["every_min"] = DAILY
        if action == "save":
            if not st["tabs"]:
                flash("Tick at least one tab to read.", "error")
            elif any(p.startswith("The last") for p in _problems(st)):
                flash(" ".join(_problems(st)), "error")
            else:
                leave = _leave_out(f, _lead_preview(url, st, tabs_found, src, info)) if info["target"] == "leads" else {}
                _new_id, msg = _save_source(src, url, info, st, u, leave)
                n_left = sum(len(v) for v in leave.values())
                flash(("Saved. " if src else f"“{info['name']}” connected. ") + f"Sync: {msg}."
                      + (f" {n_left} unticked lead{'' if n_left == 1 else 's'} left out." if n_left else "")
                      + (" Below: every row of the sheet and the lead number it became." if info["target"] == "leads" else ""),
                      "ok" if msg.startswith("OK") else "error")
                return redirect(url_for("sheet_rows", sid=_new_id) if info["target"] == "leads" else url_for("sheets"))
    else:
        if src:
            st = settings_of(src)
            if not st["tabs"]:
                st["tabs"] = [dict(gid=t["gid"], name=t["name"]) for t in tabs_found
                              if t["gid"] == (url_gid(url) or tabs_found[0]["gid"])][:1]
            info = dict(name=src["name"], target=src["target"], batch=src["batch"] or "", allot=src["allot"],
                        every_min=src["every_min"])
        else:
            st = dict(tabs=[dict(gid=t["gid"], name=t["name"]) for t in tabs_found], header_row=-1, first_row=0,
                      last_row=0, col_from="", col_to="", split=True, sync_at=_ok_time(f.get("sync_at")))
            info = dict(name=default_name, target=f.get("target") if f.get("target") in targets else "leads",
                        batch="", allot=_ok_allot(f.get("allot")), every_min=DAILY)
    picked = {t["gid"]: t for t in st["tabs"]}
    leads_view = info["target"] == "leads"
    leads = _lead_preview(url, st, tabs_found, src, info) if leads_view else []
    unticked = _leave_out(f, leads) if request.method == "POST" else {}
    return render_template("sheet_setup.html", src=src, url=url, kind=kind, tabs_found=tabs_found, st=st, info=info,
                           picked=picked, title=sheet_title(url), leads=leads, unticked=unticked,
                           preview=_preview(url, st, tabs_found, src, info) if not leads_view else [],
                           fields=core.IMPORT_FIELDS, NOTES=NOTES, SKIP=SKIP,
                           problems=_problems(st), targets=targets, EVERY=EVERY, DAILY=DAILY,
                           callers=core.team_members("stage1"))


# --------------------------------------------------------------------------
# row check: is every row of the sheet in the CRM? (and which lead number it became)
# --------------------------------------------------------------------------
OUTCOMES = {  # key: (label, chip colour, counts as accounted for)
    "added": ("In the CRM", "green"),
    "dup": ("Was already in the CRM", "plum"),
    "repeat": ("Repeated in the sheet", ""),
    "nophone": ("No phone number", "warn"),
    "bad": ("Phone number not valid", "warn"),
    "empty": ("Empty row (no name or phone)", ""),
    "left": ("Left out (unticked)", ""),
    "new": ("Not added yet: new row", "red"),
}


def _lead_by_phone(db, phone):
    return db.execute("""SELECT id, name, batch, origin, created_at, phase FROM leads WHERE phone=? OR alt_phone=?
                         ORDER BY id LIMIT 1""", (phone, phone)).fetchone()


def row_check(src):
    """Every row in the chosen range of every tab, with what happened to it. Nothing is changed."""
    db = core.get_db()
    st = settings_of(src)
    seen = _seen(db, src["id"])
    prefix = f"{link_label(src['url'])} “{src['name']}”"
    my_lists = set(lists_of(src))         # leads added before the “from” note existed are matched by their list
    out = []
    for tab in (st["tabs"] or [None]):
        item = dict(name=tab["name"] if tab else "Sheet", rows=[], n={k: 0 for k in OUTCOMES}, list=tab_list_name(src, st, tab))
        try:
            raw = read_tab(src["url"], tab)
        except ValueError as e:
            item["error"] = str(e)
            out.append(item)
            continue
        prep = prepare_tab(raw, st, tab)
        _h, head_no, numbered = select_numbered(raw, st)
        item["head_no"] = head_no
        by_row = {r["row"]: r for r in prep["records"]}
        first = {}
        for n, row in numbered:
            r = by_row.get(n)
            if r is None:
                rec = dict(row=n, name="", phone="", outcome="empty", lead=None,
                           note=" · ".join(c for c in row if c.strip())[:80])
            else:
                lead = _lead_by_phone(db, r["phone"]) if r["phone"] else None
                rec = dict(row=n, name=r["name"], phone=r["phone"] or r["raw_phone"], lead=lead, note="")
                if not r["phone"]:
                    rec["outcome"] = "nophone"
                elif r["phone"] in first:
                    rec.update(outcome="repeat", note=f"same phone as row {first[r['phone']]}")
                elif r["status"] == "skip" and not r["reason"].startswith("Already"):
                    rec.update(outcome="bad", note=r["reason"])
                elif lead and ((lead["origin"] or "").startswith(prefix) or (not lead["origin"] and (
                        lead["batch"] in my_lists or (r["key"] in seen and lead["created_at"] >= src["created_at"])))):
                    rec["outcome"] = "added"
                    if tab and lead["origin"] and f"tab “{tab['name']}”" not in lead["origin"]:
                        rec["note"] = "came in from another tab: " + (lead["origin"] or "").replace(prefix, "").strip(" ,·")
                elif lead:
                    rec.update(outcome="dup", note=f"list “{lead['batch']}”" if lead["batch"] else "added by hand")
                elif r["key"] in seen:
                    rec["outcome"] = "left"
                else:
                    rec["outcome"] = "new"
                if r["phone"] and r["phone"] not in first:
                    first[r["phone"]] = n
            item["n"][rec["outcome"]] += 1
            item["rows"].append(rec)
        item["total"] = len(numbered)
        out.append(item)
    return out


def rows_page(sid):
    db = core.get_db()
    src = db.execute("SELECT * FROM sheet_sources WHERE id=? AND target='leads'", (sid,)).fetchone()
    if src is None:
        abort(404)
    tabs = row_check(src)
    if request.args.get("csv"):
        import csv as _csv
        buf = io.StringIO()
        buf.write("\ufeff")
        w = _csv.writer(buf)
        w.writerow(["Tab", "Sheet row", "Name", "Phone", "Result", "Lead no.", "Lead list", "Details"])
        for t in tabs:
            for r in t["rows"]:
                w.writerow([t["name"], r["row"], r["name"], r["phone"], OUTCOMES[r["outcome"]][0],
                            r["lead"]["id"] if r["lead"] else "", r["lead"]["batch"] if r["lead"] else "", r["note"]])
        from flask import Response
        name = re.sub(r"[^A-Za-z0-9 _-]", "", src["name"])[:40] or "sheet"
        return Response(buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="row check - {name}.csv"'})
    total = {k: sum(t["n"][k] for t in tabs if "n" in t) for k in OUTCOMES}
    return render_template("sheet_rows.html", src=src, tabs=tabs, total=total, rows_total=sum(t.get("total", 0) for t in tabs),
                           OUTCOMES=OUTCOMES, only=request.args.get("only", ""))


# --------------------------------------------------------------------------
# page
# --------------------------------------------------------------------------
def page():
    u = core.current_user()
    targets = {k: v for k, v in TARGETS.items() if k == "leads" or u["role"] == "admin"}
    db = core.get_db()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add":
            name = core.clean(request.form.get("name"), 80)
            url = (request.form.get("url") or "").strip()[:500]
            target = request.form.get("target") if request.form.get("target") in targets else "leads"
            every = core.to_int(request.form.get("every_min"))
            every = every if every in EVERY else 60
            allot = request.form.get("allot") or "none"
            if not (allot in ("none", "even", "sheet") or allot.isdigit()):
                allot = "none"
            try:
                link_kind(url)
            except ValueError as e:
                flash(str(e), "error")
                return redirect(url_for("sheets"))
            cur = db.execute("""INSERT INTO sheet_sources (name, url, target, batch, allot, every_min, created_by, created_at)
                                VALUES (?,?,?,?,?,?,?,?)""",
                             (name or "Google Sheet", url, target, core.clean(request.form.get("batch"), 80) or name,
                              allot, every, u["id"], core.now_str()))
            db.commit()
            core.audit("sheet_connected", f"{name} → {TARGETS[target]}")
            added, msg = sync(cur.lastrowid)
            flash(f"Sheet connected. First sync: {msg}.", "ok" if msg.startswith("OK") else "error")
            return redirect(url_for("sheets"))
        sid = core.to_int(request.form.get("sid"))
        src = db.execute("SELECT * FROM sheet_sources WHERE id=?", (sid,)).fetchone()
        if src is None or src["target"] not in targets:
            abort(404)
        if action == "sync":
            added, msg = sync(sid)
            flash(f"{src['name']}: {msg}.", "ok" if msg.startswith("OK") else "error")
        elif action in ("pause", "resume"):
            db.execute("UPDATE sheet_sources SET active=? WHERE id=?", (1 if action == "resume" else 0, sid))
            db.commit()
            flash("Auto-sync paused." if action == "pause" else "Auto-sync is on again.", "ok")
        elif action == "every":
            every = core.to_int(request.form.get("every_min"))
            if every in EVERY:
                at = _ok_time(request.form.get("sync_at") or src["sync_at"])
                db.execute("UPDATE sheet_sources SET every_min=?, sync_at=? WHERE id=?", (every, at, sid))
                db.commit()
                flash(f"Saved: {src['name']} syncs " + (f"every day at {ampm(at)}." if every == DAILY
                                                         else EVERY[every].lower() + "."), "ok")
        elif action == "delete":
            db.execute("DELETE FROM sheet_sources WHERE id=?", (sid,))
            db.commit()
            core.audit("sheet_removed", src["name"])
            flash("Sheet disconnected. Leads and tasks already added stay in the CRM.", "ok")
        return redirect(url_for("sheets"))
    rows = db.execute(f"""SELECT * FROM sheet_sources WHERE target IN ({','.join('?' * len(targets))})
                          ORDER BY active DESC, id DESC""", list(targets)).fetchall()
    counts = dict(db.execute("SELECT batch, COUNT(*) FROM leads WHERE batch IS NOT NULL GROUP BY batch").fetchall())
    lists = {s_["id"]: [(n, counts.get(n, 0)) for n in lists_of(s_)] for s_ in rows if s_["target"] == "leads"}
    log = db.execute(f"""SELECT g.*, s.name FROM sheet_sync_log g JOIN sheet_sources s ON s.id=g.source_id
                         WHERE g.auto=1 AND s.target IN ({','.join('?' * len(targets))})
                         ORDER BY g.id DESC LIMIT 14""", list(targets)).fetchall()
    return render_template("sheets.html", rows=rows, targets=targets, EVERY=EVERY, DAILY=DAILY, lists=lists, log=log,
                           callers=core.team_members("stage1"))


def lead_list_groups(batches):
    """For the Leads page: [(sheet name, [list names])] for lists filled by sheets, then ('', other lists)."""
    db = core.get_db()
    have, used, out = set(batches), set(), []
    for s_ in db.execute("SELECT * FROM sheet_sources WHERE target='leads' ORDER BY name"):
        names = [n for n in lists_of(s_) if n in have and n not in used]
        if names:
            used.update(names)
            out.append((s_["name"], names))
    rest = [b for b in batches if b not in used]
    if rest:
        out.append(("", rest))
    return out


def sheet_alerts(u, links, pop):
    """Pop-up for admins after each automatic sync that added something (last 12 hours)."""
    if u["role"] not in core.SALES_ADMINS:
        return
    since = core.fmt(core.now() - timedelta(hours=12))
    db = core.get_db()
    for g in db.execute("""SELECT g.id, g.added, g.detail, s.name, s.target FROM sheet_sync_log g
                           JOIN sheet_sources s ON s.id=g.source_id
                           WHERE g.auto=1 AND g.added>0 AND g.at>=? ORDER BY g.id DESC LIMIT 5""", (since,)):
        if g["target"] == "tasks" and u["role"] != "admin":
            continue
        try:
            per = json.loads(g["detail"] or "{}")
        except ValueError:
            per = {}
        what = "task" if g["target"] == "tasks" else "lead"
        body = " · ".join(f"{k}: {v}" for k, v in per.items()) or f"{g['added']} new {what}(s)"
        url = url_for("leads", batch=next(iter(per))) if len(per) == 1 else url_for("sheets")
        pop.append(dict(key=f"sh{g['id']}", title=f"📋 {g['name']}: {g['added']} new {what}{'' if g['added'] == 1 else 's'} added",
                        body=body[:160], url=url))


def scope_text(src):
    st = settings_of(src)
    tabs = ", ".join(t["name"] for t in st["tabs"]) if st["tabs"] else "tab in the link"
    h = st["header_row"]
    head = "headings found automatically" if h == -1 else ("no heading row" if h == 0 else f"headings in row {h}")
    first = max(st["first_row"] or (h + 1 if h > 0 else 1), h + 1 if h > 0 else 1)
    rows = f"rows {first}–{st['last_row']}" if st["last_row"] else f"row {first} to the last row"
    cols = ""
    if st["col_from"] or st["col_to"]:
        cols = f" · columns {st['col_from'] or 'A'}–{st['col_to'] or 'end'}"
    split = " · each tab its own list" if st["split"] and len(st["tabs"]) > 1 and src["target"] == "leads" else ""
    return f"{tabs} · {head} · {rows}{cols}{split}"


def register(app_module):
    global core
    core = app_module
    with core.app.app_context():
        db = core.get_db()
        db.executescript(SCHEMA)
        if "origin" not in {r[1] for r in db.execute("PRAGMA table_info(leads)")}:
            db.execute("ALTER TABLE leads ADD COLUMN origin TEXT")     # e.g. Google Sheet “X”, tab “Delhi” · row 4
        have = {r[1] for r in db.execute("PRAGMA table_info(sheet_sources)")}
        for col, ddl in (("tabs", "TEXT"), ("header_row", "INTEGER NOT NULL DEFAULT -1"),
                         ("first_row", "INTEGER NOT NULL DEFAULT 0"), ("last_row", "INTEGER NOT NULL DEFAULT 0"),
                         ("col_from", "TEXT"), ("col_to", "TEXT"), ("split_tabs", "INTEGER NOT NULL DEFAULT 0"),
                         ("sync_at", "TEXT"), ("last_auto", "TEXT")):
            if col not in have:
                db.execute(f"ALTER TABLE sheet_sources ADD COLUMN {col} {ddl}")
        db.commit()
    core.app.add_url_rule("/sheets", "sheets", core.admin_required(page), methods=["GET", "POST"])
    core.app.add_url_rule("/sheets/setup", "sheet_setup", core.admin_required(setup_page), methods=["GET", "POST"])
    core.app.add_url_rule("/sheets/<int:sid>/rows", "sheet_rows", core.admin_required(rows_page))
    core.app.before_request(maybe_auto_sync)
    core.app.jinja_env.globals["sheet_scope"] = scope_text
    core.app.jinja_env.globals["lead_list_groups"] = lead_list_groups
    core.app.jinja_env.filters["ampm"] = ampm
    core.operations.EXTRA_ALERTS.append(sheet_alerts)
    core.AUDIT_LABELS.update({"sheet_connected": "Connected a Google Sheet", "sheet_removed": "Disconnected a Google Sheet",
                             "sheet_settings": "Changed a Google Sheet's tabs / rows"})
