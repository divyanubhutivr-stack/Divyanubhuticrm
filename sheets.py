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
import re
import threading
import time
import urllib.request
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


def fetch_rows(url):
    req = urllib.request.Request(csv_url(url), headers={"User-Agent": "DivyanubhutiCRM/1.0"})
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
    rows = [[c.strip() for c in row] for row in csv.reader(io.StringIO(text))]
    return [r for r in rows if any(c for c in r)]


# --------------------------------------------------------------------------
# sync
# --------------------------------------------------------------------------
def _key(*parts):
    return hashlib.sha1("|".join(p or "" for p in parts).lower().encode()).hexdigest()[:20]


def _seen(db, sid):
    return {r[0] for r in db.execute("SELECT row_key FROM sheet_rows WHERE source_id=?", (sid,))}


def _sync_leads(db, src, rows):
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows][:20000]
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
        rows = fetch_rows(src["url"])
        if not rows:
            raise ValueError("The sheet is empty.")
        added = _sync_leads(db, src, rows) if src["target"] == "leads" else _sync_tasks(db, src, rows)
        msg = f"OK · {added} new" if added else "OK · nothing new"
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


def register(app_module):
    global core
    core = app_module
    with core.app.app_context():
        db = core.get_db()
        db.executescript(SCHEMA)
        db.commit()
    core.app.add_url_rule("/sheets", "sheets", core.admin_required(page), methods=["GET", "POST"])
    core.app.before_request(maybe_auto_sync)
    core.AUDIT_LABELS.update({"sheet_connected": "Connected a Google Sheet", "sheet_removed": "Disconnected a Google Sheet"})
