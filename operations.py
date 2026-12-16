"""
Divya Anubhuti - Operations workspace
Direct centres, franchise stations and B2B sites: onboarding with KYC hard-lock,
station opening/closing, attendance, closures, daily sales with automatic
revenue-share billing, maker-checker payment approval, expenses & margin,
device inventory, issue tickets, broadcasts, reports and month-end export.

5-level access (users.role):
  1 staff       - Station staff        : own station only
  2 franchise   - Franchise owner      : own stations (1..n)
  3 supervisor  - Divya Anubhuti supervisor : stations in the states of their zone
  4 central     - Central team / management : pan-India
  5 admin       - Super Admin (the CRM's Admin) : everything + settings + month-end export

Plugged into app.py with operations.register(app_module); shares its database,
logins, CSRF protection, audit log and security headers.
"""
import io
import os
import secrets
from datetime import datetime, timedelta
from functools import wraps

from flask import (Blueprint, abort, flash, g, jsonify, redirect, render_template, request,
                   send_file, url_for)

bp = Blueprint("ops", __name__, url_prefix="/ops")
core = None   # the app module, set by register()
EXTRA_ALERTS = []   # fn(user, links, pop) added by plug-ins (opportunities.py)

# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------
OPS_ROLES = ("staff", "franchise", "supervisor", "central", "ops_admin")
ROLE_LABELS = {"staff": "Station Staff", "franchise": "Franchise Owner", "supervisor": "Supervisor",
               "central": "Central Team", "ops_admin": "Operations Admin", "admin": "Super Admin"}
# ops_admin = head of the Operations team: every Operations power (level 5) but no Business development or Admin area
LEVEL = {"staff": 1, "franchise": 2, "supervisor": 3, "central": 4, "ops_admin": 5, "admin": 5}
CHANNELS = {"franchise": "Franchise", "direct": "Direct centre", "b2b": "B2B"}
BASE_SHARE = {"franchise": 20.0, "b2b": 20.0, "direct": 100.0}
REGIONS = ["North", "South", "East", "West", "Central"]
STATES = {
    "Andhra Pradesh": "South", "Arunachal Pradesh": "East", "Assam": "East", "Bihar": "East",
    "Chhattisgarh": "Central", "Goa": "West", "Gujarat": "West", "Haryana": "North",
    "Himachal Pradesh": "North", "Jharkhand": "East", "Karnataka": "South", "Kerala": "South",
    "Madhya Pradesh": "Central", "Maharashtra": "West", "Manipur": "East", "Meghalaya": "East",
    "Mizoram": "East", "Nagaland": "East", "Odisha": "East", "Punjab": "North", "Rajasthan": "North",
    "Sikkim": "East", "Tamil Nadu": "South", "Telangana": "South", "Tripura": "East",
    "Uttar Pradesh": "North", "Uttarakhand": "North", "West Bengal": "East",
    "Andaman and Nicobar Islands": "South", "Chandigarh": "North", "Dadra and Nagar Haveli and Daman and Diu": "West",
    "Delhi": "North", "Jammu and Kashmir": "North", "Ladakh": "North", "Lakshadweep": "South", "Puducherry": "South",
}
DOC_TYPES = {"aadhaar": "Aadhaar (masked) / Govt ID", "pan": "PAN card", "photo": "Photo", "staff_agreement": "Staff agreement (signed)",
             "franchise_agreement": "Franchise agreement (signed)", "other": "Other document"}
REQUIRED_DOCS = {"staff": ["aadhaar", "staff_agreement"], "franchise": ["franchise_agreement"]}
DOC_EXT = {"pdf": "application/pdf", "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
           "webp": "image/webp"}
TEMPLATE_EXT = dict(DOC_EXT, doc="application/msword",
                    docx="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
TEMPLATE_KINDS = {"staff_agreement": "Staff agreement template", "franchise_agreement": "Franchise agreement template",
                  "other": "Other form"}
ATTENDANCE = {"present": "Present", "half_day": "Half day", "leave": "On leave", "absent": "Absent"}
CLOSURE_KINDS = {"today": "Closed today", "scheduled": "Scheduled closure", "permanent": "Permanently closed"}
EXPENSE_CATS = ["Staff salary", "Rent", "Electricity / utilities", "Maintenance & repair", "Marketing / printing",
                "Transport", "Other"]
PAY_MODES = ["UPI", "Bank transfer / NEFT", "Cash deposit", "Cheque"]
TICKET_CATS = ["Hardware / device", "Staffing / hiring", "Infrastructure / lighting", "Content issue / new content",
               "Payment / billing", "Other"]
TICKET_STATUS = {"open": "Open", "in_progress": "In progress", "resolved": "Resolved", "closed": "Closed"}
BROADCAST_KINDS = {"payment": "💰 Payment reminder", "sop": "📘 SOP / compliance", "launch": "🚀 New launch",
                   "content": "🎬 Content update", "general": "📢 Announcement"}
STOCK_MOVES = {  # kind: (label, from, to) - None = chosen in the form
    "purchase": ("New stock bought", "supplier", "warehouse"),
    "dispatch": ("Send to a station", "warehouse", None),
    "return": ("Return from station to warehouse", None, "warehouse"),
    "transfer": ("Move between stations", None, None),
    "to_repair": ("Send for repair", None, "repair"),
    "repaired": ("Back from repair", "repair", "warehouse"),
    "scrap": ("Write off / scrap", None, "scrap"),
}
DEFAULT_ITEMS = ["VR headset", "360° rotating chair", "Controller", "CCTV camera", "Charging dock"]
MAX_UPLOAD_MB = 15

SCHEMA = """
CREATE TABLE IF NOT EXISTS ops_stations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    code        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name        TEXT NOT NULL,
    channel     TEXT NOT NULL,
    city        TEXT,
    state       TEXT NOT NULL,
    region      TEXT NOT NULL,
    address     TEXT,
    owner_id    INTEGER REFERENCES users(id) ON DELETE SET NULL,
    share_pct   REAL NOT NULL DEFAULT 20,
    open_time   TEXT NOT NULL DEFAULT '10:00',
    close_time  TEXT NOT NULL DEFAULT '21:00',
    status      TEXT NOT NULL DEFAULT 'active',
    opened_on   TEXT,
    notes       TEXT,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ops_documents (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    station_id  INTEGER REFERENCES ops_stations(id) ON DELETE SET NULL,
    doc_type    TEXT NOT NULL,
    stored      TEXT NOT NULL,
    original    TEXT,
    size        INTEGER,
    status      TEXT NOT NULL DEFAULT 'uploaded',
    note        TEXT,
    uploaded_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    uploaded_at TEXT NOT NULL,
    reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    reviewed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_ops_docs_user ON ops_documents(user_id, doc_type);
CREATE TABLE IF NOT EXISTS ops_templates (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,
    title       TEXT NOT NULL,
    stored      TEXT NOT NULL,
    original    TEXT,
    uploaded_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    uploaded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ops_station_days (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    station_id  INTEGER NOT NULL REFERENCES ops_stations(id) ON DELETE CASCADE,
    day         TEXT NOT NULL,
    opened_at   TEXT,
    opened_by   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    closed_at   TEXT,
    closed_by   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    UNIQUE (station_id, day)
);
CREATE TABLE IF NOT EXISTS ops_attendance (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    station_id  INTEGER REFERENCES ops_stations(id) ON DELETE SET NULL,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day         TEXT NOT NULL,
    status      TEXT NOT NULL,
    check_in    TEXT,
    check_out   TEXT,
    note        TEXT,
    marked_by   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    UNIQUE (user_id, day)
);
CREATE TABLE IF NOT EXISTS ops_closures (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    station_id  INTEGER NOT NULL REFERENCES ops_stations(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL,
    start_day   TEXT NOT NULL,
    end_day     TEXT,
    reason      TEXT NOT NULL,
    will_reopen INTEGER NOT NULL DEFAULT 1,
    reopen_day  TEXT,
    created_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL,
    ended_at    TEXT
);
CREATE TABLE IF NOT EXISTS ops_sales (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    station_id   INTEGER NOT NULL REFERENCES ops_stations(id) ON DELETE CASCADE,
    day          TEXT NOT NULL,
    gross        REAL NOT NULL,
    customers    INTEGER,
    share_pct    REAL NOT NULL,
    share_amount REAL NOT NULL,
    note         TEXT,
    entered_by   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    entered_at   TEXT NOT NULL,
    updated_at   TEXT,
    UNIQUE (station_id, day)
);
CREATE TABLE IF NOT EXISTS ops_payments (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    station_id   INTEGER NOT NULL REFERENCES ops_stations(id) ON DELETE CASCADE,
    amount       REAL NOT NULL,
    paid_on      TEXT NOT NULL,
    mode         TEXT,
    reference    TEXT,
    proof        TEXT,
    status       TEXT NOT NULL DEFAULT 'pending',
    submitted_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    submitted_at TEXT NOT NULL,
    reviewed_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    reviewed_at  TEXT,
    review_note  TEXT
);
CREATE TABLE IF NOT EXISTS ops_expenses (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    station_id  INTEGER NOT NULL REFERENCES ops_stations(id) ON DELETE CASCADE,
    day         TEXT NOT NULL,
    category    TEXT NOT NULL,
    amount      REAL NOT NULL,
    note        TEXT,
    entered_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    entered_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ops_items (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    name  TEXT NOT NULL UNIQUE COLLATE NOCASE
);
CREATE TABLE IF NOT EXISTS ops_stock_moves (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id   INTEGER NOT NULL REFERENCES ops_items(id),
    qty       INTEGER NOT NULL,
    from_loc  TEXT NOT NULL,
    to_loc    TEXT NOT NULL,
    kind      TEXT NOT NULL,
    note      TEXT,
    by_user   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    at        TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ops_station_faulty (
    station_id INTEGER NOT NULL REFERENCES ops_stations(id) ON DELETE CASCADE,
    item_id    INTEGER NOT NULL REFERENCES ops_items(id),
    faulty     INTEGER NOT NULL DEFAULT 0,
    updated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    updated_at TEXT,
    PRIMARY KEY (station_id, item_id)
);
CREATE TABLE IF NOT EXISTS ops_tickets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    station_id  INTEGER NOT NULL REFERENCES ops_stations(id) ON DELETE CASCADE,
    category    TEXT NOT NULL,
    title       TEXT NOT NULL,
    description TEXT,
    priority    TEXT NOT NULL DEFAULT 'normal',
    status      TEXT NOT NULL DEFAULT 'open',
    photo       TEXT,
    raised_by   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    raised_at   TEXT NOT NULL,
    updated_at  TEXT,
    resolved_at TEXT
);
CREATE TABLE IF NOT EXISTS ops_ticket_updates (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id  INTEGER NOT NULL REFERENCES ops_tickets(id) ON DELETE CASCADE,
    user_id    INTEGER REFERENCES users(id) ON DELETE SET NULL,
    text       TEXT,
    status     TEXT,
    at         TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ops_broadcasts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL,
    body        TEXT NOT NULL,
    kind        TEXT NOT NULL,
    scope       TEXT NOT NULL,
    scope_value TEXT,
    audience    TEXT NOT NULL DEFAULT 'all',
    created_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ops_broadcast_reads (
    broadcast_id INTEGER NOT NULL REFERENCES ops_broadcasts(id) ON DELETE CASCADE,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    read_at      TEXT NOT NULL,
    PRIMARY KEY (broadcast_id, user_id)
);
CREATE TABLE IF NOT EXISTS ops_guides (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    audience    TEXT NOT NULL,
    title       TEXT NOT NULL,
    goal        TEXT,
    body        TEXT NOT NULL DEFAULT '',
    position    INTEGER NOT NULL DEFAULT 0,
    required    INTEGER NOT NULL DEFAULT 1,
    file        TEXT,
    file_name   TEXT,
    video_url   TEXT,
    updated_at  TEXT,
    updated_by  INTEGER REFERENCES users(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS ops_guide_reads (
    guide_id INTEGER NOT NULL REFERENCES ops_guides(id) ON DELETE CASCADE,
    user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    read_at  TEXT NOT NULL,
    PRIMARY KEY (guide_id, user_id)
);
CREATE TABLE IF NOT EXISTS ops_settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE INDEX IF NOT EXISTS idx_ops_sales_day ON ops_sales(day);
CREATE INDEX IF NOT EXISTS idx_ops_att_day ON ops_attendance(day);
CREATE INDEX IF NOT EXISTS idx_ops_tickets ON ops_tickets(status, station_id);
CREATE INDEX IF NOT EXISTS idx_ops_pay ON ops_payments(status, station_id);
"""


# --------------------------------------------------------------------------
# Wiring
# --------------------------------------------------------------------------
def register(app_module):
    """Called from app.py after everything there is defined."""
    global core
    core = app_module
    app = core.app
    for d in ("ops_docs", "ops_templates", "ops_tickets", "ops_payments", "ops_guides"):
        os.makedirs(os.path.join(core.DATA_DIR, d), exist_ok=True)
    app.register_blueprint(bp)
    app.before_request(ops_gate)
    app.context_processor(lambda: dict(OPS_ROLES=OPS_ROLES, ROLE_LABELS=ROLE_LABELS, ops_level=level,
                                       ops_unread=_unread_count_safe, CHANNELS=CHANNELS, DOC_TYPES=DOC_TYPES,
                                       TICKET_STATUS=TICKET_STATUS, BROADCAST_KINDS=BROADCAST_KINDS,
                                       CLOSURE_KINDS=CLOSURE_KINDS, ATTENDANCE=ATTENDANCE, REQUIRED_DOCS=REQUIRED_DOCS))
    with app.app_context():
        init_schema()


def init_schema():
    db = core.get_db()
    db.executescript(SCHEMA)
    cols = {r[1] for r in db.execute("PRAGMA table_info(users)")}
    if "station_id" not in cols:
        db.execute("ALTER TABLE users ADD COLUMN station_id INTEGER")
    if "zone" not in cols:
        db.execute("ALTER TABLE users ADD COLUMN zone TEXT")
    if not db.execute("SELECT 1 FROM ops_guides LIMIT 1").fetchone():
        import ops_content
        for pos, (aud, title, goal, body) in enumerate(ops_content.GUIDES):
            db.execute("INSERT INTO ops_guides (audience, title, goal, body, position, updated_at) VALUES (?,?,?,?,?,?)",
                       (aud, title, goal, body, pos * 10, core.now_str()))
    if not db.execute("SELECT 1 FROM ops_items LIMIT 1").fetchone():
        for name in DEFAULT_ITEMS:
            db.execute("INSERT INTO ops_items (name) VALUES (?)", (name,))
    db.commit()


def P(path):
    return os.path.join(core.DATA_DIR, path)


def me():
    return core.current_user()


def level(u=None):
    u = u if u is not None else me()
    return LEVEL.get(u["role"], 0) if u else 0


def require(min_level):
    def deco(view):
        @wraps(view)
        def wrapper(*a, **kw):
            u = me()
            if u is None:
                return redirect(url_for("login", next=request.path))
            if level(u) < min_level:
                abort(403)
            return view(*a, **kw)
        return wrapper
    return deco


def default_shares():
    out = dict(BASE_SHARE)
    for ch in out:
        v = to_amount(setting("default_share_" + ch))
        if v is not None and v <= 100 and setting("default_share_" + ch) != "":
            out[ch] = v
    return out


def setting(key, default=""):
    row = core.get_db().execute("SELECT value FROM ops_settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row and row["value"] is not None else default


def zone_states(u):
    return [s.strip() for s in (u["zone"] or "").split(",") if s.strip() in STATES]


def scope(alias="s", u=None):
    """SQL limiting stations to what this login may see."""
    u = u or me()
    lv = level(u)
    if lv >= 4:
        return "1=1", []
    if u["role"] == "supervisor":
        states = zone_states(u)
        if not states:
            return "0", []
        return f"{alias}.state IN ({','.join('?' * len(states))})", states
    if u["role"] == "franchise":
        return f"{alias}.owner_id = ?", [u["id"]]
    if u["role"] == "staff":
        return f"{alias}.id = ?", [u["station_id"] or -1]
    return "0", []


def stations(extra="", args=(), order="s.state, s.city, s.name"):
    sql, a = scope()
    return core.get_db().execute(
        f"""SELECT s.*, u.full_name AS owner_name FROM ops_stations s LEFT JOIN users u ON u.id=s.owner_id
            WHERE {sql} {extra} ORDER BY {order}""", (*a, *args)).fetchall()


def station_or_404(sid):
    sql, a = scope()
    row = core.get_db().execute(
        f"""SELECT s.*, u.full_name AS owner_name, u.phone AS owner_phone FROM ops_stations s
            LEFT JOIN users u ON u.id=s.owner_id WHERE s.id=? AND {sql}""", (sid, *a)).fetchone()
    if row is None:
        abort(404)
    return row


def can_run_station(st, u=None):
    """Open/close, attendance: staff of the station, its owner, supervisor of the zone, central, admin."""
    u = u or me()
    if level(u) >= 3:
        return True
    if u["role"] == "franchise":
        return st["owner_id"] == u["id"]
    return u["role"] == "staff" and u["station_id"] == st["id"]


def can_money(st, u=None):
    """Enter sales / expenses / payment claims: the owner; for stations without an owner the supervisor;
    central and admin always."""
    u = u or me()
    if level(u) >= 4:
        return True
    if u["role"] == "franchise":
        return st["owner_id"] == u["id"]
    if u["role"] == "supervisor":
        return True        # scope already limits to the zone
    return False


def can_approve(u=None):
    return level(u) >= 3


def visible_user(uid):
    """An ops person the current login may see/manage, or 404."""
    u = me()
    row = core.get_db().execute(
        """SELECT p.*, s.name AS station_name, s.state AS station_state, s.owner_id AS station_owner
           FROM users p LEFT JOIN ops_stations s ON s.id=p.station_id WHERE p.id=?""", (uid,)).fetchone()
    if row is None or row["role"] not in OPS_ROLES:
        abort(404)
    lv = level(u)
    if lv >= 4:
        return row
    if u["role"] == "supervisor":
        states = set(zone_states(u))
        mine = (row["station_state"] in states) or (row["role"] == "franchise" and core.get_db().execute(
            f"SELECT 1 FROM ops_stations WHERE owner_id=? AND state IN ({','.join('?' * len(states)) or 'NULL'})",
            (row["id"], *states)).fetchone())
        if mine:
            return row
    if u["role"] == "franchise" and row["role"] == "staff" and row["station_owner"] == u["id"]:
        return row
    if u["id"] == row["id"]:
        return row
    abort(404)


def can_manage_person(person, u=None):
    u = u or me()
    if u["role"] == "admin":
        return True
    if u["role"] == "ops_admin":
        return person["role"] in ("staff", "franchise", "supervisor", "central")
    if u["role"] == "central":
        return person["role"] in ("staff", "franchise", "supervisor")
    if u["role"] == "franchise":
        return person["role"] == "staff" and person["station_owner"] == u["id"]
    return False


REMOVERS = ("admin", "ops_admin", "central")   # may take a person off the team


def can_remove_person(person, u=None):
    u = u or me()
    return u["role"] in REMOVERS and person["id"] != u["id"] and can_manage_person(person, u)


def missing_docs(u):
    need = REQUIRED_DOCS.get(u["role"], [])
    if not need:
        return []
    have = {r["doc_type"] for r in core.get_db().execute(
        "SELECT doc_type FROM ops_documents WHERE user_id=? AND status<>'rejected'", (u["id"],))}
    return [d for d in need if d not in have]


LOCK_OPEN = {"api_tour", "api_tour_done", "help_tours", "ops.locked", "ops.doc_upload", "ops.doc_file", "ops.template_file", "ops.learn", "ops.guide",
             "ops.guide_file", "ops.guide_read", "logout", "static",
             "sop_file", "sop_seen", "healthz", "robots", "api_alerts", "account_password"}
CORE_OPEN = {"logout", "static", "healthz", "robots", "sop_file", "sop_seen", "api_alerts", "account_password",
             "login", "setup", "api_tour", "api_tour_done", "help_tours"}


def ops_gate():
    u = core.current_user()
    if not u or u["role"] not in OPS_ROLES:
        return None
    ep = request.endpoint or ""
    if not ep:
        return None              # unknown address: normal 404
    if not ep.startswith("ops.") and ep not in CORE_OPEN:
        return redirect(url_for("ops.home"))
    if missing_docs(u) and ep not in LOCK_OPEN:
        if request.headers.get("X-Requested-With") == "fetch":
            return jsonify(ok=False, error="Upload your documents first."), 403
        return redirect(url_for("ops.locked"))
    return None


def today():
    return core.today_str()


def safe_cell(v):
    """Stop spreadsheet apps from running typed text as a formula."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


def money(x):
    return round(float(x or 0), 2)


def to_amount(v):
    try:
        x = round(float(str(v).replace(",", "").replace("₹", "").strip()), 2)
    except (TypeError, ValueError):
        return None
    return x if 0 <= x <= 1e9 else None


def save_upload(file, folder, allowed, prefix):
    """Save an uploaded file with a random name. Returns (stored, original, size) or raises ValueError."""
    if not file or not file.filename:
        raise ValueError("Choose a file.")
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in allowed:
        raise ValueError("Allowed file types: " + ", ".join(sorted(e.upper() for e in allowed)) + ".")
    data = file.read(MAX_UPLOAD_MB * 1024 * 1024 + 1)
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise ValueError(f"The file is larger than {MAX_UPLOAD_MB} MB.")
    if not data:
        raise ValueError("The file is empty.")
    stored = f"{prefix}-{secrets.token_hex(8)}.{ext}"
    with open(os.path.join(P(folder), stored), "wb") as f:
        f.write(data)
    return stored, os.path.basename(file.filename)[:200], len(data)


def serve(folder, stored, mime_map, download_name=None):
    path = os.path.normpath(os.path.join(P(folder), os.path.basename(stored or "")))
    if not os.path.exists(path):
        abort(404)
    ext = path.rsplit(".", 1)[-1].lower()
    inline = ext in ("pdf", "jpg", "jpeg", "png", "webp")
    resp = send_file(path, mimetype=mime_map.get(ext, "application/octet-stream"), as_attachment=not inline,
                     download_name=download_name or os.path.basename(path), conditional=True)
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


# --------------------------------------------------------------------------
# Station status & money helpers
# --------------------------------------------------------------------------
def active_closure(station_id, day):
    return core.get_db().execute(
        """SELECT * FROM ops_closures WHERE station_id=? AND ended_at IS NULL AND start_day<=?
           AND (end_day IS NULL OR end_day>=?) ORDER BY id DESC LIMIT 1""", (station_id, day, day)).fetchone()


def station_status(st, day=None, now_hm=None):
    """(code, label) for today's live status."""
    day = day or today()
    if st["status"] == "closed_perm":
        return "perm", "Permanently closed"
    c = active_closure(st["id"], day)
    if c:
        return "closure", CLOSURE_KINDS.get(c["kind"], "Closed") if c["kind"] != "scheduled" else "Closed (scheduled)"
    d = core.get_db().execute("SELECT * FROM ops_station_days WHERE station_id=? AND day=?", (st["id"], day)).fetchone()
    if d and d["opened_at"] and not d["closed_at"]:
        return "open", f"Open since {d['opened_at'][11:16]}"
    if d and d["closed_at"]:
        return "done", f"Closed for the day at {d['closed_at'][11:16]}"
    if day < today():
        return "late", "Did not open"
    now_hm = now_hm or core.now().strftime("%H:%M")
    if day == today() and now_hm > _add_minutes(st["open_time"], 30):
        return "late", f"Not opened (opens {st['open_time']})"
    return "pending", f"Opens at {st['open_time']}"


def _add_minutes(hm, mins):
    try:
        t = datetime.strptime(hm, "%H:%M") + timedelta(minutes=mins)
        return t.strftime("%H:%M")
    except ValueError:
        return "23:59"


def money_by_station(ids, start=None, end=None):
    """{station_id: dict(gross, share, expenses, approved, pending, dues)}; dues = all-time share - approved."""
    out = {i: dict(gross=0.0, share=0.0, expenses=0.0, approved=0.0, pending=0.0, dues=0.0, customers=0) for i in ids}
    if not ids:
        return out
    db = core.get_db()
    q = ",".join("?" * len(ids))
    rng, ra = "", []
    if start:
        rng += " AND day>=?"
        ra.append(start)
    if end:
        rng += " AND day<=?"
        ra.append(end)
    for r in db.execute(f"""SELECT station_id, SUM(gross) g, SUM(share_amount) sh, SUM(COALESCE(customers,0)) c
                            FROM ops_sales WHERE station_id IN ({q}) {rng} GROUP BY station_id""", (*ids, *ra)):
        out[r["station_id"]].update(gross=money(r["g"]), share=money(r["sh"]), customers=r["c"] or 0)
    for r in db.execute(f"""SELECT station_id, SUM(amount) a FROM ops_expenses WHERE station_id IN ({q}) {rng}
                            GROUP BY station_id""", (*ids, *ra)):
        out[r["station_id"]]["expenses"] = money(r["a"])
    prng = rng.replace("day", "paid_on")
    for r in db.execute(f"""SELECT station_id, status, SUM(amount) a FROM ops_payments WHERE station_id IN ({q})
                            AND status IN ('approved','pending') {prng} GROUP BY station_id, status""", (*ids, *ra)):
        out[r["station_id"]][r["status"]] = money(r["a"])
    # dues are always all-time
    tot_share = {r["station_id"]: money(r["a"]) for r in db.execute(
        f"SELECT station_id, SUM(share_amount) a FROM ops_sales WHERE station_id IN ({q}) GROUP BY station_id", ids)}
    tot_paid = {r["station_id"]: money(r["a"]) for r in db.execute(
        f"""SELECT station_id, SUM(amount) a FROM ops_payments WHERE station_id IN ({q}) AND status='approved'
            GROUP BY station_id""", ids)}
    tot_pending = {r["station_id"]: money(r["a"]) for r in db.execute(
        f"""SELECT station_id, SUM(amount) a FROM ops_payments WHERE station_id IN ({q}) AND status='pending'
            GROUP BY station_id""", ids)}
    for i in ids:
        out[i]["dues"] = money(tot_share.get(i, 0) - tot_paid.get(i, 0))
        out[i]["claimed"] = tot_pending.get(i, 0)
        out[i]["net"] = money(out[i]["gross"] - out[i]["share"] - out[i]["expenses"])
    return out


def stock_at(loc_list=None):
    """{(item_id, loc): qty}"""
    db = core.get_db()
    out = {}
    for r in db.execute("SELECT item_id, to_loc loc, SUM(qty) q FROM ops_stock_moves GROUP BY item_id, to_loc"):
        out[(r["item_id"], r["loc"])] = out.get((r["item_id"], r["loc"]), 0) + r["q"]
    for r in db.execute("SELECT item_id, from_loc loc, SUM(qty) q FROM ops_stock_moves GROUP BY item_id, from_loc"):
        out[(r["item_id"], r["loc"])] = out.get((r["item_id"], r["loc"]), 0) - r["q"]
    return out


def leave_streak(user_id, until):
    """Consecutive days on leave/absent up to `until` (inclusive)."""
    rows = core.get_db().execute(
        "SELECT day, status FROM ops_attendance WHERE user_id=? AND day<=? ORDER BY day DESC LIMIT 60",
        (user_id, until)).fetchall()
    n, expect = 0, until
    for r in rows:
        if r["day"] != expect or r["status"] not in ("leave", "absent"):
            break
        n += 1
        expect = (datetime.strptime(expect, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    return n


def my_station_ids(u=None):
    return [s["id"] for s in stations()] if (u or me()) else []


# --------------------------------------------------------------------------
# Broadcast targeting
# --------------------------------------------------------------------------
def user_places(u):
    """(station ids, states, regions) a franchise owner / staff belongs to."""
    db = core.get_db()
    if u["role"] == "franchise":
        rows = db.execute("SELECT id, state, region FROM ops_stations WHERE owner_id=?", (u["id"],)).fetchall()
    elif u["role"] == "staff" and u["station_id"]:
        rows = db.execute("SELECT id, state, region FROM ops_stations WHERE id=?", (u["station_id"],)).fetchall()
    elif u["role"] == "supervisor":
        st = zone_states(u)
        rows = db.execute(f"SELECT id, state, region FROM ops_stations WHERE state IN ({','.join('?' * len(st)) or 'NULL'})",
                          st).fetchall()
    else:
        rows = []
    return {r["id"] for r in rows}, {r["state"] for r in rows}, {r["region"] for r in rows}


def broadcast_matches(b, u, places=None):
    if u["role"] in ("central", "ops_admin", "admin"):
        return True
    ids, states, regions = places or user_places(u)
    if u["role"] == "supervisor":
        if b["created_by"] == u["id"]:
            return True
    elif b["audience"] not in ("all", u["role"]):
        return False
    return (b["scope"] == "all" or (b["scope"] == "state" and b["scope_value"] in states)
            or (b["scope"] == "region" and b["scope_value"] in regions)
            or (b["scope"] == "station" and str(b["scope_value"]).isdigit() and int(b["scope_value"]) in ids))


def my_broadcasts(u, limit=50):
    db = core.get_db()
    rows = db.execute("""SELECT b.*, x.full_name AS sender, r.read_at FROM ops_broadcasts b
                         LEFT JOIN users x ON x.id=b.created_by
                         LEFT JOIN ops_broadcast_reads r ON r.broadcast_id=b.id AND r.user_id=?
                         ORDER BY b.id DESC LIMIT 300""", (u["id"],)).fetchall()
    places = user_places(u)
    return [b for b in rows if broadcast_matches(b, u, places)][:limit]


def _unread_count_safe():
    try:
        u = core.current_user()
        if not u or (u["role"] not in OPS_ROLES):
            return 0
        if "ops_unread" not in g:
            g.ops_unread = sum(1 for b in my_broadcasts(u, 100) if not b["read_at"] and b["created_by"] != u["id"])
        return g.ops_unread
    except Exception:
        return 0


def alert_counts(u):
    """Small numbers for the bell / sidebar (polled by every page)."""
    db = core.get_db()
    sql, a = scope("s", u)
    out = dict(unread=sum(1 for b in my_broadcasts(u, 100) if not b["read_at"] and b["created_by"] != u["id"]))
    if level(u) >= 3:
        out["tickets"] = db.execute(f"""SELECT COUNT(*) FROM ops_tickets t JOIN ops_stations s ON s.id=t.station_id
                                       WHERE t.status IN ('open','in_progress') AND {sql}""", a).fetchone()[0]
        out["approvals"] = db.execute(f"""SELECT COUNT(*) FROM ops_payments p JOIN ops_stations s ON s.id=p.station_id
                                         WHERE p.status='pending' AND {sql}""", a).fetchone()[0]
        out["docs"] = db.execute(f"""SELECT COUNT(*) FROM ops_documents d JOIN users p ON p.id=d.user_id
                                     LEFT JOIN ops_stations s ON s.id=COALESCE(d.station_id, p.station_id)
                                     WHERE d.status='uploaded' AND ({sql} OR s.id IS NULL)""", a).fetchone()[0]
    return out


def alert_links(u):
    """Bell panel links + one-time pop-ups (new urgent tickets, new broadcasts) for the shared alert poller."""
    links, pop = [], []
    if u["role"] in OPS_ROLES and missing_docs(u):
        return [dict(label="Upload your documents", sub="your login is locked until then", url=url_for("ops.locked"),
                     hot=True)], [], {}
    c = alert_counts(u)
    if c.get("approvals"):
        links.append(dict(label=f"{c['approvals']} payment(s)", sub="waiting for your approval",
                          url=url_for("ops.payments"), hot=True))
    if c.get("tickets"):
        links.append(dict(label=f"{c['tickets']} open ticket(s)", sub="station issues", url=url_for("ops.tickets"),
                          hot=False))
    if c.get("docs"):
        links.append(dict(label=f"{c['docs']} document(s)", sub="to verify", url=url_for("ops.agreements", status="uploaded"),
                          hot=False))
    if c.get("unread"):
        links.append(dict(label=f"{c['unread']} new announcement(s)", sub="from Divya Anubhuti",
                          url=url_for("ops.broadcasts"), hot=True))
    since = (core.now() - timedelta(hours=12)).strftime("%Y-%m-%d %H:%M:%S")
    db = core.get_db()
    if level(u) >= 3:
        sql, a = scope("s", u)
        for t in db.execute(f"""SELECT t.id, t.title, t.category, t.priority, s.name FROM ops_tickets t
                                JOIN ops_stations s ON s.id=t.station_id
                                WHERE t.status='open' AND t.raised_at>=? AND {sql} ORDER BY t.id DESC LIMIT 5""",
                            (since, *a)):
            pop.append(dict(key=f"t{t['id']}", title=("🚨 Urgent ticket: " if t["priority"] == "urgent" else "New ticket: ")
                            + t["name"], body=f"{t['category']} · {t['title']}", url=url_for("ops.ticket", tid=t["id"])))
    if u["role"] in OPS_ROLES:
        for b in my_broadcasts(u, 10):
            if not b["read_at"] and b["created_at"] >= since and b["created_by"] != u["id"]:
                pop.append(dict(key=f"b{b['id']}", title=BROADCAST_KINDS.get(b["kind"], "📢") + ": " + b["title"],
                                body=b["body"][:140], url=url_for("ops.broadcasts")))
    for fn in EXTRA_ALERTS:
        fn(u, links, pop)
    return links, pop, c


# ==========================================================================
# Routes: home, lock screen, learning
# ==========================================================================
@bp.route("/")
@require(1)
def home():
    u = me()
    db = core.get_db()
    d = today()
    sts = stations()
    ids = [s["id"] for s in sts]
    month = core.now().strftime("%Y-%m-01")
    live = []
    counts = dict(open=0, done=0, late=0, pending=0, closure=0, perm=0)
    for s in sts:
        code, label = station_status(s, d)
        counts[code] += 1
        live.append(dict(s=s, code=code, label=label))
    m_month = money_by_station(ids, month, d)
    m_today = money_by_station(ids, d, d)
    tot = lambda key, src=m_month: money(sum(v[key] for v in src.values()))
    k = dict(stations=len(sts), gross_today=tot("gross", m_today), share_today=tot("share", m_today),
             gross_month=tot("gross"), share_month=tot("share"), expenses_month=tot("expenses"),
             net_month=tot("net"), dues=tot("dues"), claimed=tot("claimed"), **counts)
    sql, a = scope()
    staff_today = db.execute(
        f"""SELECT a.status, COUNT(*) n FROM ops_attendance a JOIN ops_stations s ON s.id=a.station_id
            WHERE a.day=? AND {sql} GROUP BY a.status""", (d, *a)).fetchall()
    staff_total = db.execute(f"""SELECT COUNT(*) FROM users p JOIN ops_stations s ON s.id=p.station_id
                                 WHERE p.role='staff' AND p.active=1 AND {sql}""", a).fetchone()[0]
    tickets = db.execute(
        f"""SELECT t.*, s.name AS station_name, s.city FROM ops_tickets t JOIN ops_stations s ON s.id=t.station_id
            WHERE t.status IN ('open','in_progress') AND {sql}
            ORDER BY (t.priority='urgent') DESC, t.raised_at DESC LIMIT 8""", a).fetchall()
    approvals = db.execute(
        f"""SELECT p.*, s.name AS station_name, x.full_name AS submitter FROM ops_payments p
            JOIN ops_stations s ON s.id=p.station_id LEFT JOIN users x ON x.id=p.submitted_by
            WHERE p.status='pending' AND {sql} ORDER BY p.submitted_at LIMIT 10""", a).fetchall() if can_approve() else []
    # sales not entered for the last 3 days on stations that were open
    missing_sales = []
    if u["role"] in ("franchise", "supervisor", "central", "ops_admin", "admin"):
        for back in (1, 2, 3):
            day = core.add_days(-back)
            for r in db.execute(
                    f"""SELECT s.id, s.name FROM ops_stations s JOIN ops_station_days dd ON dd.station_id=s.id AND dd.day=?
                        WHERE {sql} AND dd.opened_at IS NOT NULL
                        AND NOT EXISTS (SELECT 1 FROM ops_sales x WHERE x.station_id=s.id AND x.day=?)""",
                    (day, *a, day)):
                missing_sales.append(dict(id=r["id"], name=r["name"], day=day))
    my_att = None
    my_station = None
    if u["role"] == "staff":
        my_att = db.execute("SELECT * FROM ops_attendance WHERE user_id=? AND day=?", (u["id"], d)).fetchone()
        my_station = sts[0] if sts else None
    devices = None
    if ids:
        stock = stock_at()
        items = db.execute("SELECT * FROM ops_items ORDER BY id").fetchall()
        faulty = {(r["station_id"], r["item_id"]): r["faulty"] for r in db.execute("SELECT * FROM ops_station_faulty")}
        dep = sum(max(stock.get((it["id"], f"st:{i}"), 0), 0) for it in items for i in ids)
        bad = sum(min(faulty.get((i, it["id"]), 0), max(stock.get((it["id"], f"st:{i}"), 0), 0)) for it in items for i in ids)
        devices = dict(deployed=dep, faulty=bad, working=dep - bad)
    by_state = []
    if level(u) >= 3:
        rows = {}
        for s in sts:
            r = rows.setdefault(s["state"], dict(state=s["state"], region=s["region"], n=0, gross=0.0, share=0.0,
                                                 dues=0.0, open=0))
            r["n"] += 1
            r["gross"] += m_month[s["id"]]["gross"]
            r["share"] += m_month[s["id"]]["share"]
            r["dues"] += m_month[s["id"]]["dues"]
        for x in live:
            if x["code"] == "open":
                rows[x["s"]["state"]]["open"] += 1
        by_state = sorted(rows.values(), key=lambda r: -r["gross"])
    return render_template("ops/home.html", k=k, live=live, tickets=tickets, approvals=approvals,
                           staff_today={r["status"]: r["n"] for r in staff_today}, staff_total=staff_total,
                           missing_sales=missing_sales[:12], my_att=my_att, my_station=my_station, devices=devices,
                           news=my_broadcasts(u, 5), by_state=by_state, m_month=m_month, upi=setting("upi_id"),
                           pay_note=setting("payment_note"), learn=guide_progress(u)[:2])


@bp.route("/locked")
@require(1)
def locked():
    u = me()
    missing = missing_docs(u)
    if not missing:
        return redirect(url_for("ops.home"))
    db = core.get_db()
    docs = db.execute("SELECT * FROM ops_documents WHERE user_id=? ORDER BY id DESC", (u["id"],)).fetchall()
    templates = db.execute("SELECT * FROM ops_templates ORDER BY kind, id DESC").fetchall()
    return render_template("ops/locked.html", missing=missing, docs=docs, templates=templates, DOC_TYPES=DOC_TYPES)


GUIDE_AUDIENCES = {"franchise": "Franchise operational guide", "staff": "Staff sales training", "all": "Everyone"}
GUIDE_FILE_EXT = dict(DOC_EXT, mp4="video/mp4", webm="video/webm", m4v="video/mp4", mov="video/quicktime",
                      docx=TEMPLATE_EXT["docx"], pptx="application/vnd.openxmlformats-officedocument.presentationml.presentation")


def guides_for(u):
    aud = {"staff": ("staff", "all"), "franchise": ("franchise", "staff", "all")}.get(u["role"], tuple(GUIDE_AUDIENCES))
    rows = core.get_db().execute(
        f"SELECT * FROM ops_guides WHERE audience IN ({','.join('?' * len(aud))}) ORDER BY audience='staff', position, id",
        aud).fetchall()
    return rows


def guide_progress(u):
    rows = [r for r in guides_for(u) if r["required"] and (u["role"] != "franchise" or r["audience"] != "staff")]
    read = {r[0] for r in core.get_db().execute("SELECT guide_id FROM ops_guide_reads WHERE user_id=?", (u["id"],))}
    return sum(1 for r in rows if r["id"] in read), len(rows), read


@bp.route("/learn")
@require(1)
def learn():
    u = me()
    rows = guides_for(u)
    done, total, read = guide_progress(u)
    groups = [(k, GUIDE_AUDIENCES[k], [r for r in rows if r["audience"] == k]) for k in ("franchise", "staff", "all")]
    team = []
    if level(u) >= 2 and u["role"] != "staff":
        sql, a = scope()
        req = core.get_db().execute("SELECT COUNT(*) FROM ops_guides WHERE required=1 AND audience IN ('staff','all')").fetchone()[0]
        team = core.get_db().execute(
            f"""SELECT p.id, p.full_name, s.name AS station_name,
                       (SELECT COUNT(*) FROM ops_guide_reads r JOIN ops_guides gg ON gg.id=r.guide_id
                        WHERE r.user_id=p.id AND gg.required=1 AND gg.audience IN ('staff','all')) AS done
                FROM users p JOIN ops_stations s ON s.id=p.station_id WHERE p.role='staff' AND p.active=1 AND {sql}
                ORDER BY done, p.full_name LIMIT 200""", a).fetchall()
        team = [dict(r, total=req) for r in team]
    return render_template("ops/learn.html", groups=[g_ for g_ in groups if g_[2]], read=read, done=done, total=total,
                           team=team, editor=level(u) >= 4, GUIDE_AUDIENCES=GUIDE_AUDIENCES)


@bp.route("/learn/<int:gid>", methods=["GET", "POST"])
@require(1)
def guide(gid):
    u = me()
    db = core.get_db()
    row = db.execute("SELECT * FROM ops_guides WHERE id=?", (gid,)).fetchone()
    if not row:
        if gid == 0 and level(u) >= 4 and request.method == "POST":
            row = None
        else:
            abort(404)
    if row and row["id"] not in {r["id"] for r in guides_for(u)}:
        abort(404)
    if request.method == "POST":
        if level(u) < 4:
            abort(403)
        action = request.form.get("action", "save")
        if action == "delete" and row:
            if row["file"]:
                try:
                    os.remove(os.path.join(P("ops_guides"), os.path.basename(row["file"])))
                except OSError:
                    pass
            db.execute("DELETE FROM ops_guides WHERE id=?", (gid,))
            db.commit()
            core.audit("ops_guide_deleted", row["title"])
            flash("Guide deleted.", "ok")
            return redirect(url_for("ops.learn"))
        title = core.clean(request.form.get("title"), 150)
        aud = request.form.get("audience") if request.form.get("audience") in GUIDE_AUDIENCES else "all"
        if not title:
            flash("Give the guide a title.", "error")
            return redirect(request.url)
        video = core.clean(request.form.get("video_url"), 500)
        if video and not core.sop_embed(video):
            flash("Video links must be YouTube or Google Drive links (or upload the video file).", "error")
            return redirect(request.url)
        vals = dict(title=title, audience=aud, goal=core.clean(request.form.get("goal"), 300),
                    body=(request.form.get("body") or "").replace("\r\n", "\n")[:60000],
                    required=1 if request.form.get("required") else 0, video_url=video or None,
                    updated_at=core.now_str(), updated_by=u["id"])
        f = request.files.get("file")
        if f and f.filename:
            try:
                global MAX_UPLOAD_MB
                saved, MAX_UPLOAD_MB = MAX_UPLOAD_MB, core.SOP_MAX_UPLOAD_MB
                try:
                    stored, original, _s = save_upload(f, "ops_guides", GUIDE_FILE_EXT, "guide")
                finally:
                    MAX_UPLOAD_MB = saved
            except ValueError as e:
                flash(str(e), "error")
                return redirect(request.url)
            if row and row["file"]:
                try:
                    os.remove(os.path.join(P("ops_guides"), os.path.basename(row["file"])))
                except OSError:
                    pass
            vals.update(file=stored, file_name=original)
        elif request.form.get("remove_file") and row and row["file"]:
            try:
                os.remove(os.path.join(P("ops_guides"), os.path.basename(row["file"])))
            except OSError:
                pass
            vals.update(file=None, file_name=None)
        if row:
            db.execute(f"UPDATE ops_guides SET {', '.join(k + '=?' for k in vals)} WHERE id=?", (*vals.values(), gid))
        else:
            vals["position"] = db.execute("SELECT COALESCE(MAX(position),0)+10 FROM ops_guides").fetchone()[0]
            gid = db.execute(f"INSERT INTO ops_guides ({', '.join(vals)}) VALUES ({', '.join('?' * len(vals))})",
                             tuple(vals.values())).lastrowid
        db.commit()
        core.audit("ops_guide_saved", title)
        flash("Guide saved.", "ok")
        return redirect(url_for("ops.guide", gid=gid))
    read = db.execute("SELECT read_at FROM ops_guide_reads WHERE guide_id=? AND user_id=?", (gid, u["id"])).fetchone()
    rows = guides_for(u)
    ids = [r["id"] for r in rows]
    i = ids.index(gid)
    ext = (row["file"] or "").rsplit(".", 1)[-1].lower()
    return render_template("ops/guide.html", g_=row, blocks=core.T.text_to_blocks(row["body"]), read=read,
                           prev=rows[i - 1] if i > 0 else None, nxt=rows[i + 1] if i + 1 < len(rows) else None,
                           embed=core.sop_embed(row["video_url"]) if row["video_url"] else None,
                           file_kind="video" if ext in ("mp4", "webm", "m4v", "mov") else "pdf" if ext == "pdf"
                           else "image" if ext in ("jpg", "jpeg", "png", "webp") else "file" if ext else None,
                           editor=level(u) >= 4, edit=request.args.get("edit") and level(u) >= 4,
                           GUIDE_AUDIENCES=GUIDE_AUDIENCES, help=core.T.FORMAT_HELP)


@bp.route("/learn/new")
@require(4)
def guide_new():
    return render_template("ops/guide.html", g_=None, blocks=[], read=None, prev=None, nxt=None, embed=None,
                           file_kind=None, editor=True, edit=True, GUIDE_AUDIENCES=GUIDE_AUDIENCES,
                           help=core.T.FORMAT_HELP)


@bp.route("/learn/<int:gid>/file")
@require(1)
def guide_file(gid):
    row = core.get_db().execute("SELECT * FROM ops_guides WHERE id=?", (gid,)).fetchone()
    if not row or not row["file"] or row["id"] not in {r["id"] for r in guides_for(me())}:
        abort(404)
    resp = serve("ops_guides", row["file"], GUIDE_FILE_EXT, row["file_name"])
    resp.headers["Cache-Control"] = "private, max-age=3600"
    return resp


@bp.route("/learn/<int:gid>/read", methods=["POST"])
@require(1)
def guide_read(gid):
    u = me()
    if gid not in {r["id"] for r in guides_for(u)}:
        abort(404)
    core.get_db().execute("INSERT OR IGNORE INTO ops_guide_reads (guide_id, user_id, read_at) VALUES (?,?,?)",
                          (gid, u["id"], core.now_str()))
    core.get_db().commit()
    rows = guides_for(u)
    ids = [r["id"] for r in rows]
    i = ids.index(gid)
    flash("Marked as done ✓", "ok")
    return redirect(url_for("ops.guide", gid=ids[i + 1]) if i + 1 < len(ids) else url_for("ops.learn"))


# ==========================================================================
# Stations
# ==========================================================================
def _station_form(f, current=None):
    state = f.get("state") if f.get("state") in STATES else None
    channel = f.get("channel") if f.get("channel") in CHANNELS else None
    vals = dict(code=core.clean(f.get("code"), 20).upper(), name=core.clean(f.get("name"), 120), channel=channel,
                city=core.clean(f.get("city"), 80), state=state,
                region=f.get("region") if f.get("region") in REGIONS else (STATES.get(state) or "North"),
                address=core.clean(f.get("address"), 300), notes=core.clean(f.get("notes"), 2000),
                open_time=f.get("open_time") if len(f.get("open_time") or "") == 5 else "10:00",
                close_time=f.get("close_time") if len(f.get("close_time") or "") == 5 else "21:00",
                opened_on=core.parse_date(f.get("opened_on")))
    share = to_amount(f.get("share_pct"))
    vals["share_pct"] = share if share is not None and share <= 100 else default_shares().get(channel or "franchise", 20)
    owner = core.to_int(f.get("owner_id"))
    row = core.get_db().execute("SELECT id FROM users WHERE id=? AND role='franchise'", (owner,)).fetchone()
    vals["owner_id"] = row["id"] if row else None
    err = None
    if not vals["code"] or not vals["name"] or not state or not channel:
        err = "Enter a station code, name, channel and state."
    return vals, err


@bp.route("/stations", methods=["GET", "POST"])
@require(2)
def station_list():
    db = core.get_db()
    if request.method == "POST":
        if level() < 4:
            abort(403)
        vals, err = _station_form(request.form)
        if not err and db.execute("SELECT 1 FROM ops_stations WHERE code=?", (vals["code"],)).fetchone():
            err = f"Station code {vals['code']} already exists."
        if err:
            flash(err, "error")
        else:
            cur = db.execute(f"""INSERT INTO ops_stations ({', '.join(vals)}, created_at)
                                 VALUES ({', '.join('?' * len(vals))}, ?)""", (*vals.values(), core.now_str()))
            db.commit()
            core.audit("ops_station_added", f"{vals['code']} {vals['name']} ({vals['state']})")
            flash(f"Station {vals['name']} added.", "ok")
            return redirect(url_for("ops.station", sid=cur.lastrowid))
        return redirect(url_for("ops.station_list"))
    f_state = request.args.get("state", "")
    f_region = request.args.get("region", "")
    f_channel = request.args.get("channel", "")
    extra, args = "", []
    if f_state in STATES:
        extra += " AND s.state=?"
        args.append(f_state)
    if f_region in REGIONS:
        extra += " AND s.region=?"
        args.append(f_region)
    if f_channel in CHANNELS:
        extra += " AND s.channel=?"
        args.append(f_channel)
    sts = stations(extra, args)
    ids = [s["id"] for s in sts]
    m = money_by_station(ids, core.now().strftime("%Y-%m-01"), today())
    staff = {r["station_id"]: r["n"] for r in db.execute(
        "SELECT station_id, COUNT(*) n FROM users WHERE role='staff' AND active=1 GROUP BY station_id")}
    rows = [dict(s=s, st=station_status(s), m=m[s["id"]], staff=staff.get(s["id"], 0)) for s in sts]
    owners = db.execute("SELECT id, full_name FROM users WHERE role='franchise' AND active=1 ORDER BY full_name").fetchall()
    return render_template("ops/stations.html", rows=rows, owners=owners, STATES=STATES, REGIONS=REGIONS,
                           CHANNELS=CHANNELS, f_state=f_state, f_region=f_region, f_channel=f_channel,
                           DEFAULT_SHARE=default_shares())


@bp.route("/stations/<int:sid>", methods=["GET", "POST"])
@require(1)
def station(sid):
    st = station_or_404(sid)
    u = me()
    db = core.get_db()
    d = today()
    if request.method == "POST":
        action = request.form.get("action")
        ns = core.now_str()
        back = redirect(url_for("ops.station", sid=sid) + "#" + (request.form.get("anchor") or "top"))
        if action in ("open", "close"):
            if not can_run_station(st):
                abort(403)
            if active_closure(sid, d) or st["status"] == "closed_perm":
                flash("The station is marked closed. End the closure first.", "error")
                return back
            db.execute("INSERT OR IGNORE INTO ops_station_days (station_id, day) VALUES (?,?)", (sid, d))
            day = db.execute("SELECT * FROM ops_station_days WHERE station_id=? AND day=?", (sid, d)).fetchone()
            if action == "open" and not day["opened_at"]:
                db.execute("UPDATE ops_station_days SET opened_at=?, opened_by=? WHERE id=?", (ns, u["id"], day["id"]))
                flash(f"Station opened at {ns[11:16]}.", "ok")
            elif action == "close" and day["opened_at"] and not day["closed_at"]:
                db.execute("UPDATE ops_station_days SET closed_at=?, closed_by=? WHERE id=?", (ns, u["id"], day["id"]))
                flash(f"Station closed for the day at {ns[11:16]}. Remember to enter today's sales.", "ok")
            db.commit()
            return back
        if action == "edit":
            if level() < 4:
                abort(403)
            vals, err = _station_form(request.form, st)
            if not err and db.execute("SELECT 1 FROM ops_stations WHERE code=? AND id<>?", (vals["code"], sid)).fetchone():
                err = "That station code is used by another station."
            if err:
                flash(err, "error")
                return back
            vals["status"] = request.form.get("status") if request.form.get("status") in (
                "active", "closed_perm") else st["status"]
            db.execute(f"UPDATE ops_stations SET {', '.join(k + '=?' for k in vals)} WHERE id=?", (*vals.values(), sid))
            db.commit()
            core.audit("ops_station_edited", f"{vals['code']}")
            flash("Station saved.", "ok")
            return back
        if action == "closure":
            if not (can_money(st) or (u["role"] == "franchise" and st["owner_id"] == u["id"])):
                abort(403)
            kind = request.form.get("kind") if request.form.get("kind") in CLOSURE_KINDS else None
            reason = core.clean(request.form.get("reason"), 1000)
            start = core.parse_date(request.form.get("start_day")) or d
            end = core.parse_date(request.form.get("end_day"))
            will = request.form.get("will_reopen") == "yes"
            reopen = core.parse_date(request.form.get("reopen_day"))
            if not kind or not reason:
                flash("Choose the type of closure and write the exact reason.", "error")
                return back
            if request.form.get("will_reopen") not in ("yes", "no"):
                flash("Say whether the station will reopen.", "error")
                return back
            if will and not reopen:
                flash("Enter the expected reopening date.", "error")
                return back
            if kind == "today":
                start, end = d, d
            if kind == "permanent":
                will, reopen, end = False, None, None
            db.execute("""INSERT INTO ops_closures (station_id, kind, start_day, end_day, reason, will_reopen, reopen_day,
                          created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                       (sid, kind, start, end or (reopen and core.parse_date(reopen) and
                                                  (datetime.strptime(reopen, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")),
                        reason, int(will), reopen, u["id"], ns))
            if kind == "permanent":
                db.execute("UPDATE ops_stations SET status='closed_perm' WHERE id=?", (sid,))
            db.commit()
            core.audit("ops_station_closure", f"{st['code']}: {CLOSURE_KINDS[kind]} — {reason}")
            flash("Closure recorded. Supervisors and the central team can see it now.", "ok")
            return back
        if action == "end_closure":
            if not can_money(st):
                abort(403)
            cid = core.to_int(request.form.get("cid"))
            db.execute("UPDATE ops_closures SET ended_at=? WHERE id=? AND station_id=?", (ns, cid, sid))
            if level() >= 4 and request.form.get("reactivate"):
                db.execute("UPDATE ops_stations SET status='active' WHERE id=?", (sid,))
            db.commit()
            flash("Closure ended — the station can open again.", "ok")
            return back
        if action == "faulty":
            if not can_run_station(st):
                abort(403)
            stock = stock_at()
            for it in db.execute("SELECT * FROM ops_items").fetchall():
                v = request.form.get(f"faulty_{it['id']}")
                if v is None:
                    continue
                n = max(0, min(core.to_int(v), max(stock.get((it["id"], f"st:{sid}"), 0), 0)))
                db.execute("""INSERT INTO ops_station_faulty (station_id, item_id, faulty, updated_by, updated_at)
                              VALUES (?,?,?,?,?) ON CONFLICT(station_id, item_id) DO UPDATE SET faulty=excluded.faulty,
                              updated_by=excluded.updated_by, updated_at=excluded.updated_at""",
                           (sid, it["id"], n, u["id"], ns))
            db.commit()
            flash("Device status updated.", "ok")
            return back
        abort(400)
    # ---- view
    code, label = station_status(st, d)
    day = db.execute("SELECT * FROM ops_station_days WHERE station_id=? AND day=?", (sid, d)).fetchone()
    month = core.now().strftime("%Y-%m-01")
    m_month = money_by_station([sid], month, d)[sid]
    m_all = money_by_station([sid])[sid]
    staff = db.execute("SELECT * FROM users WHERE role='staff' AND station_id=? AND removed_at IS NULL ORDER BY active DESC, full_name",
                       (sid,)).fetchall()
    att = {r["user_id"]: r for r in db.execute("SELECT * FROM ops_attendance WHERE station_id=? AND day=?", (sid, d))}
    sales = db.execute("""SELECT x.*, u.full_name AS by_name FROM ops_sales x LEFT JOIN users u ON u.id=x.entered_by
                          WHERE x.station_id=? ORDER BY x.day DESC LIMIT 14""", (sid,)).fetchall()
    payments = db.execute("""SELECT p.*, a.full_name AS submitter, b.full_name AS reviewer FROM ops_payments p
                             LEFT JOIN users a ON a.id=p.submitted_by LEFT JOIN users b ON b.id=p.reviewed_by
                             WHERE p.station_id=? ORDER BY p.id DESC LIMIT 30""", (sid,)).fetchall()
    expenses = db.execute("SELECT * FROM ops_expenses WHERE station_id=? ORDER BY day DESC, id DESC LIMIT 30",
                          (sid,)).fetchall()
    closures = db.execute("""SELECT c.*, u.full_name AS by_name FROM ops_closures c LEFT JOIN users u ON u.id=c.created_by
                             WHERE c.station_id=? ORDER BY c.id DESC LIMIT 15""", (sid,)).fetchall()
    tickets = db.execute("SELECT * FROM ops_tickets WHERE station_id=? ORDER BY id DESC LIMIT 15", (sid,)).fetchall()
    days = db.execute("SELECT * FROM ops_station_days WHERE station_id=? ORDER BY day DESC LIMIT 14", (sid,)).fetchall()
    stock = stock_at()
    items = db.execute("SELECT * FROM ops_items ORDER BY id").fetchall()
    faulty = {r["item_id"]: r["faulty"] for r in db.execute("SELECT * FROM ops_station_faulty WHERE station_id=?", (sid,))}
    devices = [dict(item=it, deployed=max(stock.get((it["id"], f"st:{sid}"), 0), 0), faulty=faulty.get(it["id"], 0))
               for it in items]
    owners = db.execute("SELECT id, full_name FROM users WHERE role='franchise' AND active=1 ORDER BY full_name").fetchall()
    open_closure = active_closure(sid, d)
    return render_template("ops/station.html", st=st, code=code, label=label, day=day, m_month=m_month, m_all=m_all,
                           staff=staff, att=att, sales=sales, payments=payments, expenses=expenses, closures=closures,
                           tickets=tickets, days=days, devices=[x for x in devices if x["deployed"] or x["faulty"]],
                           owners=owners, run=can_run_station(st), moneyok=can_money(st), open_closure=open_closure,
                           STATES=STATES, REGIONS=REGIONS, CHANNELS=CHANNELS, CLOSURE_KINDS=CLOSURE_KINDS,
                           EXPENSE_CATS=EXPENSE_CATS, PAY_MODES=PAY_MODES, ATTENDANCE=ATTENDANCE,
                           streak={p["id"]: leave_streak(p["id"], d) for p in staff}, upi=setting("upi_id"),
                           pay_note=setting("payment_note"), DEFAULT_SHARE=default_shares())


# ==========================================================================
# Money: daily sales, expenses, payments (maker-checker)
# ==========================================================================
@bp.route("/stations/<int:sid>/sales", methods=["POST"])
@require(2)
def sales_entry(sid):
    st = station_or_404(sid)
    if not can_money(st):
        abort(403)
    u = me()
    db = core.get_db()
    day = core.parse_date(request.form.get("day")) or today()
    gross = to_amount(request.form.get("gross"))
    customers = core.to_int(request.form.get("customers")) if request.form.get("customers") else None
    back = redirect(request.form.get("back") if core.safe_next(request.form.get("back"), "") else
                    url_for("ops.station", sid=sid) + "#sales")
    if gross is None:
        flash("Enter the total sales amount (0 if there were no sales).", "error")
        return back
    if day > today():
        flash("You can't enter sales for a future date.", "error")
        return back
    existing = db.execute("SELECT * FROM ops_sales WHERE station_id=? AND day=?", (sid, day)).fetchone()
    if existing and level() < 4 and day < core.add_days(-2):
        flash("Sales older than 2 days can only be corrected by the central team.", "error")
        return back
    share_amount = round(gross * st["share_pct"] / 100, 2)
    note = core.clean(request.form.get("note"), 500)
    if existing:
        db.execute("""UPDATE ops_sales SET gross=?, customers=?, share_pct=?, share_amount=?, note=?, entered_by=?,
                      updated_at=? WHERE id=?""",
                   (gross, customers, st["share_pct"], share_amount, note, u["id"], core.now_str(), existing["id"]))
        core.audit("ops_sales_corrected", f"{st['code']} {day}: ₹{existing['gross']:,.0f} → ₹{gross:,.0f}")
    else:
        db.execute("""INSERT INTO ops_sales (station_id, day, gross, customers, share_pct, share_amount, note, entered_by,
                      entered_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                   (sid, day, gross, customers, st["share_pct"], share_amount, note, u["id"], core.now_str()))
    db.commit()
    flash(f"Sales saved: ₹{gross:,.0f} · Divya Anubhuti share ({st['share_pct']:g}%) ₹{share_amount:,.0f} added to dues.",
          "ok")
    return back


@bp.route("/stations/<int:sid>/expense", methods=["POST"])
@require(2)
def expense_entry(sid):
    st = station_or_404(sid)
    if not can_money(st):
        abort(403)
    db = core.get_db()
    amount = to_amount(request.form.get("amount"))
    cat = request.form.get("category") if request.form.get("category") in EXPENSE_CATS else None
    day = core.parse_date(request.form.get("day")) or today()
    if not amount or not cat:
        flash("Choose the expense type and enter the amount.", "error")
    else:
        db.execute("""INSERT INTO ops_expenses (station_id, day, category, amount, note, entered_by, entered_at)
                      VALUES (?,?,?,?,?,?,?)""", (sid, day, cat, amount, core.clean(request.form.get("note"), 300),
                                                 me()["id"], core.now_str()))
        db.commit()
        flash(f"Expense saved: {cat} ₹{amount:,.0f}.", "ok")
    return redirect(url_for("ops.station", sid=sid) + "#expenses")


@bp.route("/expenses/<int:eid>/delete", methods=["POST"])
@require(2)
def expense_delete(eid):
    db = core.get_db()
    row = db.execute("SELECT * FROM ops_expenses WHERE id=?", (eid,)).fetchone()
    if not row:
        abort(404)
    st = station_or_404(row["station_id"])
    if not can_money(st) or (level() < 4 and row["entered_by"] != me()["id"]):
        abort(403)
    db.execute("DELETE FROM ops_expenses WHERE id=?", (eid,))
    db.commit()
    flash("Expense removed.", "ok")
    return redirect(url_for("ops.station", sid=st["id"]) + "#expenses")


@bp.route("/stations/<int:sid>/payment", methods=["POST"])
@require(2)
def payment_claim(sid):
    st = station_or_404(sid)
    if not can_money(st):
        abort(403)
    db = core.get_db()
    amount = to_amount(request.form.get("amount"))
    paid_on = core.parse_date(request.form.get("paid_on")) or today()
    mode = request.form.get("mode") if request.form.get("mode") in PAY_MODES else None
    ref = core.clean(request.form.get("reference"), 120)
    if not amount or not mode:
        flash("Enter the amount paid and how it was paid.", "error")
        return redirect(url_for("ops.station", sid=sid) + "#dues")
    proof = None
    f = request.files.get("proof")
    if f and f.filename:
        try:
            proof, _o, _s = save_upload(f, "ops_payments", DOC_EXT, f"pay{sid}")
        except ValueError as e:
            flash(str(e), "error")
            return redirect(url_for("ops.station", sid=sid) + "#dues")
    db.execute("""INSERT INTO ops_payments (station_id, amount, paid_on, mode, reference, proof, submitted_by, submitted_at)
                  VALUES (?,?,?,?,?,?,?,?)""", (sid, amount, paid_on, mode, ref, proof, me()["id"], core.now_str()))
    db.commit()
    flash(f"Payment of ₹{amount:,.0f} sent for approval. Your dues go down as soon as a supervisor approves it.", "ok")
    return redirect(url_for("ops.station", sid=sid) + "#dues")


@bp.route("/payments", methods=["GET", "POST"])
@require(2)
def payments():
    u = me()
    db = core.get_db()
    sql, a = scope()
    if request.method == "POST":
        if not can_approve():
            abort(403)
        pid = core.to_int(request.form.get("pid"))
        action = request.form.get("action")
        row = db.execute(f"""SELECT p.*, s.code FROM ops_payments p JOIN ops_stations s ON s.id=p.station_id
                             WHERE p.id=? AND {sql}""", (pid, *a)).fetchone()
        if not row:
            abort(404)
        if row["status"] != "pending":
            flash("This payment was already reviewed.", "error")
        elif row["submitted_by"] == u["id"]:
            flash("You submitted this payment — someone else must approve it (maker-checker).", "error")
        elif action in ("approve", "reject"):
            note = core.clean(request.form.get("note"), 300)
            if action == "reject" and not note:
                flash("Write why the payment is rejected.", "error")
                return redirect(url_for("ops.payments"))
            db.execute("UPDATE ops_payments SET status=?, reviewed_by=?, reviewed_at=?, review_note=? WHERE id=?",
                       ("approved" if action == "approve" else "rejected", u["id"], core.now_str(), note, pid))
            db.commit()
            core.audit("ops_payment_" + ("approved" if action == "approve" else "rejected"),
                       f"{row['code']} ₹{row['amount']:,.0f} ({row['reference'] or row['mode']})")
            flash(f"Payment ₹{row['amount']:,.0f} {'approved — dues reduced' if action == 'approve' else 'rejected'}.", "ok")
        return redirect(url_for("ops.payments", status=request.args.get("status", "pending")))
    status = request.args.get("status", "pending")
    st_filter = " AND p.status=?" if status in ("pending", "approved", "rejected") else ""
    rows = db.execute(
        f"""SELECT p.*, s.name AS station_name, s.code, s.state, a.full_name AS submitter, b.full_name AS reviewer
            FROM ops_payments p JOIN ops_stations s ON s.id=p.station_id
            LEFT JOIN users a ON a.id=p.submitted_by LEFT JOIN users b ON b.id=p.reviewed_by
            WHERE {sql} {st_filter} ORDER BY p.id DESC LIMIT 300""", (*a, *([status] if st_filter else []))).fetchall()
    sts = stations()
    m = money_by_station([s["id"] for s in sts])
    dues = sorted([dict(s=s, m=m[s["id"]]) for s in sts if m[s["id"]]["dues"] > 0], key=lambda x: -x["m"]["dues"])
    return render_template("ops/payments.html", rows=rows, status=status, dues=dues, approver=can_approve())


@bp.route("/payments/<int:pid>/proof")
@require(2)
def payment_proof(pid):
    sql, a = scope()
    row = core.get_db().execute(f"""SELECT p.* FROM ops_payments p JOIN ops_stations s ON s.id=p.station_id
                                    WHERE p.id=? AND {sql}""", (pid, *a)).fetchone()
    if not row or not row["proof"]:
        abort(404)
    return serve("ops_payments", row["proof"], DOC_EXT)


# ==========================================================================
# People (master panel), documents, KYC
# ==========================================================================
@bp.route("/people", methods=["GET", "POST"])
@require(2)
def people():
    u = me()
    db = core.get_db()
    if request.method == "POST":
        role = request.form.get("role")
        allowed = {"admin": OPS_ROLES, "ops_admin": ("staff", "franchise", "supervisor", "central"),
                   "central": ("staff", "franchise", "supervisor"),
                   "franchise": ("staff",)}.get(u["role"], ())
        if role not in allowed:
            abort(403)
        name = core.clean(request.form.get("full_name"), 100)
        username = core.clean(request.form.get("username"), 40)
        password = request.form.get("password") or ""
        station_id = core.to_int(request.form.get("station_id")) or None
        zone = ",".join(z for z in request.form.getlist("zone") if z in STATES)
        if station_id:
            station_or_404(station_id)       # must be a station this login may manage
        problem = None
        if not name or not core.USERNAME_RE.match(username):
            problem = "Enter a name and a login ID (3+ letters or numbers)."
        elif db.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
            problem = f"The login ID '{username}' is already taken."
        elif core.password_problem(password, username):
            problem = core.password_problem(password, username)
        elif role == "staff" and not station_id:
            problem = "Choose the station this staff member works at."
        elif role == "supervisor" and not zone:
            problem = "Choose at least one state for the supervisor's zone."
        if problem:
            flash(problem, "error")
            return redirect(url_for("ops.people"))
        cur = db.execute("""INSERT INTO users (username, full_name, password_hash, role, phone, station_id, zone,
                            default_password, created_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                         (username, name, core.generate_password_hash(password), role,
                          core.norm_phone(request.form.get("phone")), station_id if role == "staff" else None,
                          zone if role == "supervisor" else None, 1 if request.form.get("must_change") else 0, core.now_str()))
        db.commit()
        core.audit("user_created", f"{username} ({ROLE_LABELS[role]})")
        need = REQUIRED_DOCS.get(role)
        flash(f"Added {name} ({ROLE_LABELS[role]}). Login ID: {username}."
              + (f" Their login stays locked until {', '.join(DOC_TYPES[d] for d in need)} are uploaded." if need else ""),
              "ok")
        return redirect(url_for("ops.person", uid=cur.lastrowid))
    # list
    rows = []
    q = core.clean(request.args.get("q"), 60).lower()
    f_role = request.args.get("role", "")
    show_removed = request.args.get("removed") == "1"
    n_removed = 0
    for p in db.execute("""SELECT p.*, s.name AS station_name, s.state AS station_state, s.owner_id AS station_owner
                           FROM users p LEFT JOIN ops_stations s ON s.id=p.station_id
                           WHERE p.role IN ('staff','franchise','supervisor','central','ops_admin')
                           ORDER BY p.active DESC, p.role, p.full_name""").fetchall():
        try:
            visible_user(p["id"])
        except Exception:
            continue
        if bool(p["removed_at"]) != show_removed:
            n_removed += 1 if p["removed_at"] else 0
            continue
        if f_role and p["role"] != f_role:
            continue
        if q and q not in (p["full_name"] + " " + p["username"] + " " + (p["station_name"] or "")).lower():
            continue
        rows.append(dict(p=p, missing=missing_docs(p)))
    sts = stations()
    can_add = {"admin": OPS_ROLES, "ops_admin": ("staff", "franchise", "supervisor", "central"),
               "central": ("staff", "franchise", "supervisor"), "franchise": ("staff",)}.get(u["role"], ())
    return render_template("ops/people.html", rows=rows, stations=sts, can_add=can_add, STATES=STATES, q=q,
                           f_role=f_role, DOC_TYPES=DOC_TYPES, show_removed=show_removed,
                           n_removed=n_removed if not show_removed else len(rows))


@bp.route("/people/<int:uid>", methods=["GET", "POST"])
@require(1)
def person(uid):
    p = visible_user(uid)
    u = me()
    db = core.get_db()
    manage = can_manage_person(p)
    if request.method == "POST":
        action = request.form.get("action")
        if not manage:
            abort(403)
        if action == "save":
            name = core.clean(request.form.get("full_name"), 100) or p["full_name"]
            phone = core.norm_phone(request.form.get("phone"))
            station_id = core.to_int(request.form.get("station_id")) or p["station_id"]
            if p["role"] == "staff" and station_id != p["station_id"]:
                station_or_404(station_id)
            zone = ",".join(z for z in request.form.getlist("zone") if z in STATES) if p["role"] == "supervisor" else p["zone"]
            password = request.form.get("password") or ""
            if password and core.password_problem(password, p["username"]):
                flash(core.password_problem(password, p["username"]), "error")
                return redirect(url_for("ops.person", uid=uid))
            db.execute("UPDATE users SET full_name=?, phone=?, station_id=?, zone=? WHERE id=?",
                       (name, phone, station_id if p["role"] == "staff" else None, zone, uid))
            if password:
                core.set_password(uid, password, bool(request.form.get("must_change")) and uid != u["id"])
            db.commit()
            core.audit("user_updated", f"{p['username']}" + (": password" if password else ""))
            flash("Saved.", "ok")
        elif action == "temp_password" and uid != u["id"]:
            tmp = core.temp_password()
            core.set_password(uid, tmp, True)
            db.commit()
            core.audit("password_reset", f"{p['username']}: temporary password")
            flash(f"Temporary password for {p['full_name']}: {tmp} — share it privately. They choose their own when they sign in.", "ok")
            return redirect(url_for("ops.person", uid=uid))
        elif action == "remove" and can_remove_person(p) and not p["removed_at"]:
            owns = db.execute("SELECT name FROM ops_stations WHERE owner_id=? ORDER BY name", (uid,)).fetchall()
            if owns:
                flash(f"{p['full_name']} still owns: {', '.join(r['name'] for r in owns)}. "
                      "Give those stations to another owner first (open the station → Edit).", "error")
                return redirect(url_for("ops.person", uid=uid))
            reason = core.clean(request.form.get("reason"), 300)
            db.execute("UPDATE users SET active=0, removed_at=?, removed_by=?, removed_reason=? WHERE id=?",
                       (core.now_str(), u["id"], reason, uid))
            core.end_sessions(uid)
            db.commit()
            core.audit("user_removed", f"{p['username']} ({ROLE_LABELS.get(p['role'], p['role'])})" + (f": {reason}" if reason else ""))
            flash(f"{p['full_name']} was removed from the team. Their login is closed; attendance, sales and documents are kept.", "ok")
            return redirect(url_for("ops.people"))
        elif action == "restore" and can_remove_person(p) and p["removed_at"]:
            db.execute("UPDATE users SET active=1, removed_at=NULL, removed_by=NULL, removed_reason=NULL WHERE id=?", (uid,))
            db.commit()
            core.audit("user_restored", p["username"])
            flash(f"{p['full_name']} is back on the team and can log in again.", "ok")
        elif action in ("in", "out") and not p["removed_at"]:
            db.execute("UPDATE users SET active=? WHERE id=?", (1 if action == "in" else 0, uid))
            if action == "out":
                core.end_sessions(uid)
            db.commit()
            core.audit("user_updated", f"{p['username']}: {'IN (active)' if action == 'in' else 'OUT (suspended)'}")
            flash(f"{p['full_name']} is now {'IN — can log in' if action == 'in' else 'OUT — login suspended'}.", "ok")
        return redirect(url_for("ops.person", uid=uid))
    docs = db.execute("""SELECT d.*, a.full_name AS uploader, b.full_name AS reviewer FROM ops_documents d
                         LEFT JOIN users a ON a.id=d.uploaded_by LEFT JOIN users b ON b.id=d.reviewed_by
                         WHERE d.user_id=? ORDER BY d.id DESC""", (uid,)).fetchall()
    att = db.execute("SELECT * FROM ops_attendance WHERE user_id=? ORDER BY day DESC LIMIT 31", (uid,)).fetchall()
    owned = db.execute("SELECT * FROM ops_stations WHERE owner_id=? ORDER BY name", (uid,)).fetchall()
    return render_template("ops/person.html", p=p, docs=docs, att=att, owned=owned, manage=manage,
                           missing=missing_docs(p), stations=stations(), STATES=STATES, DOC_TYPES=DOC_TYPES,
                           ATTENDANCE=ATTENDANCE, verifier=level() >= 3, streak=leave_streak(uid, today()),
                           can_upload=_can_upload_for(p), can_remove=can_remove_person(p),
                           removed_by=(db.execute("SELECT full_name FROM users WHERE id=?", (p["removed_by"],)).fetchone() or [None])[0]
                           if p["removed_by"] else None)


def _can_upload_for(p):
    u = me()
    return u["id"] == p["id"] or level() >= 4 or (u["role"] == "franchise" and p["role"] == "staff"
                                                   and p["station_owner"] == u["id"]) or u["role"] == "supervisor"


@bp.route("/people/<int:uid>/documents", methods=["POST"])
@require(1)
def doc_upload(uid):
    p = visible_user(uid)
    if not _can_upload_for(p):
        abort(403)
    doc_type = request.form.get("doc_type") if request.form.get("doc_type") in DOC_TYPES else None
    if not doc_type:
        flash("Choose the document type.", "error")
    else:
        try:
            stored, original, size = save_upload(request.files.get("file"), "ops_docs", DOC_EXT, f"u{uid}-{doc_type}")
        except ValueError as e:
            flash(str(e), "error")
        else:
            db = core.get_db()
            db.execute("""INSERT INTO ops_documents (user_id, station_id, doc_type, stored, original, size, uploaded_by,
                          uploaded_at, note) VALUES (?,?,?,?,?,?,?,?,?)""",
                       (uid, p["station_id"], doc_type, stored, original, size, me()["id"], core.now_str(),
                        core.clean(request.form.get("note"), 300)))
            db.commit()
            core.audit("ops_document_uploaded", f"{p['username']}: {DOC_TYPES[doc_type]}")
            flash(f"{DOC_TYPES[doc_type]} uploaded." + (" Your login is now unlocked." if me()["id"] == uid
                                                        and not missing_docs(p) else ""), "ok")
    if me()["id"] == uid and missing_docs(p):
        return redirect(url_for("ops.locked"))
    if request.form.get("back") == "agreements":
        return redirect(url_for("ops.agreements") + f"#u{uid}")
    return redirect(url_for("ops.person", uid=uid) + "#docs") if me()["id"] != uid or not missing_docs(p) \
        else redirect(url_for("ops.locked"))


@bp.route("/documents/<int:did>")
@require(1)
def doc_file(did):
    row = core.get_db().execute("SELECT * FROM ops_documents WHERE id=?", (did,)).fetchone()
    if not row:
        abort(404)
    visible_user(row["user_id"])
    core.audit("ops_document_viewed", f"#{did}") if me()["id"] != row["user_id"] else None
    return serve("ops_docs", row["stored"], DOC_EXT, row["original"])


@bp.route("/documents/<int:did>/review", methods=["POST"])
@require(3)
def doc_review(did):
    db = core.get_db()
    row = db.execute("SELECT * FROM ops_documents WHERE id=?", (did,)).fetchone()
    if not row:
        abort(404)
    p = visible_user(row["user_id"])
    action = request.form.get("action")
    if action not in ("verified", "rejected"):
        abort(400)
    note = core.clean(request.form.get("note"), 300)
    if action == "rejected" and not note:
        flash("Write why the document is rejected (they will see it).", "error")
    else:
        db.execute("UPDATE ops_documents SET status=?, note=COALESCE(NULLIF(?, ''), note), reviewed_by=?, reviewed_at=? WHERE id=?",
                   (action, note, me()["id"], core.now_str(), did))
        db.commit()
        core.audit("ops_document_" + action, f"{p['username']}: {DOC_TYPES.get(row['doc_type'])}")
        flash("Document " + ("verified ✓" if action == "verified" else "rejected — their login locks until a new one is uploaded")
              + ".", "ok")
    return redirect(request.form.get("back") if core.safe_next(request.form.get("back"), "")
                    else url_for("ops.person", uid=p["id"]) + "#docs")


@bp.route("/agreements", methods=["GET", "POST"])
@require(2)
def agreements():
    u = me()
    db = core.get_db()
    if request.method == "POST":
        if level() < 4:
            abort(403)
        if request.form.get("action") == "delete_template":
            row = db.execute("SELECT * FROM ops_templates WHERE id=?", (core.to_int(request.form.get("tid")),)).fetchone()
            if row:
                try:
                    os.remove(os.path.join(P("ops_templates"), os.path.basename(row["stored"])))
                except OSError:
                    pass
                db.execute("DELETE FROM ops_templates WHERE id=?", (row["id"],))
                db.commit()
                flash("Template removed.", "ok")
            return redirect(url_for("ops.agreements"))
        kind = request.form.get("kind") if request.form.get("kind") in TEMPLATE_KINDS else "other"
        try:
            stored, original, _s = save_upload(request.files.get("file"), "ops_templates", TEMPLATE_EXT, f"tpl-{kind}")
        except ValueError as e:
            flash(str(e), "error")
        else:
            db.execute("INSERT INTO ops_templates (kind, title, stored, original, uploaded_by, uploaded_at) VALUES (?,?,?,?,?,?)",
                       (kind, core.clean(request.form.get("title"), 150) or TEMPLATE_KINDS[kind], stored, original,
                        u["id"], core.now_str()))
            db.commit()
            core.audit("ops_template_uploaded", TEMPLATE_KINDS[kind])
            flash("Template uploaded — franchise owners can download it now.", "ok")
        return redirect(url_for("ops.agreements"))
    templates = db.execute("SELECT * FROM ops_templates ORDER BY kind, id DESC").fetchall()
    repo = []
    if level() >= 3:
        f_state = request.args.get("state", "")
        f_type = request.args.get("type", "")
        f_status = request.args.get("status", "")
        sql, a = scope()
        rows = db.execute(
            f"""SELECT d.*, p.full_name, p.username, p.role, s.name AS station_name,
                       COALESCE(s.state, (SELECT state FROM ops_stations o WHERE o.owner_id=p.id LIMIT 1)) AS state
                FROM ops_documents d JOIN users p ON p.id=d.user_id
                LEFT JOIN ops_stations s ON s.id=COALESCE(d.station_id, p.station_id)
                ORDER BY d.id DESC LIMIT 1000""").fetchall()
        sup_states = set(zone_states(u)) if u["role"] == "supervisor" else None
        for r in rows:
            if sup_states is not None and r["state"] not in sup_states:
                continue
            if f_state and r["state"] != f_state:
                continue
            if f_type and r["doc_type"] != f_type:
                continue
            if f_status and r["status"] != f_status:
                continue
            repo.append(r)
        return render_template("ops/agreements.html", templates=templates, repo=repo, STATES=STATES,
                               DOC_TYPES=DOC_TYPES, TEMPLATE_KINDS=TEMPLATE_KINDS, f_state=f_state, f_type=f_type,
                               f_status=f_status)
    # franchise owner: own documents + every staff member's KYC / agreement, with upload right here
    docs_of = lambda uid: db.execute("SELECT * FROM ops_documents WHERE user_id=? ORDER BY id DESC", (uid,)).fetchall()
    mine = dict(p=u, docs=docs_of(u["id"]), missing=missing_docs(u), need=REQUIRED_DOCS.get(u["role"], []))
    staff = []
    for p in db.execute("""SELECT p.*, s.name AS station_name FROM users p JOIN ops_stations s ON s.id=p.station_id
                           WHERE p.role='staff' AND s.owner_id=? AND p.removed_at IS NULL
                           ORDER BY p.active DESC, s.name, p.full_name""", (u["id"],)):
        staff.append(dict(p=p, docs=docs_of(p["id"]), missing=missing_docs(p), need=REQUIRED_DOCS["staff"]))
    return render_template("ops/agreements.html", templates=templates, repo=None, STATES=STATES, DOC_TYPES=DOC_TYPES,
                           TEMPLATE_KINDS=TEMPLATE_KINDS, mine=mine, staff=staff)


@bp.route("/agreements/template/<int:tid>")
@require(1)
def template_file(tid):
    row = core.get_db().execute("SELECT * FROM ops_templates WHERE id=?", (tid,)).fetchone()
    if not row:
        abort(404)
    return serve("ops_templates", row["stored"], TEMPLATE_EXT, row["original"])


# ==========================================================================
# Attendance
# ==========================================================================
@bp.route("/attendance", methods=["GET", "POST"])
@require(1)
def attendance():
    u = me()
    db = core.get_db()
    d = core.parse_date(request.args.get("day")) or today()
    if request.method == "POST":
        action = request.form.get("action")
        ns = core.now_str()
        if action in ("check_in", "check_out"):          # staff marking themselves
            if u["role"] != "staff" or not u["station_id"]:
                abort(403)
            row = db.execute("SELECT * FROM ops_attendance WHERE user_id=? AND day=?", (u["id"], today())).fetchone()
            if action == "check_in" and not row:
                db.execute("""INSERT INTO ops_attendance (station_id, user_id, day, status, check_in, marked_by)
                              VALUES (?,?,?,?,?,?)""", (u["station_id"], u["id"], today(), "present", ns, u["id"]))
                flash(f"Checked in at {ns[11:16]}. Have a great day!", "ok")
            elif action == "check_in" and row and not row["check_in"]:
                db.execute("UPDATE ops_attendance SET status='present', check_in=? WHERE id=?", (ns, row["id"]))
                flash(f"Checked in at {ns[11:16]}.", "ok")
            elif action == "check_out" and row and row["check_in"] and not row["check_out"]:
                db.execute("UPDATE ops_attendance SET check_out=? WHERE id=?", (ns, row["id"]))
                flash(f"Checked out at {ns[11:16]}.", "ok")
            db.commit()
            return redirect(request.form.get("back") if core.safe_next(request.form.get("back"), "")
                            else url_for("ops.home"))
        if action == "mark":
            if u["role"] == "staff":
                abort(403)
            day = core.parse_date(request.form.get("day")) or today()
            if day > today():
                abort(400)
            n = 0
            for key, val in request.form.items():
                if not key.startswith("st_") or val not in ATTENDANCE:
                    continue
                pid = core.to_int(key[3:])
                person_row = db.execute("SELECT * FROM users WHERE id=? AND role='staff'", (pid,)).fetchone()
                if not person_row or not person_row["station_id"]:
                    continue
                sql, a = scope()
                st = db.execute(f"SELECT s.* FROM ops_stations s WHERE s.id=? AND {sql}",
                                (person_row["station_id"], *a)).fetchone()
                if not st or not can_run_station(st):
                    continue
                db.execute("""INSERT INTO ops_attendance (station_id, user_id, day, status, marked_by, note)
                              VALUES (?,?,?,?,?,?) ON CONFLICT(user_id, day) DO UPDATE SET status=excluded.status,
                              marked_by=excluded.marked_by""",
                           (st["id"], pid, day, val, u["id"], None))
                n += 1
            db.commit()
            flash(f"Attendance saved for {n} staff.", "ok")
            return redirect(url_for("ops.attendance", day=day))
        abort(400)
    sql, a = scope()
    staff = db.execute(
        f"""SELECT p.*, s.name AS station_name, s.city, s.state FROM users p JOIN ops_stations s ON s.id=p.station_id
            WHERE p.role='staff' AND p.active=1 AND {sql} ORDER BY s.state, s.name, p.full_name""", a).fetchall()
    att = {r["user_id"]: r for r in db.execute("SELECT * FROM ops_attendance WHERE day=?", (d,))}
    rows = [dict(p=p, a=att.get(p["id"]), streak=leave_streak(p["id"], d)) for p in staff]
    summary = {k: sum(1 for r in rows if r["a"] and r["a"]["status"] == k) for k in ATTENDANCE}
    summary["unmarked"] = sum(1 for r in rows if not r["a"])
    station_days = []
    for s in stations():
        dd = db.execute("SELECT * FROM ops_station_days WHERE station_id=? AND day=?", (s["id"], d)).fetchone()
        station_days.append(dict(s=s, d=dd, status=station_status(s, d)))
    return render_template("ops/attendance.html", rows=rows, day=d, summary=summary, ATTENDANCE=ATTENDANCE,
                           station_days=station_days, can_mark=u["role"] != "staff")


# ==========================================================================
# Inventory
# ==========================================================================
def loc_label(loc, names):
    if loc.startswith("st:"):
        return names.get(int(loc[3:]), f"Station #{loc[3:]}")
    return {"warehouse": "🏬 Warehouse", "repair": "🔧 In repair", "scrap": "🗑 Scrapped", "supplier": "Supplier"}.get(loc, loc)


@bp.route("/inventory", methods=["GET", "POST"])
@require(2)
def inventory():
    u = me()
    db = core.get_db()
    all_st = db.execute("SELECT id, name, code, state FROM ops_stations ORDER BY name").fetchall()
    names = {s["id"]: f"{s['name']} ({s['code']})" for s in all_st}
    if request.method == "POST":
        if level() < 4:
            abort(403)
        if request.form.get("action") == "add_item":
            name = core.clean(request.form.get("name"), 60)
            if name and not db.execute("SELECT 1 FROM ops_items WHERE name=?", (name,)).fetchone():
                db.execute("INSERT INTO ops_items (name) VALUES (?)", (name,))
                db.commit()
                flash(f"Item “{name}” added.", "ok")
            return redirect(url_for("ops.inventory"))
        kind = request.form.get("kind")
        if kind not in STOCK_MOVES:
            abort(400)
        _label, frm, to = STOCK_MOVES[kind]
        frm = frm or request.form.get("from_loc", "")
        to = to or request.form.get("to_loc", "")
        item = db.execute("SELECT * FROM ops_items WHERE id=?", (core.to_int(request.form.get("item_id")),)).fetchone()
        qty = core.to_int(request.form.get("qty"))
        valid = lambda loc: loc in ("warehouse", "repair", "scrap", "supplier") or (
            loc.startswith("st:") and loc[3:].isdigit() and int(loc[3:]) in names)
        if not item or qty <= 0 or not valid(frm) or not valid(to) or frm == to:
            flash("Choose the item, a quantity and both places.", "error")
            return redirect(url_for("ops.inventory"))
        if frm != "supplier" and stock_at().get((item["id"], frm), 0) < qty:
            flash(f"Only {max(stock_at().get((item['id'], frm), 0), 0)} {item['name']} at {loc_label(frm, names)}.", "error")
            return redirect(url_for("ops.inventory"))
        db.execute("""INSERT INTO ops_stock_moves (item_id, qty, from_loc, to_loc, kind, note, by_user, at)
                      VALUES (?,?,?,?,?,?,?,?)""", (item["id"], qty, frm, to, kind, core.clean(request.form.get("note"), 300),
                                                   u["id"], core.now_str()))
        if frm.startswith("st:"):   # fewer devices there: keep the faulty count possible
            sid = int(frm[3:])
            left = stock_at().get((item["id"], frm), 0)
            db.execute("UPDATE ops_station_faulty SET faulty=MIN(faulty, ?) WHERE station_id=? AND item_id=?",
                       (max(left, 0), sid, item["id"]))
        db.commit()
        core.audit("ops_stock_move", f"{qty} × {item['name']}: {loc_label(frm, names)} → {loc_label(to, names)}")
        flash(f"{qty} × {item['name']}: {loc_label(frm, names)} → {loc_label(to, names)}.", "ok")
        return redirect(url_for("ops.inventory"))
    items = db.execute("SELECT * FROM ops_items ORDER BY id").fetchall()
    stock = stock_at()
    vis = stations()
    vis_ids = [s["id"] for s in vis]
    faulty = {(r["station_id"], r["item_id"]): r["faulty"] for r in db.execute("SELECT * FROM ops_station_faulty")}
    summary = []
    for it in items:
        dep = sum(max(stock.get((it["id"], f"st:{i}"), 0), 0) for i in vis_ids)
        bad = sum(min(faulty.get((i, it["id"]), 0), max(stock.get((it["id"], f"st:{i}"), 0), 0)) for i in vis_ids)
        wh = max(stock.get((it["id"], "warehouse"), 0), 0)
        rep = max(stock.get((it["id"], "repair"), 0), 0)
        summary.append(dict(item=it, warehouse=wh, repair=rep, deployed=dep, faulty=bad, working=dep - bad,
                            total=(wh + rep + dep) if level() >= 4 else None))
    per_station = []
    for s in vis:
        cells = []
        for it in items:
            n = max(stock.get((it["id"], f"st:{s['id']}"), 0), 0)
            cells.append(dict(n=n, faulty=min(faulty.get((s["id"], it["id"]), 0), n)))
        if any(c["n"] for c in cells):
            per_station.append(dict(s=s, cells=cells))
    moves = []
    if level() >= 3:
        moves = db.execute("""SELECT m.*, i.name AS item_name, u.full_name AS by_name FROM ops_stock_moves m
                              JOIN ops_items i ON i.id=m.item_id LEFT JOIN users u ON u.id=m.by_user
                              ORDER BY m.id DESC LIMIT 60""").fetchall()
    return render_template("ops/inventory.html", items=items, summary=summary, per_station=per_station, moves=moves,
                           names=names, loc_label=loc_label, all_st=all_st, STOCK_MOVES=STOCK_MOVES, manage=level() >= 4)


# ==========================================================================
# Tickets
# ==========================================================================
@bp.route("/tickets", methods=["GET", "POST"])
@require(1)
def tickets():
    u = me()
    db = core.get_db()
    if request.method == "POST":
        sid = core.to_int(request.form.get("station_id"))
        st = station_or_404(sid)
        if u["role"] == "staff" and u["station_id"] != sid:
            abort(403)
        cat = request.form.get("category") if request.form.get("category") in TICKET_CATS else None
        title = core.clean(request.form.get("title"), 150)
        if not cat or not title:
            flash("Choose the issue type and write a short title.", "error")
            return redirect(url_for("ops.tickets"))
        photo = None
        f = request.files.get("photo")
        if f and f.filename:
            try:
                photo, _o, _s = save_upload(f, "ops_tickets", {k: v for k, v in DOC_EXT.items() if k != "pdf"}, f"t{sid}")
            except ValueError as e:
                flash(str(e), "error")
                return redirect(url_for("ops.tickets"))
        cur = db.execute("""INSERT INTO ops_tickets (station_id, category, title, description, priority, photo, raised_by,
                            raised_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                         (sid, cat, title, core.clean(request.form.get("description"), 3000),
                          "urgent" if request.form.get("priority") == "urgent" else "normal", photo, u["id"],
                          core.now_str(), core.now_str()))
        db.commit()
        flash(f"Ticket #{cur.lastrowid} raised for {st['name']}. Supervisors and the central team can see it now.", "ok")
        return redirect(url_for("ops.ticket", tid=cur.lastrowid))
    sql, a = scope()
    status = request.args.get("status", "active")
    cat = request.args.get("category", "")
    where = " AND t.status IN ('open','in_progress')" if status == "active" else (
        " AND t.status=?" if status in TICKET_STATUS else "")
    args = list(a) + ([status] if status in TICKET_STATUS else [])
    if cat in TICKET_CATS:
        where += " AND t.category=?"
        args.append(cat)
    rows = db.execute(f"""SELECT t.*, s.name AS station_name, s.city, s.state, x.full_name AS raiser,
                                 (SELECT COUNT(*) FROM ops_ticket_updates up WHERE up.ticket_id=t.id) AS n_updates
                          FROM ops_tickets t JOIN ops_stations s ON s.id=t.station_id LEFT JOIN users x ON x.id=t.raised_by
                          WHERE {sql} {where} ORDER BY (t.status IN ('open','in_progress')) DESC,
                          (t.priority='urgent') DESC, t.id DESC LIMIT 300""", args).fetchall()
    counts = {r["status"]: r["n"] for r in db.execute(
        f"SELECT t.status, COUNT(*) n FROM ops_tickets t JOIN ops_stations s ON s.id=t.station_id WHERE {sql} GROUP BY t.status", a)}
    return render_template("ops/tickets.html", rows=rows, status=status, cat=cat, counts=counts, stations=stations(),
                           TICKET_CATS=TICKET_CATS, TICKET_STATUS=TICKET_STATUS)


@bp.route("/tickets/<int:tid>", methods=["GET", "POST"])
@require(1)
def ticket(tid):
    db = core.get_db()
    sql, a = scope()
    t = db.execute(f"""SELECT t.*, s.name AS station_name, s.code, s.city, s.state, s.owner_id, x.full_name AS raiser
                       FROM ops_tickets t JOIN ops_stations s ON s.id=t.station_id LEFT JOIN users x ON x.id=t.raised_by
                       WHERE t.id=? AND {sql}""", (tid, *a)).fetchone()
    if not t:
        abort(404)
    u = me()
    if request.method == "POST":
        text = core.clean(request.form.get("text"), 3000)
        new_status = request.form.get("status") if request.form.get("status") in TICKET_STATUS else None
        if new_status and level() < 3 and not (new_status == "closed" and t["raised_by"] == u["id"]):
            new_status = None              # station side can comment, and close their own ticket
        if new_status == t["status"]:
            new_status = None
        if not text and not new_status:
            flash("Write an update or change the status.", "error")
            return redirect(url_for("ops.ticket", tid=tid))
        db.execute("INSERT INTO ops_ticket_updates (ticket_id, user_id, text, status, at) VALUES (?,?,?,?,?)",
                   (tid, u["id"], text, new_status, core.now_str()))
        if new_status:
            db.execute("UPDATE ops_tickets SET status=?, updated_at=?, resolved_at=? WHERE id=?",
                       (new_status, core.now_str(), core.now_str() if new_status in ("resolved", "closed") else None, tid))
        else:
            db.execute("UPDATE ops_tickets SET updated_at=? WHERE id=?", (core.now_str(), tid))
        db.commit()
        flash("Update added.", "ok")
        return redirect(url_for("ops.ticket", tid=tid))
    updates = db.execute("""SELECT up.*, x.full_name, x.role FROM ops_ticket_updates up LEFT JOIN users x ON x.id=up.user_id
                            WHERE ticket_id=? ORDER BY up.id""", (tid,)).fetchall()
    return render_template("ops/ticket.html", t=t, updates=updates, TICKET_STATUS=TICKET_STATUS,
                           can_status=level() >= 3, can_close=t["raised_by"] == u["id"])


@bp.route("/tickets/<int:tid>/photo")
@require(1)
def ticket_photo(tid):
    sql, a = scope()
    t = core.get_db().execute(f"""SELECT t.photo FROM ops_tickets t JOIN ops_stations s ON s.id=t.station_id
                                  WHERE t.id=? AND {sql}""", (tid, *a)).fetchone()
    if not t or not t["photo"]:
        abort(404)
    return serve("ops_tickets", t["photo"], DOC_EXT)


# ==========================================================================
# Broadcasts
# ==========================================================================
@bp.route("/broadcasts", methods=["GET", "POST"])
@require(1)
def broadcasts():
    u = me()
    db = core.get_db()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "read":
            bid = core.to_int(request.form.get("bid"))
            db.execute("INSERT OR IGNORE INTO ops_broadcast_reads (broadcast_id, user_id, read_at) VALUES (?,?,?)",
                       (bid, u["id"], core.now_str()))
            db.commit()
            if request.headers.get("X-Requested-With") == "fetch":
                return jsonify(ok=True)
            return redirect(url_for("ops.broadcasts"))
        if level() < 3:
            abort(403)
        title = core.clean(request.form.get("title"), 150)
        body = core.clean(request.form.get("body"), 4000)
        kind = request.form.get("kind") if request.form.get("kind") in BROADCAST_KINDS else "general"
        scope_kind = request.form.get("scope")
        value = core.clean(request.form.get("scope_value_" + (scope_kind or "")), 80)
        audience = request.form.get("audience") if request.form.get("audience") in ("all", "franchise", "staff") else "all"
        ok_scope = False
        if scope_kind == "all" and level() >= 4:
            ok_scope, value = True, None
        elif scope_kind == "region" and value in REGIONS and level() >= 4:
            ok_scope = True
        elif scope_kind == "state" and value in STATES and (level() >= 4 or value in zone_states(u)):
            ok_scope = True
        elif scope_kind == "station" and value.isdigit():
            station_or_404(int(value))
            ok_scope = True
        if not title or not body or not ok_scope:
            flash("Write a title and message and choose who should get it.", "error")
            return redirect(url_for("ops.broadcasts"))
        db.execute("""INSERT INTO ops_broadcasts (title, body, kind, scope, scope_value, audience, created_by, created_at)
                      VALUES (?,?,?,?,?,?,?,?)""", (title, body, kind, scope_kind, value, audience, u["id"], core.now_str()))
        db.commit()
        core.audit("ops_broadcast", f"{title} → {scope_kind} {value or ''} ({audience})")
        flash("Broadcast sent. It shows on everyone's dashboard straight away.", "ok")
        return redirect(url_for("ops.broadcasts"))
    items = my_broadcasts(u, 100)
    sent = []
    if level() >= 3:
        recipients = db.execute("SELECT * FROM users WHERE role IN ('franchise','staff') AND active=1").fetchall()
        places = {r["id"]: user_places(r) for r in recipients}
        for b in db.execute("""SELECT b.*, x.full_name AS sender,
                                      (SELECT COUNT(*) FROM ops_broadcast_reads r WHERE r.broadcast_id=b.id) AS reads
                               FROM ops_broadcasts b LEFT JOIN users x ON x.id=b.created_by
                               WHERE b.created_by=? OR ?>=4 ORDER BY b.id DESC LIMIT 50""", (u["id"], level())):
            n = sum(1 for r in recipients if broadcast_matches(b, r, places[r["id"]]))
            sent.append(dict(b=b, recipients=n))
    return render_template("ops/broadcasts.html", items=items, sent=sent, BROADCAST_KINDS=BROADCAST_KINDS,
                           STATES=STATES, REGIONS=REGIONS, zone=zone_states(u), stations=stations(),
                           compose=level() >= 3)


# ==========================================================================
# Reports, month-end export, settings
# ==========================================================================
@bp.route("/reports")
@require(2)
def reports():
    db = core.get_db()
    month = request.args.get("month") or core.now().strftime("%Y-%m")
    try:
        start = datetime.strptime(month + "-01", "%Y-%m-%d")
    except ValueError:
        start = core.now().replace(day=1)
        month = start.strftime("%Y-%m")
    end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    s_day, e_day = start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")
    sts = stations()
    ids = [s["id"] for s in sts]
    m = money_by_station(ids, s_day, e_day)
    rows = [dict(s=s, m=m[s["id"]]) for s in sts]

    def group(key):
        out = {}
        for r in rows:
            g_ = out.setdefault(r["s"][key], dict(name=r["s"][key], n=0, gross=0.0, share=0.0, expenses=0.0, net=0.0,
                                                 dues=0.0, approved=0.0))
            g_["n"] += 1
            for f in ("gross", "share", "expenses", "net", "dues", "approved"):
                g_[f] += r["m"][f]
        return sorted(out.values(), key=lambda x: -x["gross"])
    daily = db.execute(f"""SELECT day, SUM(gross) g, SUM(share_amount) sh FROM ops_sales
                           WHERE day BETWEEN ? AND ? AND station_id IN ({','.join('?' * len(ids)) or 'NULL'})
                           GROUP BY day ORDER BY day""", (s_day, e_day, *ids)).fetchall()
    sql, a = scope()
    agreements_ = dict(
        franchise_total=db.execute("SELECT COUNT(*) FROM users WHERE role='franchise' AND active=1").fetchone()[0],
        franchise_signed=db.execute("""SELECT COUNT(DISTINCT user_id) FROM ops_documents
                                       WHERE doc_type='franchise_agreement' AND status<>'rejected'""").fetchone()[0],
        staff_total=db.execute(f"""SELECT COUNT(*) FROM users p JOIN ops_stations s ON s.id=p.station_id
                                   WHERE p.role='staff' AND p.active=1 AND {sql}""", a).fetchone()[0],
        staff_ok=db.execute(f"""SELECT COUNT(*) FROM users p JOIN ops_stations s ON s.id=p.station_id
                                WHERE p.role='staff' AND p.active=1 AND {sql}
                                AND EXISTS (SELECT 1 FROM ops_documents d WHERE d.user_id=p.id AND d.doc_type='aadhaar' AND d.status<>'rejected')
                                AND EXISTS (SELECT 1 FROM ops_documents d WHERE d.user_id=p.id AND d.doc_type='staff_agreement' AND d.status<>'rejected')""",
                             a).fetchone()[0])
    tot = {f: money(sum(r["m"][f] for r in rows)) for f in ("gross", "share", "expenses", "net", "dues", "approved")}
    return render_template("ops/reports.html", month=month, month_label=start.strftime("%B %Y"), rows=sorted(rows, key=lambda r: -r["m"]["gross"]),
                           by_state=group("state"), by_region=group("region"), by_channel=group("channel"), daily=daily,
                           tot=tot, agreements=agreements_, CHANNELS=CHANNELS, can_export=me()["role"] in ("admin", "ops_admin"))


@bp.route("/reports/month-end.xlsx")
@require(5)
def month_end():
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    db = core.get_db()
    month = request.args.get("month") or core.now().strftime("%Y-%m")
    try:
        start = datetime.strptime(month + "-01", "%Y-%m-%d")
    except ValueError:
        abort(400)
    end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    s_day, e_day = start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")
    sts = db.execute("""SELECT s.*, u.full_name AS owner_name FROM ops_stations s LEFT JOIN users u ON u.id=s.owner_id
                        ORDER BY s.state, s.name""").fetchall()
    ids = [s["id"] for s in sts]
    m = money_by_station(ids, s_day, e_day)
    wb = Workbook()
    head_font, fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="3B1F52")

    def sheet(title, header, rows, first=False):
        ws = wb.active if first else wb.create_sheet()
        ws.title = title
        ws.append(header)
        for c in ws[1]:
            c.font, c.fill = head_font, fill
        for r in rows:
            ws.append([safe_cell(v) for v in r])
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = min(40, max(10, max(len(str(c.value or "")) for c in col) + 2))
        ws.freeze_panes = "A2"
    days_open = {r["station_id"]: r["n"] for r in db.execute(
        "SELECT station_id, COUNT(*) n FROM ops_station_days WHERE day BETWEEN ? AND ? AND opened_at IS NOT NULL GROUP BY station_id",
        (s_day, e_day))}
    sheet("Summary", ["Code", "Station", "Channel", "City", "State", "Region", "Owner", "Share %", "Days open",
                      "Customers", "Gross sales", "DA share", "Expenses", "Net margin (owner)", "Payments approved",
                      "Dues outstanding (today)"],
          [[s["code"], s["name"], CHANNELS.get(s["channel"]), s["city"], s["state"], s["region"], s["owner_name"],
            s["share_pct"], days_open.get(s["id"], 0), m[s["id"]]["customers"], m[s["id"]]["gross"], m[s["id"]]["share"],
            m[s["id"]]["expenses"], m[s["id"]]["net"], m[s["id"]]["approved"], m[s["id"]]["dues"]] for s in sts], first=True)
    sheet("Daily sales", ["Date", "Code", "Station", "State", "Gross", "Customers", "Share %", "DA share", "Note"],
          [[r["day"], r["code"], r["name"], r["state"], r["gross"], r["customers"], r["share_pct"], r["share_amount"], r["note"]]
           for r in db.execute("""SELECT x.*, s.code, s.name, s.state FROM ops_sales x JOIN ops_stations s ON s.id=x.station_id
                                  WHERE day BETWEEN ? AND ? ORDER BY day, s.name""", (s_day, e_day))])
    sheet("Payments", ["Paid on", "Code", "Station", "Amount", "Mode", "Reference", "Status", "Submitted by", "Reviewed by",
                       "Reviewed at", "Review note"],
          [[r["paid_on"], r["code"], r["name"], r["amount"], r["mode"], r["reference"], r["status"], r["a"], r["b"],
            r["reviewed_at"], r["review_note"]]
           for r in db.execute("""SELECT p.*, s.code, s.name, x.full_name a, y.full_name b FROM ops_payments p
                                  JOIN ops_stations s ON s.id=p.station_id LEFT JOIN users x ON x.id=p.submitted_by
                                  LEFT JOIN users y ON y.id=p.reviewed_by WHERE paid_on BETWEEN ? AND ? ORDER BY paid_on""",
                               (s_day, e_day))])
    sheet("Expenses", ["Date", "Code", "Station", "Category", "Amount", "Note"],
          [[r["day"], r["code"], r["name"], r["category"], r["amount"], r["note"]]
           for r in db.execute("""SELECT e.*, s.code, s.name FROM ops_expenses e JOIN ops_stations s ON s.id=e.station_id
                                  WHERE day BETWEEN ? AND ? ORDER BY day""", (s_day, e_day))])
    sheet("Attendance", ["Staff", "Login", "Station", "Present", "Half day", "Leave", "Absent"],
          [[r["full_name"], r["username"], r["sname"], r["p"], r["h"], r["l"], r["a"]]
           for r in db.execute("""SELECT u.full_name, u.username, s.name sname,
                                     SUM(a.status='present') p, SUM(a.status='half_day') h, SUM(a.status='leave') l,
                                     SUM(a.status='absent') a
                                  FROM ops_attendance a JOIN users u ON u.id=a.user_id LEFT JOIN ops_stations s ON s.id=a.station_id
                                  WHERE a.day BETWEEN ? AND ? GROUP BY a.user_id ORDER BY s.name, u.full_name""",
                               (s_day, e_day))])
    sheet("Closures", ["Code", "Station", "Type", "From", "To", "Reason", "Will reopen", "Reopen date", "Logged by"],
          [[r["code"], r["name"], CLOSURE_KINDS.get(r["kind"]), r["start_day"], r["end_day"], r["reason"],
            "Yes" if r["will_reopen"] else "No", r["reopen_day"], r["by_name"]]
           for r in db.execute("""SELECT c.*, s.code, s.name, u.full_name by_name FROM ops_closures c
                                  JOIN ops_stations s ON s.id=c.station_id LEFT JOIN users u ON u.id=c.created_by
                                  WHERE c.start_day<=? AND (c.end_day IS NULL OR c.end_day>=?) ORDER BY c.start_day""",
                               (e_day, s_day))])
    sheet("Tickets", ["#", "Code", "Station", "Category", "Title", "Priority", "Status", "Raised", "Resolved"],
          [[r["id"], r["code"], r["name"], r["category"], r["title"], r["priority"], r["status"], r["raised_at"],
            r["resolved_at"]]
           for r in db.execute("""SELECT t.*, s.code, s.name FROM ops_tickets t JOIN ops_stations s ON s.id=t.station_id
                                  WHERE substr(t.raised_at,1,10) BETWEEN ? AND ? ORDER BY t.id""", (s_day, e_day))])
    stock = stock_at()
    items = db.execute("SELECT * FROM ops_items ORDER BY id").fetchall()
    faulty = {(r["station_id"], r["item_id"]): r["faulty"] for r in db.execute("SELECT * FROM ops_station_faulty")}
    sheet("Devices (today)", ["Location"] + [f"{it['name']} (working/total)" for it in items],
          [["Warehouse"] + [max(stock.get((it["id"], "warehouse"), 0), 0) for it in items],
           ["In repair"] + [max(stock.get((it["id"], "repair"), 0), 0) for it in items]] +
          [[f"{s['name']} ({s['code']})"] + [
              f"{max(stock.get((it['id'], 'st:%d' % s['id']), 0), 0) - faulty.get((s['id'], it['id']), 0)}/"
              f"{max(stock.get((it['id'], 'st:%d' % s['id']), 0), 0)}" for it in items] for s in sts])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    core.audit("export", f"month-end report {month}")
    return send_file(buf, as_attachment=True, download_name=f"divya-anubhuti-month-end-{month}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@bp.route("/settings", methods=["GET", "POST"])
@require(5)
def settings():
    db = core.get_db()
    keys = ("upi_id", "payment_note", "default_share_franchise", "default_share_b2b", "default_share_direct")
    if request.method == "POST":
        for k in keys:
            db.execute("INSERT INTO ops_settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (k, core.clean(request.form.get(k), 500)))
        db.commit()
        core.audit("ops_settings_saved")
        flash("Settings saved.", "ok")
        return redirect(url_for("ops.settings"))
    return render_template("ops/settings.html", s={k: setting(k) for k in keys}, DEFAULT_SHARE=default_shares())
