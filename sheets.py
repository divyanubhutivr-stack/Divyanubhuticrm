"""Google Sheets: connect a sheet by its link, import new rows as leads (or Super Admin tasks), and keep syncing.

How it works
- The sheet must be shared as "Anyone with the link - Viewer" (or "File - Share - Publish to web").
  No Google login or API key is needed: the CRM downloads the sheet as CSV.
- Only docs.google.com links are accepted (nothing else on the internet is fetched).
- Each row is imported once. Leads are matched on phone number, so a lead already in the CRM is never doubled;
  editing a row in the sheet later does not change the CRM.
- "Auto-sync" runs in the background every 15 min / 1 h / 6 h / 24 h while the CRM is in use.
"""
import csv
import hashlib
import io
import json
import re
import threading
import time
import urllib.request
import html as _html
from datetime import datetime

from flask import abort, flash, redirect, render_template, request, url_for

core = None
TARGETS = {"leads": "Leads (Business development)", "tasks": "My tasks (Super Admin)"}
EVERY = {0: "Manual only", 15: "Every 15 minutes", 60: "Every hour", 360: "Every 6 hours", 1440: "Once a day"}
MAX_BYTES = 5 * 1024 * 1024
_last_check = [0.0]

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
                last_row=int(get("last_row", 0)), col_from=get("col_from", "") or "", col_to=get("col_to", "") or "")


def select_rows(rows, st):
    """Apply header row / first row / last row / columns. Returns (header or None, data rows without blanks).
    header_row: -1 = find it automatically (old behaviour), 0 = no heading row, n = row n."""
    c0 = col_index(st["col_from"]) or 0
    c1 = col_index(st["col_to"])
    cut = lambda r: r[c0:(c1 + 1) if c1 is not None else None]
    h = st["header_row"]
    if h == -1:
        data = [cut(r) for r in rows if any(c for c in r)]
        return "auto", data
    header = cut(rows[h - 1]) if 0 < h <= len(rows) else None
    first = max(st["first_row"] or (h + 1 if h > 0 else 1), h + 1 if h > 0 else 1)
    last = st["last_row"] or len(rows)
    data = [cut(r) for r in rows[first - 1:last]]
    return header, [r for r in data if any(c for c in r)]


def tab_links(src_url, st):
    """[(label, csv link)] for every tab this sheet should read."""
    if st["tabs"]:
        return [(t["name"], tab_csv_url(src_url, t["gid"])) for t in st["tabs"]]
    return [("", csv_url(src_url))]


# --------------------------------------------------------------------------
# sync
# --------------------------------------------------------------------------
def _key(*parts):
    return hashlib.sha1("|".join(p or "" for p in parts).lower().encode()).hexdigest()[:20]


def _seen(db, sid):
    return {r[0] for r in db.execute("SELECT row_key FROM sheet_rows WHERE source_id=?", (sid,))}


def _sync_leads(db, src, rows, has_header=None):
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows][:20000]
    if has_header is None:
        has_header = bool(core._map_headers(rows[0])) and not any(core._is_phone(c) for c in rows[0])
    mapping = core._map_headers(rows[0]) if has_header else {}
    mapping = core._infer_mapping(rows[1:] if has_header else rows, mapping)
    if "phone" not in mapping:
        raise ValueError("No phone number column found. Add a column called “Phone” or “Mobile”.")
    recs = core._import_records(dict(rows=rows, has_header=has_header, mapping=mapping))
    seen = _seen(db, src["id"])
    team = {m["id"]: m["full_name"] for m in core.team_members("stage1")}
    by_name = {v.lower(): k for k, v in team.items()}
    load = {k: db.execute("SELECT COUNT(*) FROM leads WHERE stage1_owner_id=? AND phase='stage1'", (k,)).fetchone()[0]
            for k in team}
    ts = core.now_str()
    added = 0
    for r in recs:
        key = _key(r["phone"])
        if key in seen:
            continue
        db.execute("INSERT OR IGNORE INTO sheet_rows (source_id, row_key) VALUES (?,?)", (src["id"], key))
        seen.add(key)
        if r["status"] not in ("ok", "warn") or core.find_duplicate(r["phone"]):
            continue
        owner = None
        if src["allot"] == "even" and load:
            owner = min(load, key=lambda k: (load[k], team[k]))
        elif src["allot"] == "sheet":
            owner = by_name.get((r["owner"] or "").lower())
        elif src["allot"].isdigit() and int(src["allot"]) in team:
            owner = int(src["allot"])
        if owner:
            load[owner] = load.get(owner, 0) + 1
        cur = db.execute(
            """INSERT INTO leads (name, phone, alt_phone, email, city, state, source, location_type, budget,
                   temperature, notes, batch, stage1_owner_id, allotted_at, created_by, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (r["name"] or f"Lead {r['phone']}", r["phone"], r["alt_phone"], r["email"], r["city"], r["state"],
             r["source"] or "Google Sheet", r["location_type"], r["budget"], r["temperature"], r["notes"],
             src["batch"] or src["name"], owner, ts if owner else None, src["created_by"], ts, ts))
        db.execute("INSERT INTO activities (lead_id, user_id, kind, text, created_at) VALUES (?,?,?,?,?)",
                   (cur.lastrowid, src["created_by"], "created",
                    f"Added from Google Sheet “{src['name']}”" + (f" and allotted to {team[owner]}" if owner else ""), ts))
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


def sync(src_id):
    """Run one sync. Returns (added, message). Safe to call from a background thread inside an app context."""
    db = core.get_db()
    src = db.execute("SELECT * FROM sheet_sources WHERE id=?", (src_id,)).fetchone()
    if src is None:
        return 0, "Not found"
    try:
        st = settings_of(src)
        added, notes = 0, []
        for label, link in tab_links(src["url"], st):
            header, data = select_rows(fetch_csv(link), st)
            where = f"Tab “{label}”: " if label else ""
            if header == "auto":
                rows, has_header = data, None
            else:
                rows, has_header = ([header] if header else []) + data, bool(header)
            if not data:
                notes.append(f"{where}no rows in the chosen range")
                continue
            try:
                if src["target"] == "leads":
                    added += _sync_leads(db, src, rows, has_header)
                else:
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
    db.execute("""UPDATE sheet_sources SET last_sync=?, last_status=?, last_added=?, total_added=total_added+? WHERE id=?""",
               (core.now_str(), msg, added, added, src_id))
    db.commit()
    return added, msg


def maybe_auto_sync():
    """Called on requests; at most every 2 minutes checks which sheets are due and syncs them in a thread."""
    if time.time() - _last_check[0] < 120:
        return
    _last_check[0] = time.time()
    db = core.get_db()
    due = []
    for s in db.execute("SELECT id, every_min, last_sync FROM sheet_sources WHERE active=1 AND every_min>0"):
        last = datetime.strptime(s["last_sync"], "%Y-%m-%d %H:%M:%S") if s["last_sync"] else None
        if last is None or (core.now().replace(tzinfo=None) - last).total_seconds() >= s["every_min"] * 60:
            due.append(s["id"])
    if not due:
        return
    lock = core.os.path.join(core.DATA_DIR, ".sheet-sync.lock")
    if not core.ops.acquire_lock(lock):
        return

    def run():
        try:
            with core.app.app_context():
                for sid in due:
                    sync(sid)
        finally:
            core.ops.release_lock(lock)
    threading.Thread(target=run, daemon=True).start()


# --------------------------------------------------------------------------
# setup page: choose tabs, heading row, rows and columns, with a preview
# --------------------------------------------------------------------------
PREVIEW_ROWS = 12


def _form_settings(f, tabs_found):
    by_gid = {t["gid"]: t for t in tabs_found}
    picked = [by_gid[g] for g in f.getlist("tab") if g in by_gid]
    hr = core.to_int(f.get("header_row"), 1)
    st = dict(tabs=picked, header_row=hr if -1 <= hr <= 100000 else 1,
              first_row=max(core.to_int(f.get("first_row")), 0), last_row=max(core.to_int(f.get("last_row")), 0),
              col_from=(f.get("col_from") or "").strip().upper()[:2], col_to=(f.get("col_to") or "").strip().upper()[:2])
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


def _preview(url, st, tabs_found):
    """For each chosen tab (or the link's tab): first rows with what will be read marked."""
    tabs = st["tabs"] or ([t for t in tabs_found if t["gid"] == url_gid(url)] or tabs_found[:1])
    out = []
    for t in tabs[:6]:
        try:
            rows = fetch_csv(tab_csv_url(url, t["gid"]) if t else csv_url(url))
        except ValueError as e:
            out.append(dict(name=t["name"], error=str(e)))
            continue
        header, data = select_rows(rows, st)
        width = min(max((len(r) for r in rows[:PREVIEW_ROWS]), default=0), 26)
        c0 = col_index(st["col_from"]) or 0
        c1 = col_index(st["col_to"])
        h = st["header_row"]
        first = max(st["first_row"] or (h + 1 if h > 0 else 1), h + 1 if h > 0 else 1)
        last = st["last_row"] or len(rows)
        lines = []
        for i, r in enumerate(rows[:PREVIEW_ROWS], start=1):
            kind = ("head" if i == h else "in" if (h == -1 or first <= i <= last) and any(r) else "out")
            lines.append(dict(n=i, kind=kind, cells=[(r[j] if j < len(r) else "")[:40] for j in range(width)]))
        out.append(dict(name=t["name"] if t else "", total=len(rows), count=len(data), lines=lines,
                        cols=[dict(letter=col_letter(j), on=(j >= c0 and (c1 is None or j <= c1))) for j in range(width)],
                        more=max(len(rows) - PREVIEW_ROWS, 0)))
    return out


def setup_page():
    u = core.current_user()
    targets = {k: v for k, v in TARGETS.items() if k == "leads" or u["role"] == "admin"}
    db = core.get_db()
    f = request.form if request.method == "POST" else request.args
    src = None
    sid = core.to_int(f.get("sid"))
    if sid:
        src = db.execute("SELECT * FROM sheet_sources WHERE id=?", (sid,)).fetchone()
        if src is None or src["target"] not in targets:
            abort(404)
    url = (f.get("url") or (src["url"] if src else "")).strip()[:500]
    try:
        _sheet_id(url)
        tabs_found = list_tabs(url)
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for("sheets"))
    if not tabs_found:
        gid = url_gid(url) or "0"
        tabs_found = [dict(gid=gid, name="The tab in your link")]
    if request.method == "POST":
        st = _form_settings(f, tabs_found)
        info = dict(name=core.clean(f.get("name"), 80) or "Google Sheet",
                    target=f.get("target") if f.get("target") in targets else "leads",
                    batch=core.clean(f.get("batch"), 80), allot=f.get("allot") or "none",
                    every_min=core.to_int(f.get("every_min"), 60))
        if not (info["allot"] in ("none", "even", "sheet") or info["allot"].isdigit()):
            info["allot"] = "none"
        if info["every_min"] not in EVERY:
            info["every_min"] = 60
        if f.get("action") == "save":
            if not st["tabs"]:
                flash("Tick at least one tab to read.", "error")
            elif any(p.startswith("The last") for p in _problems(st)):
                flash(" ".join(_problems(st)), "error")
            else:
                vals = (info["name"], url, info["target"], info["batch"] or info["name"], info["allot"], info["every_min"],
                        json.dumps(st["tabs"], ensure_ascii=False), st["header_row"], st["first_row"], st["last_row"],
                        st["col_from"], st["col_to"])
                if src:
                    db.execute("""UPDATE sheet_sources SET name=?, url=?, target=?, batch=?, allot=?, every_min=?, tabs=?,
                                  header_row=?, first_row=?, last_row=?, col_from=?, col_to=? WHERE id=?""", vals + (src["id"],))
                    new_id = src["id"]
                    core.audit("sheet_settings", info["name"])
                else:
                    cur = db.execute("""INSERT INTO sheet_sources (name, url, target, batch, allot, every_min, tabs, header_row,
                                        first_row, last_row, col_from, col_to, created_by, created_at)
                                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", vals + (u["id"], core.now_str()))
                    new_id = cur.lastrowid
                    core.audit("sheet_connected", f"{info['name']} → {TARGETS[info['target']]}")
                db.commit()
                added, msg = sync(new_id)
                flash(("Saved. " if src else "Sheet connected. ") + f"Sync: {msg}.", "ok" if msg.startswith("OK") else "error")
                return redirect(url_for("sheets"))
    else:
        if src:
            st = settings_of(src)
            if not st["tabs"]:
                st["tabs"] = [t for t in tabs_found if t["gid"] == (url_gid(url) or tabs_found[0]["gid"])][:1]
            if st["header_row"] == -1:
                st["header_row"] = 1
            info = dict(name=src["name"], target=src["target"], batch=src["batch"] or "", allot=src["allot"],
                        every_min=src["every_min"])
        else:
            gid = url_gid(url)
            st = dict(tabs=[t for t in tabs_found if t["gid"] == gid] or tabs_found[:1], header_row=1, first_row=2,
                      last_row=0, col_from="", col_to="")
            info = dict(name=core.clean(f.get("name"), 80), target=f.get("target") if f.get("target") in targets else "leads",
                        batch="", allot="none", every_min=60)
    return render_template("sheet_setup.html", src=src, url=url, tabs_found=tabs_found, st=st, info=info,
                           picked={t["gid"] for t in st["tabs"]}, preview=_preview(url, st, tabs_found),
                           problems=_problems(st), targets=targets, EVERY=EVERY, callers=core.team_members("stage1"))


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
                csv_url(url)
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
                db.execute("UPDATE sheet_sources SET every_min=? WHERE id=?", (every, sid))
                db.commit()
                flash("Saved.", "ok")
        elif action == "delete":
            db.execute("DELETE FROM sheet_sources WHERE id=?", (sid,))
            db.commit()
            core.audit("sheet_removed", src["name"])
            flash("Sheet disconnected. Leads and tasks already added stay in the CRM.", "ok")
        return redirect(url_for("sheets"))
    rows = db.execute(f"""SELECT * FROM sheet_sources WHERE target IN ({','.join('?' * len(targets))})
                          ORDER BY active DESC, id DESC""", list(targets)).fetchall()
    return render_template("sheets.html", rows=rows, targets=targets, EVERY=EVERY, callers=core.team_members("stage1"))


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
    return f"{tabs} · {head} · {rows}{cols}"


def register(app_module):
    global core
    core = app_module
    with core.app.app_context():
        db = core.get_db()
        db.executescript(SCHEMA)
        have = {r[1] for r in db.execute("PRAGMA table_info(sheet_sources)")}
        for col, ddl in (("tabs", "TEXT"), ("header_row", "INTEGER NOT NULL DEFAULT -1"),
                         ("first_row", "INTEGER NOT NULL DEFAULT 0"), ("last_row", "INTEGER NOT NULL DEFAULT 0"),
                         ("col_from", "TEXT"), ("col_to", "TEXT")):
            if col not in have:
                db.execute(f"ALTER TABLE sheet_sources ADD COLUMN {col} {ddl}")
        db.commit()
    core.app.add_url_rule("/sheets", "sheets", core.admin_required(page), methods=["GET", "POST"])
    core.app.add_url_rule("/sheets/setup", "sheet_setup", core.admin_required(setup_page), methods=["GET", "POST"])
    core.app.before_request(maybe_auto_sync)
    core.app.jinja_env.globals["sheet_scope"] = scope_text
    core.AUDIT_LABELS.update({"sheet_connected": "Connected a Google Sheet", "sheet_removed": "Disconnected a Google Sheet",
                             "sheet_settings": "Changed a Google Sheet's tabs / rows"})
