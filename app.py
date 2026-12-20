"""
Divyanubhuti - Franchise Sales CRM
Flask + SQLite. No licence fees, no per-user charges.

Run locally:   python app.py        then open http://localhost:5000
First start:   the CRM asks you to create the Admin login (with a one-time
               setup code from data/SETUP-CODE.txt) - there is no default password.
Production:    see DEPLOY.md (gunicorn / Docker / PythonAnywhere, HTTPS, backups).

Roles
  admin   - creates team logins, allots leads, assigns transfers, sees everything
  stage1  - "First Impression" team: training first, then first calls, qualification, transfer
  stage2  - "Closing Team": works transferred leads through to conversion & payment
  stage3  - "Field Meetings": only in-person meetings / site visits booked for them
"""
import csv
import io
import json
import logging
import os
import random
import re
import secrets
import shutil
import sqlite3
import threading
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import (Flask, Response, abort, flash, g, jsonify, redirect,
                   render_template, request, send_file, session, url_for)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

import ops
import operations
import opportunities  # noqa: E402,F401  (adds its routes to the Operations blueprint)
import sop_io
import training as T

# ==========================================================================
# Settings - change these lists to match how the team works
# ==========================================================================
ROLES = {"admin": "Super Admin", "bd_admin": "Business Dev. Admin", "stage1": "First Impression", "stage2": "Closing Team",
         "stage3": "Field Meetings"}
SALES_ROLES = ("stage1", "stage2", "stage3")
SALES_ADMINS = ("admin", "bd_admin")     # run the Business development area (Super Admin + its own admin)
RECORDING_MANAGERS = ("admin", "bd_admin", "ops_admin", "central")   # may switch call recording on / off per person
TEAM_VIEWERS = SALES_ADMINS + ("stage2",)  # may watch what Category 1, 2 and 3 are doing (Category 2 read-only)
# The three separate teams. The login page shows these first; a login only works on its own team's page.
TEAMS = {
    "ops": dict(title="Operations team", icon="📍", sub="Stations, franchise owners, staff, attendance, billing, devices, tickets",
                roles=("ops_admin", "central", "supervisor", "franchise", "staff")),
    "bd": dict(title="Business development", icon="📞", sub="Calls, follow-ups, closing and field meetings with franchise leads",
               roles=("bd_admin", "stage1", "stage2", "stage3")),
    "admin": dict(title="Super Admin", icon="🛡️", sub="Owner: all three areas, every login, security and backups", roles=("admin",)),
}
ROLE_CATEGORY = {"stage1": "Category 1", "stage2": "Category 2", "stage3": "Category 3"}


def team_of(role):
    return next((k for k, t in TEAMS.items() if role in t["roles"]), None)
FIELD_KINDS = ["Physical meeting", "Site visit", "Agreement signing", "Centre inspection"]
FIELD_OUTCOMES = {"met": "Met the client", "not_met": "Client not available", "rescheduled": "Rescheduled",
                  "cancelled": "Cancelled"}
FIELD_NEXT = ["Ready to sign / pay", "Send proposal", "Needs another meeting", "Wants to see a live centre",
              "Thinking — follow up", "Not interested"]

PHASES = {"stage1": "First Impression", "transfer": "Awaiting closer",
          "stage2": "Closing", "won": "Converted", "lost": "Closed"}

# Call results. These three are "not reached" and are retried automatically (minutes).
RETRY_MINUTES = {"Busy": 60, "No answer": 120, "Switched off": 180}
MAX_RETRIES = 6            # after this many misses in a row, retry next morning
CALL_RESULTS = ["Connected", "Busy", "No answer", "Switched off",
                "Call back later", "Not interested", "Wrong number"]
REACHED = ("Connected", "Call back later")

TEMPERATURES = ["Cold", "Normal", "Hot", "Very Important", "Premium"]
BUDGETS = ["1–2 Lakh", "2–3 Lakh", "3–4 Lakh", "4–5 Lakh", "5 Lakh+"]
FLAGS = {  # field: (label, icon)
    "has_location": ("Has location", "📍"),
    "funds_ready": ("Funds ready", "💰"),
    "has_vr": ("Has VR setup", "🥽"),
    "has_station": ("Has station", "🏪"),
}
LOCATION_TYPES = ["Temple", "Fort", "Adventure park", "Gaming zone", "Ropeway",
                  "Museum", "Aquarium", "Snow park", "Hotel / Restaurant",
                  "Mall / Market", "Tourist spot", "Other"]
SOURCES = ["Referral", "Instagram", "Facebook", "Website", "Walk-in at centre",
           "Event / Expo", "Cold call", "Other"]
NEXT_ACTIONS = ["Call", "Google Meet", "Physical meeting", "Site visit", "WhatsApp follow-up"]
MEETING_TYPES = ("Google Meet", "Physical meeting", "Site visit")

STAGE1_STATUSES = ["Follow-up", "Interested"]
STAGE2_STATUSES = ["Received", "Meeting scheduled", "Meeting done", "Site visit",
                   "Proposal sent", "Negotiation", "Agreement"]

FRANCHISE_MODELS = {  # name: price (None = type the amount)
    "Model 01 – ₹3 Lakh (4 VR + 4 chairs)": 300000,
    "Model 02 – ₹5 Lakh (7 VR + 7 chairs)": 500000,
    "Custom deal": None,
}
PAYMENT_MODES = ["UPI", "Bank transfer", "Cheque", "Cash", "Card", "Other"]
SETUP_CHECKLIST = [
    ("agreement", "Agreement signed"),
    ("permission", "Location permission received"),
    ("space", "Space ready (min 10 × 8 ft)"),
    ("vr", "VR headsets delivered"),
    ("chairs", "360° rotating chairs delivered"),
    ("cctv", "CCTV installed"),
    ("branding", "Branding, flex & staff T-shirts"),
    ("training", "Partner staff training done"),
    ("app", "App & dashboard access given"),
    ("live", "Centre is live 🎉"),
]

APP_VERSION = "1.0.0"

# India Standard Time (UTC+5:30). Hosting servers usually run on UTC.
TZ = timezone(timedelta(minutes=int(os.environ.get("CRM_TZ_OFFSET_MINUTES", "330"))))

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("CRM_DATA_DIR", os.path.join(BASE_DIR, "data"))
REC_DIR = os.path.join(DATA_DIR, "recordings")
os.makedirs(REC_DIR, exist_ok=True)
SOP_DIR = os.path.join(DATA_DIR, "sop")          # PDFs, videos, etc. uploaded for the SOP
os.makedirs(SOP_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "crm.db")


def _secret_key():
    if os.environ.get("CRM_SECRET_KEY"):
        return os.environ["CRM_SECRET_KEY"]
    path = os.path.join(DATA_DIR, "secret.key")
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    with open(path) as f:
        return f.read().strip()


def _env_flag(name, default="0"):
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


IS_HTTPS = _env_flag("CRM_HTTPS")                 # set to 1 when the site is served over https (always in production)
# Demo mode (laptop only): pick a role on the login page and go in without a password; no forced
# password change. Never active on a site served over https, whatever the setting says.
DEMO_MODE = _env_flag("CRM_DEMO") and not IS_HTTPS
DEMO_ROLES = [  # (role, title, what they do, preferred demo login IDs)
    ("admin", "Super Admin", "Owner: all three areas, every login, security, backups", ("admin",)),
    ("ops_admin", "Operations Admin", "Head of Operations: everything in Operations", ("opsadmin",)),
    ("bd_admin", "Business Dev. Admin", "Head of calls: leads, allotment, transfers, team, reports", ("bdadmin",)),
    ("central", "Central team", "All stations pan-India, approvals, opportunities", ("kavita",)),
    ("supervisor", "Supervisor", "Stations in their states, approvals, tickets", ("arjun", "meera")),
    ("franchise", "Franchise owner", "Own stations: sales, dues, staff", ("suresh", "anita", "deepak")),
    ("staff", "Station staff", "Check-in, station open / close, training", ("rohit", "pinky", "amit")),
    ("stage1", "Category 1 · First Impression", "Calls new leads, qualifies, transfers", ("pooja", "rahul")),
    ("stage2", "Category 2 · Closing Team", "Meetings and closing transferred leads", ("neha", "vikram")),
    ("stage3", "Category 3 · Field meetings", "In-person meetings with GPS check-in", ("farhan", "ravi")),
]
BACKUP_DIR = os.path.join(DATA_DIR, "backups")
LOG_DIR = os.path.join(DATA_DIR, "logs")
os.makedirs(BACKUP_DIR, exist_ok=True)
os.makedirs(LOG_DIR, exist_ok=True)
BACKUP_EVERY_HOURS = float(os.environ.get("CRM_BACKUP_HOURS", "24"))   # 0 = no automatic backups
BACKUP_KEEP = int(os.environ.get("CRM_BACKUP_KEEP", "30"))

app = Flask(__name__)
app.config.update(
    SECRET_KEY=_secret_key(),
    SESSION_COOKIE_NAME="__Host-crm" if IS_HTTPS else "crm_session",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=IS_HTTPS,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(days=int(os.environ.get("CRM_SESSION_DAYS", "30"))),   # "keep me signed in"
    MAX_CONTENT_LENGTH=60 * 1024 * 1024,   # call recordings
    SEND_FILE_MAX_AGE_DEFAULT=timedelta(days=30),   # static files are versioned with ?v=
)
_proxies = int(os.environ.get("CRM_PROXY_COUNT", "0") or 0)
if _proxies:            # behind nginx / Caddy / PythonAnywhere: trust X-Forwarded-For/Proto from that many proxies
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=_proxies, x_proto=_proxies, x_host=_proxies)

# ---- logging: stderr (hosting logs) + data/logs/app.log -------------------
log = logging.getLogger("crm")
if not log.handlers:
    from logging.handlers import RotatingFileHandler
    log.setLevel(logging.INFO)
    _fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    for _h in (logging.StreamHandler(), RotatingFileHandler(os.path.join(LOG_DIR, "app.log"), maxBytes=5_000_000,
                                                            backupCount=5, encoding="utf-8")):
        _h.setFormatter(_fmt)
        log.addHandler(_h)
    log.propagate = False

# ==========================================================================
# Database
# ==========================================================================
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    username         TEXT NOT NULL UNIQUE COLLATE NOCASE,
    full_name        TEXT NOT NULL,
    password_hash    TEXT NOT NULL,
    role             TEXT NOT NULL,
    phone            TEXT,
    active           INTEGER NOT NULL DEFAULT 1,
    default_password INTEGER NOT NULL DEFAULT 0,
    training_done_at TEXT,
    training_score   INTEGER,
    last_login       TEXT,
    created_at       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS training_progress (
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    module_key   TEXT NOT NULL,
    completed_at TEXT NOT NULL,
    PRIMARY KEY (user_id, module_key)
);
CREATE TABLE IF NOT EXISTS quiz_attempts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    score      INTEGER NOT NULL,
    total      INTEGER NOT NULL,
    passed     INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS leads (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    name             TEXT NOT NULL,
    phone            TEXT NOT NULL,
    alt_phone        TEXT,
    email            TEXT,
    city             TEXT,
    state            TEXT,
    source           TEXT,
    location_type    TEXT,
    notes            TEXT,
    batch            TEXT,
    phase            TEXT NOT NULL DEFAULT 'stage1',
    status           TEXT NOT NULL DEFAULT 'New',
    temperature      TEXT,
    budget           TEXT,
    has_location     INTEGER,
    funds_ready      INTEGER,
    has_vr           INTEGER,
    has_station      INTEGER,
    stage1_owner_id  INTEGER REFERENCES users(id),
    stage2_owner_id  INTEGER REFERENCES users(id),
    allotted_at      TEXT,
    next_action_at   TEXT,
    next_action_type TEXT,
    next_action_note TEXT,
    retry_count      INTEGER NOT NULL DEFAULT 0,
    call_count       INTEGER NOT NULL DEFAULT 0,
    last_call_at     TEXT,
    last_result      TEXT,
    transferred_at   TEXT,
    transferred_by   INTEGER REFERENCES users(id),
    transfer_note    TEXT,
    lost_reason      TEXT,
    converted_at     TEXT,
    deal_model       TEXT,
    deal_value       INTEGER,
    payment_due_on   TEXT,
    checklist        TEXT,
    created_by       INTEGER REFERENCES users(id),
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS calls (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id          INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    user_id          INTEGER REFERENCES users(id),
    phase            TEXT,
    result           TEXT NOT NULL,
    attempt_no       INTEGER,
    started_at       TEXT NOT NULL,
    duration_sec     INTEGER NOT NULL DEFAULT 0,
    temperature      TEXT,
    budget           TEXT,
    summary          TEXT,
    status_before    TEXT,
    status_after     TEXT,
    next_action_at   TEXT,
    next_action_type TEXT,
    recording        TEXT,
    transcript       TEXT,
    created_at       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS activities (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id     INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    user_id     INTEGER REFERENCES users(id),
    kind        TEXT NOT NULL,
    text        TEXT,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS payments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id     INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    amount      INTEGER NOT NULL,
    paid_on     TEXT NOT NULL,
    mode        TEXT,
    reference   TEXT,
    note        TEXT,
    recorded_by INTEGER REFERENCES users(id),
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_leads_phone  ON leads(phone);
CREATE INDEX IF NOT EXISTS idx_leads_s1     ON leads(stage1_owner_id, phase);
CREATE INDEX IF NOT EXISTS idx_leads_s2     ON leads(stage2_owner_id, phase);
CREATE INDEX IF NOT EXISTS idx_leads_next   ON leads(next_action_at);
CREATE INDEX IF NOT EXISTS idx_calls_lead   ON calls(lead_id);
CREATE INDEX IF NOT EXISTS idx_calls_user   ON calls(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_act_lead     ON activities(lead_id);
CREATE INDEX IF NOT EXISTS idx_act_kind     ON activities(kind, created_at);
CREATE INDEX IF NOT EXISTS idx_pay_lead     ON payments(lead_id);

CREATE TABLE IF NOT EXISTS sop_sections (
    key         TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    goal        TEXT,
    minutes     INTEGER NOT NULL DEFAULT 5,
    body        TEXT NOT NULL DEFAULT '',
    position    INTEGER NOT NULL DEFAULT 0,
    in_training INTEGER NOT NULL DEFAULT 1,
    hidden      INTEGER NOT NULL DEFAULT 0,
    builtin     INTEGER NOT NULL DEFAULT 0,
    updated_at  TEXT,
    updated_by  INTEGER REFERENCES users(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS sop_files (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    section_key TEXT NOT NULL,
    title       TEXT NOT NULL,
    note        TEXT,
    kind        TEXT NOT NULL,
    stored      TEXT,
    original    TEXT,
    size        INTEGER,
    url         TEXT,
    required    INTEGER NOT NULL DEFAULT 0,
    position    INTEGER NOT NULL DEFAULT 0,
    uploaded_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sop_versions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  TEXT NOT NULL,
    created_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    label       TEXT NOT NULL,
    n_sections  INTEGER NOT NULL DEFAULT 0,
    data        TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sop_file_views (
    file_id  INTEGER NOT NULL REFERENCES sop_files(id) ON DELETE CASCADE,
    user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    seen_at  TEXT NOT NULL,
    PRIMARY KEY (file_id, user_id)
);

CREATE TABLE IF NOT EXISTS login_attempts (
    ip        TEXT NOT NULL,
    username  TEXT NOT NULL,
    at        REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_login_attempts ON login_attempts(at);
CREATE TABLE IF NOT EXISTS audit_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    at        TEXT NOT NULL,
    user_id   INTEGER,
    username  TEXT,
    ip        TEXT,
    action    TEXT NOT NULL,
    detail    TEXT
);
CREATE INDEX IF NOT EXISTS idx_audit_at ON audit_log(at);

CREATE TABLE IF NOT EXISTS field_meetings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id       INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    field_user_id INTEGER NOT NULL REFERENCES users(id),
    scheduled_at  TEXT NOT NULL,
    kind          TEXT NOT NULL,
    place         TEXT,
    brief         TEXT,
    status        TEXT NOT NULL DEFAULT 'scheduled',
    outcome_note  TEXT,
    interest      TEXT,
    next_step     TEXT,
    checkin_at    TEXT,
    checkin_lat   REAL,
    checkin_lng   REAL,
    checkin_acc   REAL,
    photo         TEXT,
    created_by    INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at    TEXT NOT NULL,
    done_at       TEXT,
    done_by       INTEGER REFERENCES users(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_field_user ON field_meetings(field_user_id, status, scheduled_at);
CREATE INDEX IF NOT EXISTS idx_field_lead ON field_meetings(lead_id);
"""


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH, timeout=20)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
        g.db.execute("PRAGMA busy_timeout = 20000")
        if _env_flag("CRM_SQLITE_WAL"):     # faster with several users; only on a local disk (Docker / VPS)
            g.db.execute("PRAGMA journal_mode = WAL")
            g.db.execute("PRAGMA synchronous = NORMAL")
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def _retire_old_database():
    """The first version of this app used a different layout. Keep it as a backup file."""
    if not os.path.exists(DB_PATH):
        return
    con = sqlite3.connect(DB_PATH)
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        cols = {r[1] for r in con.execute("PRAGMA table_info(users)")} if "users" in tables else set()
    finally:
        con.close()
    if "clients" in tables or ("users" in tables and "username" not in cols):
        os.replace(DB_PATH, os.path.join(DATA_DIR, f"crm-old-{int(time.time())}.db"))


def init_db():
    _retire_old_database()
    db = get_db()
    db.executescript(SCHEMA)
    lead_cols = {r[1] for r in db.execute("PRAGMA table_info(leads)")}
    if "batch" not in lead_cols:          # added in a later version
        db.execute("ALTER TABLE leads ADD COLUMN batch TEXT")
    user_cols = {r[1] for r in db.execute("PRAGMA table_info(users)")}
    if "session_version" not in user_cols:
        db.execute("ALTER TABLE users ADD COLUMN session_version INTEGER NOT NULL DEFAULT 0")
    for col in ("removed_at", "removed_by", "removed_reason"):   # people taken off the team (history kept)
        if col not in user_cols:
            db.execute(f"ALTER TABLE users ADD COLUMN {col} {'INTEGER' if col == 'removed_by' else 'TEXT'}")
    if "can_record" not in user_cols:     # call recording + transcript is switched on per person by an admin
        db.execute("ALTER TABLE users ADD COLUMN can_record INTEGER NOT NULL DEFAULT 0")
    for idx in ("CREATE INDEX IF NOT EXISTS idx_leads_s1 ON leads(stage1_owner_id, phase)",
                "CREATE INDEX IF NOT EXISTS idx_leads_s2 ON leads(stage2_owner_id, phase)",
                "CREATE INDEX IF NOT EXISTS idx_leads_phone ON leads(phone)",
                "CREATE INDEX IF NOT EXISTS idx_calls_user ON calls(user_id, created_at)"):
        db.execute(idx)
    # housekeeping
    db.execute("DELETE FROM login_attempts WHERE at < ?", (time.time() - 86400,))
    db.execute("DELETE FROM audit_log WHERE at < ?", (fmt(now() - timedelta(days=int(os.environ.get(
        "CRM_AUDIT_DAYS", "400")))),))
    db.execute("CREATE INDEX IF NOT EXISTS idx_leads_batch ON leads(batch)")
    if db.execute("SELECT COUNT(*) FROM sop_sections").fetchone()[0] == 0:
        # first start: copy the original SOP text from training.py; Admin edits it from now on
        for pos, m in enumerate(T.MODULES):
            db.execute("""INSERT INTO sop_sections (key, title, goal, minutes, body, position, in_training, builtin)
                          VALUES (?,?,?,?,?,?,1,1)""",
                       (m["key"], m["title"], m["goal"], m["minutes"], T.blocks_to_text(m["blocks"]), pos * 10))
    if db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        initial = os.environ.get("CRM_INITIAL_ADMIN_PASSWORD", "")
        if initial:
            # optional: create the first Admin from the environment (must be changed at first login)
            db.execute("""INSERT INTO users (username, full_name, password_hash, role, default_password, created_at)
                          VALUES (?,?,?,?,1,?)""", (os.environ.get("CRM_INITIAL_ADMIN", "admin"), "Admin",
                                                    generate_password_hash(initial), "admin", now_str()))
        else:
            code = setup_code()
            log.warning("No Admin yet. Open the CRM and create it with setup code: %s "
                        "(also saved in %s)", code, SETUP_CODE_PATH)
    db.commit()


SETUP_CODE_PATH = os.path.join(DATA_DIR, "SETUP-CODE.txt")


def _needs_setup_now():
    with app.app_context():
        return get_db().execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


def setup_code():
    """One-time code needed to create the first Admin, so nobody else can claim a new server first."""
    if os.path.exists(SETUP_CODE_PATH):
        with open(SETUP_CODE_PATH, encoding="utf-8") as f:
            for line in f:
                if line.startswith("CODE:"):
                    return line.split(":", 1)[1].strip()
    code = "-".join(secrets.token_hex(2).upper() for _ in range(3))
    with open(SETUP_CODE_PATH, "w", encoding="utf-8") as f:
        f.write("Divyanubhuti CRM - one-time setup code\n"
                "Open the CRM in your browser and enter this code to create the Admin login.\n"
                "This file is deleted automatically after the Admin is created.\n\n"
                f"CODE: {code}\n")
    return code


# ==========================================================================
# Helpers
# ==========================================================================
def now():
    return datetime.now(TZ).replace(tzinfo=None)


def fmt(dt):
    return dt.strftime("%Y-%m-%d %H:%M")


def now_str():
    return fmt(now())


def today_str():
    return now().strftime("%Y-%m-%d")


def add_days(days):
    return (now() + timedelta(days=days)).strftime("%Y-%m-%d")


def norm_phone(value):
    """Keep digits only; turn +91 98765 43210 / 098765 43210 into 9876543210."""
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    return digits


def parse_date(value):
    """Accept 2026-12-31, 31-12-2026, 31/12/2026, 31.12.2026 or an Excel date."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    value = str(value).strip()
    for f in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%Y/%m/%d",
              "%d-%m-%y", "%d/%m/%y", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(value, f).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def parse_dt(date_value, time_value):
    d = parse_date(date_value)
    if not d:
        return None
    t = time_value if re.fullmatch(r"\d{2}:\d{2}", time_value or "") else "11:00"
    return f"{d} {t}"


def clean(value, limit=2000):
    return str(value or "").strip()[:limit]


def to_int(value, default=0):
    try:
        return int(float(str(value).replace(",", "").replace("₹", "").strip()))
    except (TypeError, ValueError):
        return default


# ---- users & access ------------------------------------------------------
def current_user():
    if "user" not in g:
        g.user = None
        uid = session.get("uid")
        if uid:
            row = get_db().execute("SELECT * FROM users WHERE id=? AND active=1", (uid,)).fetchone()
            # a password change / "sign out everywhere" / switching the login off ends old sessions
            if row is not None and session.get("sv", 0) == row["session_version"]:
                g.user = row
            else:
                session.clear()
    return g.user


def client_ip():
    return (request.remote_addr or "?")[:64]


def audit(action, detail="", user=None):
    """Security / admin log (Admin -> Security log)."""
    u = user if user is not None else current_user()
    try:
        get_db().execute("INSERT INTO audit_log (at, user_id, username, ip, action, detail) VALUES (?,?,?,?,?,?)",
                         (now_str(), u["id"] if u else None, u["username"] if u else None, client_ip(), action,
                          str(detail)[:500]))
        get_db().commit()
    except sqlite3.Error:
        log.exception("audit write failed")
    log.info("AUDIT %s user=%s ip=%s %s", action, u["username"] if u else "-", client_ip(), str(detail)[:200])


COMMON_PASSWORDS = {"password", "password1", "password123", "12345678", "123456789", "1234567890", "qwerty123",
                    "admin123", "admin1234", "admin@123", "welcome1", "welcome123", "divya123", "divyanubhuti",
                    "iloveyou", "11111111", "00000000", "abcd1234", "india123", "demo1234", "letmein1"}
MIN_PASSWORD = 8


def password_problem(password, username=""):
    """None if the password is acceptable, else a message."""
    if len(password) < MIN_PASSWORD:
        return f"The password must have at least {MIN_PASSWORD} characters."
    if len(password) > 200:
        return "The password is too long."
    low = password.lower()
    if low in COMMON_PASSWORDS or (username and username.lower() in low) or len(set(password)) < 4:
        return "That password is too easy to guess. Use a longer mix of words, numbers or symbols."
    return None


TEMP_WORDS = ("Lotus", "Diya", "Ganga", "Peacock", "Mango", "Tulsi", "Kesar", "Banyan", "Monsoon", "Sitar", "Chandan", "Himalaya")


def temp_password():
    """Easy to read out on the phone, hard to guess: e.g. Ganga-4821-Diya."""
    import secrets as _s
    return f"{_s.choice(TEMP_WORDS)}-{_s.randbelow(9000) + 1000}-{_s.choice(TEMP_WORDS)}"


def set_password(uid, password, must_change):
    get_db().execute("UPDATE users SET password_hash=?, default_password=? WHERE id=?",
                     (generate_password_hash(password), 1 if must_change else 0, uid))
    end_sessions(uid)


def end_sessions(uid):
    """Log this person out on every phone / laptop."""
    get_db().execute("UPDATE users SET session_version = session_version + 1 WHERE id=?", (uid,))


def is_admin():
    """Runs the Business development area: the Super Admin or the Business Dev. Admin."""
    u = current_user()
    return bool(u) and u["role"] in SALES_ADMINS


def can_record_calls(user):
    """Super Admin always; everyone else only when an admin or the Central team has switched it on for them.
    Without it, Start call runs the timer only and saves the start / end time (no audio, no transcript)."""
    return bool(user) and (user["role"] == "admin" or bool(user["can_record"]))


def is_super_admin():
    u = current_user()
    return bool(u) and u["role"] == "admin"


def needs_training(user):
    return bool(user) and user["role"] == "stage1" and not user["training_done_at"]


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if current_user() is None:
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)
    return wrapper


def roles_required(*roles):
    def deco(view):
        @wraps(view)
        @login_required
        def wrapper(*args, **kwargs):
            if current_user()["role"] not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapper
    return deco


super_admin_required = roles_required("admin")     # Admin area: security, backups, all logins
admin_required = roles_required(*SALES_ADMINS)       # Business development management


def can_view(lead):
    u = current_user()
    if u["role"] in ("admin", "bd_admin", "stage2"):
        return True     # closers see the whole pipeline, read-only
    if u["role"] == "stage3":
        return get_db().execute("SELECT 1 FROM field_meetings WHERE lead_id=? AND field_user_id=?",
                                (lead["id"], u["id"])).fetchone() is not None
    return lead["stage1_owner_id"] == u["id"] or lead["stage2_owner_id"] == u["id"]


def can_act(lead):
    u = current_user()
    if u["role"] in SALES_ADMINS:
        return lead["phase"] != "transfer"
    if u["role"] == "stage1":
        return lead["stage1_owner_id"] == u["id"] and lead["phase"] == "stage1"
    if u["role"] == "stage2":
        return lead["stage2_owner_id"] == u["id"] and lead["phase"] in ("stage2", "won")
    return False        # field team records meetings only


def can_manage_money(lead):
    u = current_user()
    return lead["phase"] == "won" and (
        u["role"] in SALES_ADMINS or lead["stage2_owner_id"] == u["id"])


def team_members(role=None, include_inactive=False):
    sql = "SELECT * FROM users WHERE role IN ('stage1','stage2','stage3')"
    args = []
    if role:
        sql += " AND role=?"
        args.append(role)
    if not include_inactive:
        sql += " AND active=1"
    return get_db().execute(sql + " ORDER BY full_name", args).fetchall()


def log_activity(lead_id, kind, text):
    get_db().execute(
        "INSERT INTO activities (lead_id, user_id, kind, text, created_at) VALUES (?,?,?,?,?)",
        (lead_id, current_user()["id"] if current_user() else None, kind, text, now_str()))


LEAD_SELECT = """
SELECT l.*, u1.full_name AS s1_name, u2.full_name AS s2_name,
       (SELECT COALESCE(SUM(amount),0) FROM payments p WHERE p.lead_id = l.id) AS paid
FROM leads l
LEFT JOIN users u1 ON u1.id = l.stage1_owner_id
LEFT JOIN users u2 ON u2.id = l.stage2_owner_id
"""
TEMP_ORDER = ("CASE l.temperature WHEN 'Premium' THEN 0 WHEN 'Very Important' THEN 1 "
              "WHEN 'Hot' THEN 2 WHEN 'Normal' THEN 3 WHEN 'Cold' THEN 4 ELSE 5 END")
QUEUE_ORDER = f"(l.next_action_at IS NULL), l.next_action_at, {TEMP_ORDER}, l.id"


def get_lead_or_404(lead_id):
    row = get_db().execute(LEAD_SELECT + " WHERE l.id=?", (lead_id,)).fetchone()
    if row is None:
        abort(404)
    if not can_view(row):
        abort(403)
    return row


def owned_clause(user, active_only=False):
    """SQL for 'leads this member is working' (their own allotment)."""
    if user["role"] == "stage1":
        sql = "l.stage1_owner_id = ?"
        if active_only:
            sql += " AND l.phase = 'stage1'"
    else:
        sql = "l.stage2_owner_id = ?"
        if active_only:
            sql += " AND l.phase = 'stage2'"
    return sql, [user["id"]]


def find_duplicate(phone, exclude_id=None):
    if not phone:
        return None
    sql = "SELECT id, name FROM leads WHERE (phone=? OR alt_phone=?)"
    args = [phone, phone]
    if exclude_id:
        sql += " AND id<>?"
        args.append(exclude_id)
    return get_db().execute(sql, args).fetchone()


def payment_status(lead):
    deal = lead["deal_value"] or 0
    paid = lead["paid"] or 0
    if deal and paid >= deal:
        return "Fully paid"
    if paid > 0:
        return "Partially paid"
    return "Payment pending"


def safe_next(value, fallback):
    value = (value or "").strip()
    ok = value.startswith("/") and not value.startswith("//") and "\\" not in value and not any(
        ord(ch) < 32 for ch in value)
    return value if ok else fallback


def same_site_referrer(fallback):
    ref = request.referrer or ""
    host = request.host_url.rstrip("/")
    return ref if ref.startswith(host + "/") else fallback


# ---- template helpers ----------------------------------------------------
@app.template_filter("nicedate")
def nicedate(value):
    if not value:
        return ""
    try:
        d = datetime.strptime(value[:10], "%Y-%m-%d")
        return d.strftime("%d %b %Y").lstrip("0")
    except ValueError:
        return value


@app.template_filter("nicedt")
def nicedt(value):
    """Friendly date-time: Today, 3:05 PM / Tomorrow, 11:00 AM / 12 Dec, 4:30 PM"""
    if not value:
        return ""
    try:
        d = datetime.strptime(value[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        return nicedate(value)
    t = d.strftime("%I:%M %p").lstrip("0")
    delta = (d.date() - now().date()).days
    if delta == 0:
        return f"Today, {t}"
    if delta == 1:
        return f"Tomorrow, {t}"
    if delta == -1:
        return f"Yesterday, {t}"
    day = d.strftime("%d %b").lstrip("0")
    if d.year != now().year:
        day += d.strftime(" %Y")
    return f"{day}, {t}"


@app.template_filter("iso")
def iso(value):
    if not value:
        return ""
    mins = int(TZ.utcoffset(None).total_seconds() // 60)
    sign = "+" if mins >= 0 else "-"
    return f"{value[:10]}T{value[11:16]}:00{sign}{abs(mins)//60:02d}:{abs(mins)%60:02d}"


@app.template_filter("dur")
def dur(sec):
    sec = int(sec or 0)
    if sec < 60:
        return f"{sec}s"
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}h {m}m" if h else f"{m}m {s:02d}s"


@app.template_filter("inr")
def inr(n):
    n = int(n or 0)
    s = str(abs(n))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head)
        s = head + "," + tail
    return ("-" if n < 0 else "") + "₹" + s


@app.template_filter("lakh")
def lakh(n):
    n = int(n or 0)
    if abs(n) >= 100000:
        return (f"₹{n / 100000:.2f}".rstrip("0").rstrip(".")) + " L"
    if abs(n) >= 1000:
        return (f"₹{n / 1000:.1f}".rstrip("0").rstrip(".")) + " K"
    return f"₹{n}"


@app.template_filter("slug")
def slug(value):
    return re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")


@app.template_filter("initials")
def initials(value):
    parts = [p for p in re.split(r"\s+", value or "") if p]
    return "".join(p[0] for p in parts[:2]).upper() or "?"


@app.template_filter("fromjson")
def fromjson(value):
    try:
        return json.loads(value) if value else []
    except ValueError:
        return []


@app.template_filter("mmss")
def mmss(sec):
    sec = int(float(sec or 0))
    return f"{sec // 60:02d}:{sec % 60:02d}"


def pct(part, whole):
    return round(100 * (part or 0) / whole) if whole else 0


_asset_versions = {}


def asset(filename):
    """Static URL with a version number, so browsers pick up new CSS/JS right after an update."""
    v = _asset_versions.get(filename)
    if v is None:
        try:
            v = str(int(os.path.getmtime(os.path.join(app.static_folder, filename))))
        except OSError:
            v = APP_VERSION
        _asset_versions[filename] = v
    return url_for("static", filename=filename, v=v)


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


@app.context_processor
def inject_globals():
    return dict(asset=asset, APP_VERSION=APP_VERSION, now_year=now().year, DEMO_MODE=DEMO_MODE, TEAMS=TEAMS, SALES_ADMINS=SALES_ADMINS, TEAM_VIEWERS=TEAM_VIEWERS, ROLE_CATEGORY=ROLE_CATEGORY,
        me=current_user(), csrf_token=csrf_token, ROLES=ROLES, PHASES=PHASES,
        CALL_RESULTS=CALL_RESULTS, RETRY_MINUTES=RETRY_MINUTES, MAX_RETRIES=MAX_RETRIES,
        TEMPERATURES=TEMPERATURES, BUDGETS=BUDGETS, FLAGS=FLAGS, LOCATION_TYPES=LOCATION_TYPES,
        SOURCES=SOURCES, NEXT_ACTIONS=NEXT_ACTIONS, STAGE1_STATUSES=STAGE1_STATUSES,
        STAGE2_STATUSES=STAGE2_STATUSES, FRANCHISE_MODELS=FRANCHISE_MODELS,
        PAYMENT_MODES=PAYMENT_MODES, SETUP_CHECKLIST=SETUP_CHECKLIST, FIELD_KINDS=FIELD_KINDS,
        today=today_str(), now_s=now_str(), week_ago=add_days(-6), tomorrow=add_days(1),
        month_start=now().strftime("%Y-%m-01"), payment_status=payment_status, pct=pct,
        can_act=can_act, can_manage_money=can_manage_money, needs_training=needs_training,
        RECORDING_MANAGERS=RECORDING_MANAGERS, can_record_calls=can_record_calls,
    )


ALWAYS_OPEN = {"login", "logout", "static", "training", "training_module", "training_quiz", "sop", "api_tour", "api_tour_done", "help_tours",
               "sop_file", "sop_seen", "account_password", "setup", "healthz", "robots", "manifest", "demo_login"}
_setup_done = False


def _needs_setup():
    global _setup_done
    if _setup_done:
        return False
    if get_db().execute("SELECT 1 FROM users LIMIT 1").fetchone():
        _setup_done = True
        return False
    return True


_last_backup_check = [0.0]


def maybe_auto_backup():
    """Daily database backup without any cron job: checked at most every 10 minutes, runs in a thread."""
    if BACKUP_EVERY_HOURS <= 0 or time.time() - _last_backup_check[0] < 600:
        return
    _last_backup_check[0] = time.time()
    newest = ops.list_backups(BACKUP_DIR)
    if newest and time.time() - newest[0]["mtime"] < BACKUP_EVERY_HOURS * 3600:
        return
    lock = os.path.join(BACKUP_DIR, ".lock")
    if not ops.acquire_lock(lock):
        return

    def run():
        try:
            path = ops.backup_db(DB_PATH, BACKUP_DIR, "auto")
            ops.prune_backups(BACKUP_DIR, BACKUP_KEEP)
            log.info("automatic backup saved: %s", os.path.basename(path))
        except Exception:
            log.exception("automatic backup failed")
        finally:
            ops.release_lock(lock)
    threading.Thread(target=run, daemon=True).start()
SOP_MAX_UPLOAD_MB = int(os.environ.get("CRM_SOP_MAX_MB", "500"))


@app.before_request
def guards():
    ep = request.endpoint
    if ep in ("sop_file_add", "ops.guide"):        # training videos can be big
        request.max_content_length = SOP_MAX_UPLOAD_MB * 1024 * 1024
    if ep in ("static", "healthz", "robots"):
        return None
    if ep != "setup" and _needs_setup():
        return redirect(url_for("setup"))
    maybe_auto_backup()
    if request.method == "POST":
        sent = request.form.get("csrf") or request.headers.get("X-CSRF") or ""
        token = session.get("csrf") or ""
        if not token or not secrets.compare_digest(token, sent):
            if request.headers.get("X-Requested-With") == "fetch":
                return jsonify(ok=False, error="Session expired - reload the page."), 400
            flash("Your session expired. Please try again.", "error")
            return redirect(same_site_referrer(url_for("home")))
    me = current_user()
    if me and me["default_password"] and not DEMO_MODE and request.endpoint not in ("account_password", "logout", "static"):
        if request.headers.get("X-Requested-With") == "fetch" or request.endpoint == "api_alerts":
            return jsonify(ok=False, items=[], due=0, error="Change your password first."), 403
        flash("For safety, set your own password before you continue.", "error")
        return redirect(url_for("account_password"))
    # New First Impression members must finish training before anything else.
    if request.endpoint not in ALWAYS_OPEN and needs_training(current_user()):
        if request.endpoint == "api_alerts":
            return jsonify(items=[], due=0)
        return redirect(url_for("training"))


# ==========================================================================
# Login
# ==========================================================================
LOCK_WINDOW = 15 * 60          # seconds
LOCK_PER_USER = 5              # wrong passwords for one login ID from one IP
LOCK_PER_IP = 20               # wrong passwords from one IP across all IDs (password spraying)
_DUMMY_HASH = generate_password_hash("not-a-real-password-" + secrets.token_hex(8))


def _login_locked(username):
    db = get_db()
    since = time.time() - LOCK_WINDOW
    per_user = db.execute("SELECT COUNT(*) FROM login_attempts WHERE ip=? AND username=? AND at>?",
                          (client_ip(), username.lower(), since)).fetchone()[0]
    per_ip = db.execute("SELECT COUNT(*) FROM login_attempts WHERE ip=? AND at>?",
                        (client_ip(), since)).fetchone()[0]
    return per_user >= LOCK_PER_USER or per_ip >= LOCK_PER_IP


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user():
        return redirect(url_for("home"))
    team = request.values.get("team") if request.values.get("team") in TEAMS else None
    locked = admin_tools.link_team()          # opened through a department link: only that team's sign-in
    only_links = admin_tools.links_only()
    if locked and team != "admin":
        team = locked
    elif only_links and team != "admin":
        team = "admin" if request.method == "POST" else None   # teams must use their link
    g.login_ctx = dict(locked=locked, links_only=only_links)
    if request.method == "POST":
        username = clean(request.form.get("username"), 100)
        password = (request.form.get("password") or "")[:200]
        db = get_db()
        if _login_locked(username):
            audit("login_locked", f"login ID '{username}'", user={})
            flash("Too many wrong tries. Wait 15 minutes and try again, or ask your admin.", "error")
            return render_template("login.html", username=username, team=team, demo=_demo_cards(team)), 429
        # login ID in any letter case, or the mobile number saved on the login
        user = db.execute("SELECT * FROM users WHERE lower(username)=lower(?) AND active=1", (username,)).fetchone()
        if user is None and norm_phone(username):
            hits = db.execute("SELECT * FROM users WHERE phone=? AND phone<>'' AND active=1", (norm_phone(username),)).fetchall()
            user = hits[0] if len(hits) == 1 else None
        # always run one hash check so a wrong login ID takes as long as a wrong password
        ok = check_password_hash(user["password_hash"] if user else _DUMMY_HASH, password)
        if user and ok and team and team_of(user["role"]) != team:
            # right password, wrong door: each team logs in on its own page
            audit("login_wrong_team", f"login ID '{username}' on the {TEAMS[team]['title']} page", user=user)
            right = TEAMS.get(team_of(user["role"]), {}).get("title", "another team")
            flash(f"This login belongs to {right}. Go back and choose “{right}”.", "error")
            return render_template("login.html", username=username, team=team, demo=_demo_cards(team)), 403
        if user and ok:
            db.execute("DELETE FROM login_attempts WHERE ip=? AND username=?", (client_ip(), username.lower()))
            session.clear()
            session.permanent = request.form.get("remember", "1") == "1"   # shared computer: untick to sign out on close
            session["uid"] = user["id"]
            session["sv"] = user["session_version"]
            db.execute("UPDATE users SET last_login=? WHERE id=?", (now_str(), user["id"]))
            db.commit()
            audit("login", "", user=user)
            return redirect(safe_next(request.args.get("next"), _landing(user)))
        db.execute("INSERT INTO login_attempts (ip, username, at) VALUES (?,?,?)",
                   (client_ip(), username.lower(), time.time()))
        db.commit()
        audit("login_failed", f"login ID '{username}'", user={})
        flash("Wrong login ID or password.", "error")
        return render_template("login.html", username=username, team=team, demo=_demo_cards(team)), 401
    return render_template("login.html", username="", team=team, demo=_demo_cards(team))


def _demo_cards(team):
    if not DEMO_MODE or not team:
        return None
    return [dict(role=r, title=t, desc=d, user=_demo_user(r)) for r, t, d, _n in DEMO_ROLES if r in TEAMS[team]["roles"]]


def _landing(user):
    if user["role"] == "admin":
        return url_for("admin_hub")
    return url_for("ops.home") if user["role"] in operations.OPS_ROLES else url_for("home")


def _demo_user(role):
    db = get_db()
    for r, _t, _d, names in DEMO_ROLES:
        if r == role:
            for n in names:
                u = db.execute("SELECT * FROM users WHERE username=? AND role=? AND active=1", (n, role)).fetchone()
                if u:
                    return u
    return db.execute("SELECT * FROM users WHERE role=? AND active=1 ORDER BY id LIMIT 1", (role,)).fetchone()


@app.route("/demo-login", methods=["POST"])
def demo_login():
    """Demo mode only: open the CRM as the chosen role, no password."""
    if not DEMO_MODE:
        abort(404)
    role = request.form.get("role", "")
    if role not in {r[0] for r in DEMO_ROLES}:
        abort(400)
    user = _demo_user(role)
    if not user:
        flash("There is no login with that role yet. Run: python seed_demo.py", "error")
        return redirect(url_for("login"))
    session.clear()
    session.permanent = True
    session["uid"] = user["id"]
    session["sv"] = user["session_version"]
    get_db().execute("UPDATE users SET last_login=? WHERE id=?", (now_str(), user["id"]))
    get_db().commit()
    audit("login", "demo mode", user=user)
    return redirect(_landing(user))


@app.route("/logout", methods=["GET", "POST"])
def logout():
    if request.method == "GET":
        if not current_user():
            return redirect(url_for("login"))
        return render_template("message.html", title="Log out?", text="Tap the button to log out of the CRM.",
                               logout_button=True)
    if current_user():
        audit("logout")
    session.clear()
    return redirect(url_for("login"))


@app.route("/setup", methods=["GET", "POST"])
def setup():
    """First start only: create the Admin login. Needs the one-time code from data/SETUP-CODE.txt."""
    db = get_db()
    if db.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
        return redirect(url_for("login"))
    error = None
    form = dict(full_name="", username="admin")
    if request.method == "POST":
        form = dict(full_name=clean(request.form.get("full_name"), 100),
                    username=clean(request.form.get("username"), 40))
        password = request.form.get("password") or ""
        if _login_locked("__setup__"):
            error = "Too many wrong codes. Wait 15 minutes."
        elif not secrets.compare_digest(clean(request.form.get("code"), 40).upper(), setup_code().upper()):
            db.execute("INSERT INTO login_attempts (ip, username, at) VALUES (?,?,?)",
                       (client_ip(), "__setup__", time.time()))
            db.commit()
            error = "The setup code is not right. Copy it from the file data/SETUP-CODE.txt on the server."
        elif not form["full_name"] or not USERNAME_RE.match(form["username"]):
            error = "Enter your name and a login ID (3+ letters or numbers)."
        elif password != request.form.get("password2"):
            error = "The two passwords are different."
        elif password_problem(password, form["username"]):
            error = password_problem(password, form["username"])
        else:
            cur = db.execute("""INSERT INTO users (username, full_name, password_hash, role, created_at)
                                VALUES (?,?,?,?,?)""", (form["username"], form["full_name"],
                                                        generate_password_hash(password), "admin", now_str()))
            db.commit()
            try:
                os.remove(SETUP_CODE_PATH)
            except OSError:
                pass
            user = db.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()
            audit("setup_admin_created", form["username"], user=user)
            session.clear()
            session.permanent = True
            session["uid"], session["sv"] = user["id"], user["session_version"]
            flash("Welcome! Your Admin login is ready. Next: add your team in Team & logins.", "ok")
            return redirect(url_for("home"))
    return render_template("setup.html", error=error, form=form, min_pw=MIN_PASSWORD)


@app.route("/account/password", methods=["GET", "POST"])
@login_required
def account_password():
    """Change my own password (everyone). Forced when the admin gave a temporary password."""
    me = current_user()
    error = None
    if request.method == "POST":
        current = request.form.get("current") or ""
        new = request.form.get("password") or ""
        if not check_password_hash(me["password_hash"], current):
            error = "Your current password is not right."
            audit("password_change_failed")
        elif new != request.form.get("password2"):
            error = "The two new passwords are different."
        elif new == current:
            error = "Choose a password different from the old one."
        elif password_problem(new, me["username"]):
            error = password_problem(new, me["username"])
        else:
            db = get_db()
            db.execute("UPDATE users SET password_hash=?, default_password=0 WHERE id=?",
                       (generate_password_hash(new), me["id"]))
            end_sessions(me["id"])
            db.commit()
            audit("password_changed", "own password")
            row = db.execute("SELECT session_version FROM users WHERE id=?", (me["id"],)).fetchone()
            session["sv"] = row["session_version"]      # stay logged in here, everywhere else is logged out
            flash("Password changed. Any other device using your login has been logged out.", "ok")
            return redirect(url_for("home"))
    return render_template("account_password.html", error=error, forced=bool(me["default_password"]),
                           min_pw=MIN_PASSWORD)


# ==========================================================================
# Training & SOP
# ==========================================================================
SOP_TYPES = {  # extension: (kind, mimetype)
    "pdf": ("pdf", "application/pdf"),
    "mp4": ("video", "video/mp4"), "m4v": ("video", "video/mp4"), "webm": ("video", "video/webm"),
    "mov": ("video", "video/quicktime"),
    "mp3": ("audio", "audio/mpeg"), "m4a": ("audio", "audio/mp4"), "aac": ("audio", "audio/aac"),
    "wav": ("audio", "audio/wav"), "ogg": ("audio", "audio/ogg"), "opus": ("audio", "audio/ogg"),
    "jpg": ("image", "image/jpeg"), "jpeg": ("image", "image/jpeg"), "png": ("image", "image/png"),
    "webp": ("image", "image/webp"), "gif": ("image", "image/gif"),
    "doc": ("doc", "application/msword"),
    "docx": ("doc", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "ppt": ("doc", "application/vnd.ms-powerpoint"),
    "pptx": ("doc", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
    "xls": ("doc", "application/vnd.ms-excel"),
    "xlsx": ("doc", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "txt": ("doc", "text/plain"), "csv": ("doc", "text/csv"),
}
SOP_KIND_LABEL = dict(pdf="PDF", video="Video", audio="Audio", image="Image", doc="Document", link="Link")
GENERAL_KEY = "_general"     # files shown at the top of the SOP, not inside one section
YOUTUBE_RE = re.compile(r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|embed/|shorts/|live/)|youtu\.be/)([\w-]{11})")
GDRIVE_RE = re.compile(r"drive\.google\.com/(?:file/d/|open\?id=)([\w-]{20,})")


def sop_embed(url):
    """Player URL for YouTube / Google Drive links, else None."""
    m = YOUTUBE_RE.search(url or "")
    if m:
        return f"https://www.youtube-nocookie.com/embed/{m.group(1)}"
    m = GDRIVE_RE.search(url or "")
    if m:
        return f"https://drive.google.com/file/d/{m.group(1)}/preview"
    return None


def sop_sections(include_hidden=False):
    rows = get_db().execute("SELECT * FROM sop_sections ORDER BY position, rowid").fetchall()
    out = []
    for r in rows:
        if r["hidden"] and not include_hidden:
            continue
        d = dict(r)
        d["blocks"] = T.text_to_blocks(r["body"])
        out.append(d)
    return out


def training_modules():
    return [m for m in sop_sections() if m["in_training"]]


def sop_files(section_key=None):
    """{section_key: [file dicts]} (or one list when section_key is given)."""
    db = get_db()
    sql = "SELECT * FROM sop_files" + (" WHERE section_key=?" if section_key else "") + " ORDER BY position, id"
    rows = db.execute(sql, (section_key,) if section_key else ()).fetchall()
    out = {}
    for r in rows:
        d = dict(r)
        d["embed"] = sop_embed(r["url"]) if r["kind"] == "link" else None
        d["label"] = SOP_KIND_LABEL.get(r["kind"], "File")
        out.setdefault(r["section_key"], []).append(d)
    return out.get(section_key, []) if section_key else out


def seen_file_ids(user_id):
    return {r[0] for r in get_db().execute("SELECT file_id FROM sop_file_views WHERE user_id=?", (user_id,))}


def training_state(user_id):
    db = get_db()
    keys = [m["key"] for m in training_modules()]
    done = {r["module_key"] for r in db.execute(
        "SELECT module_key FROM training_progress WHERE user_id=?", (user_id,))}
    best = db.execute("SELECT MAX(score*100/total) FROM quiz_attempts WHERE user_id=?", (user_id,)).fetchone()[0]
    attempts = db.execute("SELECT COUNT(*) FROM quiz_attempts WHERE user_id=?", (user_id,)).fetchone()[0]
    return dict(done=done, done_count=len(done & set(keys)), total=len(keys),
                best=best, attempts=attempts,
                all_done=set(keys) <= done)


@app.route("/training")
@login_required
def training():
    me = current_user()
    return render_template("training.html", modules=training_modules(), st=training_state(me["id"]),
                           pass_percent=T.PASS_PERCENT)


@app.route("/training/<key>", methods=["GET", "POST"])
@login_required
def training_module(key):
    modules = training_modules()
    keys = [m["key"] for m in modules]
    if key not in keys:
        abort(404)
    idx = keys.index(key)
    module = modules[idx]
    me = current_user()
    files = sop_files(key)
    seen = seen_file_ids(me["id"])
    pending = [f for f in files if f["required"] and f["id"] not in seen]
    if request.method == "POST":
        if pending:
            flash("First watch / open: " + ", ".join(f["title"] for f in pending), "error")
            return redirect(url_for("training_module", key=key))
        db = get_db()
        db.execute("INSERT OR IGNORE INTO training_progress (user_id, module_key, completed_at) VALUES (?,?,?)",
                   (me["id"], key, now_str()))
        db.commit()
        if idx + 1 < len(keys):
            return redirect(url_for("training_module", key=keys[idx + 1]))
        return redirect(url_for("training_quiz"))
    return render_template("training_module.html", m=module, idx=idx, modules=modules,
                           st=training_state(me["id"]), files=files, seen=seen, pending=pending,
                           prev=keys[idx - 1] if idx else None)


@app.route("/training/quiz", methods=["GET", "POST"])
@login_required
def training_quiz():
    me = current_user()
    st = training_state(me["id"])
    if not st["all_done"]:
        flash("Finish all the training modules first.", "error")
        return redirect(url_for("training"))
    if request.method == "POST":
        results, score = [], 0
        for i, (question, options, correct, why) in enumerate(T.QUIZ):
            answer = request.form.get(f"q{i}", "")
            ok = answer == options[correct]
            score += ok
            results.append(dict(q=question, answer=answer, correct=options[correct], ok=ok, why=why))
        total = len(T.QUIZ)
        percent = round(100 * score / total)
        passed = percent >= T.PASS_PERCENT
        db = get_db()
        db.execute("INSERT INTO quiz_attempts (user_id, score, total, passed, created_at) VALUES (?,?,?,?,?)",
                   (me["id"], score, total, int(passed), now_str()))
        if passed and not me["training_done_at"]:
            db.execute("UPDATE users SET training_done_at=?, training_score=? WHERE id=?",
                       (now_str(), percent, me["id"]))
        db.commit()
        return render_template("training_result.html", results=results, score=score, total=total,
                               percent=percent, passed=passed, pass_percent=T.PASS_PERCENT)
    questions = []
    for i, (question, options, correct, why) in enumerate(T.QUIZ):
        opts = list(options)
        random.shuffle(opts)
        questions.append(dict(i=i, q=question, options=opts))
    return render_template("training_quiz.html", questions=questions, pass_percent=T.PASS_PERCENT)


@app.route("/sop")
@login_required
def sop():
    me = current_user()
    return render_template("sop.html", sections=sop_sections(), files=sop_files(),
                           seen=seen_file_ids(me["id"]), general_key=GENERAL_KEY)


def _sop_section_or_404(key):
    row = get_db().execute("SELECT * FROM sop_sections WHERE key=?", (key,)).fetchone()
    if row is None:
        abort(404)
    return row


def _sop_view_stats():
    """{file_id: number of trainees (First Impression) who opened / watched it}"""
    return {r[0]: r[1] for r in get_db().execute(
        """SELECT v.file_id, COUNT(*) FROM sop_file_views v JOIN users u ON u.id=v.user_id
           WHERE u.role='stage1' GROUP BY v.file_id""")}


@app.route("/sop/manage", methods=["GET", "POST"])
@admin_required
def sop_manage():
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action")
        key = request.form.get("key", "")
        if action == "add":
            title = clean(request.form.get("title"), 120)
            if not title:
                flash("Give the new section a title.", "error")
                return redirect(url_for("sop_manage"))
            new_key = "custom-" + secrets.token_hex(3)
            last = db.execute("SELECT COALESCE(MAX(position), 0) FROM sop_sections").fetchone()[0]
            db.execute("""INSERT INTO sop_sections (key, title, goal, minutes, body, position, in_training, builtin,
                          updated_at, updated_by) VALUES (?,?,?,?,?,?,?,0,?,?)""",
                       (new_key, title, "", 5, "## " + title + "\n- \n", last + 10,
                        1 if request.form.get("in_training") else 0, now_str(), current_user()["id"]))
            db.commit()
            flash(f"Section “{title}” added — now write its content.", "success")
            return redirect(url_for("sop_edit", key=new_key))
        row = _sop_section_or_404(key)
        if action in ("up", "down"):
            rows = [r["key"] for r in db.execute("SELECT key FROM sop_sections ORDER BY position, rowid")]
            i = rows.index(key)
            j = i - 1 if action == "up" else i + 1
            if 0 <= j < len(rows):
                rows[i], rows[j] = rows[j], rows[i]
                for pos, k in enumerate(rows):
                    db.execute("UPDATE sop_sections SET position=? WHERE key=?", (pos * 10, k))
        elif action == "hide":
            db.execute("UPDATE sop_sections SET hidden=1-hidden WHERE key=?", (key,))
            flash(f"“{row['title']}” is now {'shown' if row['hidden'] else 'hidden from everyone'}.", "success")
        elif action == "training":
            db.execute("UPDATE sop_sections SET in_training=1-in_training WHERE key=?", (key,))
            flash(f"“{row['title']}” is now {'reference only' if row['in_training'] else 'part of the training'}.",
                  "success")
        elif action == "delete":
            if row["builtin"]:
                flash("Original sections can only be hidden, not deleted.", "error")
            else:
                for f in sop_files(key):
                    _sop_remove_file(f)
                db.execute("DELETE FROM sop_sections WHERE key=?", (key,))
                db.execute("DELETE FROM training_progress WHERE module_key=?", (key,))
                flash(f"Section “{row['title']}” deleted.", "success")
                audit("sop_section_deleted", row["title"])
        db.commit()
        return redirect(url_for("sop_manage") + (f"#s-{key}" if action != "delete" else ""))
    trainees = db.execute("SELECT COUNT(*) FROM users WHERE role='stage1'").fetchone()[0]
    return render_template("sop_manage.html", sections=sop_sections(include_hidden=True), files=sop_files(),
                           stats=_sop_view_stats(), trainees=trainees, general_key=GENERAL_KEY,
                           max_mb=SOP_MAX_UPLOAD_MB)


@app.route("/sop/section/<key>", methods=["GET", "POST"])
@admin_required
def sop_edit(key):
    row = _sop_section_or_404(key)
    db = get_db()
    form = dict(row)
    preview = None
    if request.method == "POST":
        action = request.form.get("action", "save")
        if action == "reset" and row["builtin"] and row["key"] in T.MODULE_BY_KEY:
            m = T.MODULE_BY_KEY[row["key"]]
            db.execute("""UPDATE sop_sections SET title=?, goal=?, minutes=?, body=?, updated_at=?, updated_by=?
                          WHERE key=?""", (m["title"], m["goal"], m["minutes"], T.blocks_to_text(m["blocks"]),
                                           now_str(), current_user()["id"], key))
            db.commit()
            flash("Section reset to the original text.", "success")
            return redirect(url_for("sop_edit", key=key))
        mins = (request.form.get("minutes") or "").strip()
        form.update(title=clean(request.form.get("title"), 120) or row["title"],
                    goal=clean(request.form.get("goal"), 300),
                    minutes=min(max(int(mins), 1), 180) if mins.isdigit() else row["minutes"],
                    body=(request.form.get("body") or "").replace("\r\n", "\n")[:60000],
                    in_training=1 if request.form.get("in_training") else 0)
        if action == "preview":
            preview = T.text_to_blocks(form["body"])
        else:
            db.execute("""UPDATE sop_sections SET title=?, goal=?, minutes=?, body=?, in_training=?,
                          updated_at=?, updated_by=? WHERE key=?""",
                       (form["title"], form["goal"], form["minutes"], form["body"], form["in_training"],
                        now_str(), current_user()["id"], key))
            db.commit()
            flash("SOP section saved. Everyone sees the new version now.", "success")
            return redirect(url_for("sop_edit", key=key))
    editor = db.execute("SELECT full_name FROM users WHERE id=?", (row["updated_by"],)).fetchone() \
        if row["updated_by"] else None
    return render_template("sop_edit.html", s=form, row=row, preview=preview, files=sop_files(key),
                           stats=_sop_view_stats(), help=T.FORMAT_HELP, max_mb=SOP_MAX_UPLOAD_MB,
                           editor=editor["full_name"] if editor else None,
                           trainees=db.execute("SELECT COUNT(*) FROM users WHERE role='stage1'").fetchone()[0])


# ---- the whole SOP at once: download, replace, backups -------------------
SOP_KEEP_VERSIONS = 30


def sop_snapshot(label):
    """Save the current SOP (all sections + which section each file belongs to) as a backup."""
    db = get_db()
    secs = [dict(r) for r in db.execute("SELECT * FROM sop_sections ORDER BY position, rowid")]
    files = {str(r["id"]): r["section_key"] for r in db.execute("SELECT id, section_key FROM sop_files")}
    db.execute("INSERT INTO sop_versions (created_at, created_by, label, n_sections, data) VALUES (?,?,?,?,?)",
               (now_str(), current_user()["id"], label[:150], len(secs), json.dumps(dict(sections=secs, files=files))))
    db.execute("""DELETE FROM sop_versions WHERE id NOT IN
                  (SELECT id FROM sop_versions ORDER BY id DESC LIMIT ?)""", (SOP_KEEP_VERSIONS,))


def sop_replace_all(new_sections, label, exact_keys=False, file_map=None):
    """Replace every SOP section with new_sections (one transaction, backup first).
    Sections are matched to existing ones by key (exact_keys) or by title, so their files and
    the trainees' progress stay. Files of removed sections move to Company documents."""
    db = get_db()
    me = current_user()
    sop_snapshot(label)
    existing = {r["key"]: dict(r) for r in db.execute("SELECT * FROM sop_sections")}
    by_title = {}
    for k, r in existing.items():
        by_title.setdefault(r["title"].strip().lower(), k)
    used = []
    for pos, ns in enumerate(new_sections):
        key = ns.get("key") if exact_keys else by_title.get(ns["title"].strip().lower())
        if key in used:
            key = None
        old = existing.get(key)
        body = ns.get("body") or ""
        vals = dict(
            title=ns["title"][:120],
            goal=ns["goal"] if ns.get("goal") is not None else (old["goal"] if old else ""),
            minutes=ns["minutes"] if ns.get("minutes") else (old["minutes"] if old else sop_io.estimate_minutes(body)),
            body=body,
            in_training=int(ns["in_training"]) if ns.get("in_training") is not None else (old["in_training"] if old else 1),
            hidden=int(ns["hidden"]) if ns.get("hidden") is not None else 0,
        )
        if old:
            db.execute("""UPDATE sop_sections SET title=?, goal=?, minutes=?, body=?, in_training=?, hidden=?,
                          position=?, updated_at=?, updated_by=? WHERE key=?""",
                       (vals["title"], vals["goal"], vals["minutes"], vals["body"], vals["in_training"],
                        vals["hidden"], pos * 10, now_str(), me["id"], key))
        else:
            key = key if (exact_keys and key) else "custom-" + secrets.token_hex(3)
            builtin = int(bool(ns.get("builtin"))) if exact_keys else 0
            db.execute("""INSERT INTO sop_sections (key, title, goal, minutes, body, position, in_training, hidden,
                          builtin, updated_at, updated_by) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                       (key, vals["title"], vals["goal"], vals["minutes"], vals["body"], pos * 10,
                        vals["in_training"], vals["hidden"], builtin, now_str(), me["id"]))
        used.append(key)
    removed = [k for k in existing if k not in used]
    for k in removed:
        db.execute("UPDATE sop_files SET section_key=? WHERE section_key=?", (GENERAL_KEY, k))
        db.execute("DELETE FROM sop_sections WHERE key=?", (k,))
    if file_map:      # restoring a backup: put files back where they were
        for fid, sk in file_map.items():
            if sk == GENERAL_KEY or sk in used:
                db.execute("UPDATE sop_files SET section_key=? WHERE id=?", (sk, int(fid)))
    db.commit()
    return len(used), len(removed)


def _replace_plan(new_sections):
    """What a replace would do, for the preview."""
    existing = {r["key"]: dict(r) for r in get_db().execute("SELECT * FROM sop_sections")}
    by_title = {r["title"].strip().lower(): k for k, r in existing.items()}
    nfiles = Counter(r["section_key"] for r in get_db().execute("SELECT section_key FROM sop_files"))
    matched, plan = set(), []
    for ns in new_sections:
        k = by_title.get(ns["title"].strip().lower())
        if k in matched:
            k = None
        if k:
            matched.add(k)
        plan.append(dict(ns, blocks=T.text_to_blocks(ns["body"]), match=k, files=nfiles.get(k, 0) if k else 0,
                         training=ns["in_training"] if ns["in_training"] is not None
                         else (existing[k]["in_training"] if k else 1)))
    removed = [dict(title=r["title"], files=nfiles.get(k, 0)) for k, r in existing.items() if k not in matched]
    return plan, removed


@app.route("/sop/export.<fmt>")
@admin_required
def sop_export(fmt):
    secs = sop_sections(include_hidden=True)
    stamp = now().strftime("%Y-%m-%d")
    if fmt == "docx":
        return Response(sop_io.export_docx(secs),
                        mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        headers={"Content-Disposition": f'attachment; filename="Divyanubhuti-SOP-{stamp}.docx"'})
    if fmt == "txt":
        return Response(sop_io.export_text(secs), mimetype="text/plain; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="Divyanubhuti-SOP-{stamp}.txt"'})
    abort(404)


@app.route("/sop/replace", methods=["GET", "POST"])
@admin_required
def sop_replace():
    db = get_db()
    text, source, plan, removed = None, None, None, None
    if request.method == "POST":
        action = request.form.get("action")
        if action == "upload":
            file = request.files.get("file")
            if not file or not file.filename:
                flash("Choose the new SOP file first.", "error")
                return redirect(url_for("sop_replace"))
            try:
                text = sop_io.file_to_text(file.filename, file.read())
            except ValueError as e:
                flash(str(e), "error")
                return redirect(url_for("sop_replace"))
            except Exception:
                flash("That file could not be read. Save it again as .docx or PDF and retry.", "error")
                return redirect(url_for("sop_replace"))
            source = os.path.basename(file.filename)[:120]
            if not text.strip():
                flash("No text found in that file (a scanned PDF has only pictures). Use the Word file instead.",
                      "error")
                return redirect(url_for("sop_replace"))
            if request.form.get("mode") != "now":
                action = "preview"
            else:
                action = "replace"
        else:
            text = (request.form.get("text") or "").replace("\r\n", "\n")[:400000]
            source = clean(request.form.get("source"), 120)
        if action == "preview":
            secs = sop_io.parse_text(text)
            plan, removed = _replace_plan(secs)
        elif action == "replace":
            secs = sop_io.parse_text(text)
            if not secs or not any(s["body"].strip() for s in secs):
                flash("The new SOP is empty — nothing was changed.", "error")
                return redirect(url_for("sop_replace"))
            n, gone = sop_replace_all(secs, f"Before replacing with {source or 'the edited text'}")
            audit("sop_replaced", f"{source or 'edited text'} → {n} sections, {gone} removed")
            flash(f"✓ The entire SOP was replaced — {n} sections" + (f", {gone} old sections removed (their files "
                  f"moved to Company documents)" if gone else "") + ". You can undo it below.", "success")
            return redirect(url_for("sop_replace"))
        elif action in ("restore", "reset_all"):
            if action == "restore":
                v = db.execute("SELECT * FROM sop_versions WHERE id=?", (request.form.get("vid"),)).fetchone()
                if v is None:
                    abort(404)
                data = json.loads(v["data"])
                n, _ = sop_replace_all(data["sections"], f"Before restoring the version of {v['created_at']}",
                                       exact_keys=True, file_map=data.get("files"))
                flash(f"✓ Restored the SOP from {nicedt(v['created_at'])} ({n} sections).", "success")
                audit("sop_restored", v["created_at"])
            else:
                originals = [dict(key=m["key"], title=m["title"], goal=m["goal"], minutes=m["minutes"],
                                  body=T.blocks_to_text(m["blocks"]), in_training=1, hidden=0, builtin=1)
                             for m in T.MODULES]
                sop_replace_all(originals, "Before resetting the whole SOP to the original", exact_keys=True)
                flash("✓ The whole SOP is back to the original text. You can undo it below.", "success")
                audit("sop_reset_original")
            return redirect(url_for("sop_replace"))
    if text is None:
        text = sop_io.export_text(sop_sections(include_hidden=True))
    versions = db.execute("""SELECT v.id, v.created_at, v.label, v.n_sections, u.full_name FROM sop_versions v
                             LEFT JOIN users u ON u.id=v.created_by ORDER BY v.id DESC""").fetchall()
    return render_template("sop_replace.html", text=text, source=source, plan=plan, removed=removed,
                           versions=versions, help=T.FORMAT_HELP)


def _sop_remove_file(f):
    if f["stored"]:
        path = os.path.normpath(os.path.join(SOP_DIR, f["stored"]))
        if path.startswith(os.path.normpath(SOP_DIR) + os.sep) and os.path.exists(path):
            os.remove(path)
    get_db().execute("DELETE FROM sop_file_views WHERE file_id=?", (f["id"],))
    get_db().execute("DELETE FROM sop_files WHERE id=?", (f["id"],))


def _sop_back(section_key):
    if section_key == GENERAL_KEY:
        return redirect(url_for("sop_manage") + "#general")
    return redirect(url_for("sop_edit", key=section_key) + "#files")


@app.route("/sop/files/add", methods=["POST"])
@admin_required
def sop_file_add():
    db = get_db()
    section_key = request.form.get("section_key", "")
    if section_key != GENERAL_KEY:
        _sop_section_or_404(section_key)
    title = clean(request.form.get("title"), 150)
    note = clean(request.form.get("note"), 500)
    required = 1 if request.form.get("required") else 0
    url = (request.form.get("url") or "").strip()[:1000]
    file = request.files.get("file")
    last = db.execute("SELECT COALESCE(MAX(position), 0) FROM sop_files WHERE section_key=?",
                      (section_key,)).fetchone()[0]
    if file and file.filename:
        ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
        if ext not in SOP_TYPES:
            flash("That file type isn't supported. Use PDF, MP4/WEBM/MOV video, MP3/M4A/WAV audio, "
                  "JPG/PNG image, or Word / PowerPoint / Excel.", "error")
            return _sop_back(section_key)
        kind = SOP_TYPES[ext][0]
        stored = f"{secrets.token_hex(8)}.{ext}"
        path = os.path.join(SOP_DIR, stored)
        file.save(path)
        size = os.path.getsize(path)
        original = os.path.basename(file.filename)[:200]
        db.execute("""INSERT INTO sop_files (section_key, title, note, kind, stored, original, size, required, position,
                      uploaded_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                   (section_key, title or os.path.splitext(original)[0], note, kind, stored, original, size,
                    required, last + 10, current_user()["id"], now_str()))
    elif url:
        if not re.match(r"^https?://", url, re.I):
            flash("Links must start with http:// or https://", "error")
            return _sop_back(section_key)
        db.execute("""INSERT INTO sop_files (section_key, title, note, kind, url, required, position, uploaded_by,
                      created_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                   (section_key, title or ("YouTube video" if YOUTUBE_RE.search(url) else "Link"), note, "link", url,
                    required, last + 10, current_user()["id"], now_str()))
    else:
        flash("Choose a file to upload or paste a link.", "error")
        return _sop_back(section_key)
    db.commit()
    flash("Added to the SOP.", "success")
    audit("sop_file_added", f"{title or url or ''} ({section_key})")
    return _sop_back(section_key)


@app.route("/sop/files/<int:fid>/edit", methods=["POST"])
@admin_required
def sop_file_edit(fid):
    db = get_db()
    row = db.execute("SELECT * FROM sop_files WHERE id=?", (fid,)).fetchone()
    if row is None:
        abort(404)
    action = request.form.get("action")
    if action == "delete":
        _sop_remove_file(row)
        flash(f"Removed “{row['title']}”.", "success")
        audit("sop_file_removed", row["title"])
    elif action == "required":
        db.execute("UPDATE sop_files SET required=1-required WHERE id=?", (fid,))
    elif action == "save":
        db.execute("UPDATE sop_files SET title=?, note=? WHERE id=?",
                   (clean(request.form.get("title"), 150) or row["title"], clean(request.form.get("note"), 500), fid))
    elif action in ("up", "down"):
        ids = [r[0] for r in db.execute("SELECT id FROM sop_files WHERE section_key=? ORDER BY position, id",
                                        (row["section_key"],))]
        i = ids.index(fid)
        j = i - 1 if action == "up" else i + 1
        if 0 <= j < len(ids):
            ids[i], ids[j] = ids[j], ids[i]
            for pos, x in enumerate(ids):
                db.execute("UPDATE sop_files SET position=? WHERE id=?", (pos * 10, x))
    db.commit()
    return _sop_back(row["section_key"])


@app.route("/sop/files/<int:fid>")
@login_required
def sop_file(fid):
    row = get_db().execute("SELECT * FROM sop_files WHERE id=?", (fid,)).fetchone()
    if row is None:
        abort(404)
    if row["kind"] == "link":
        _mark_seen(fid)
        return redirect(row["url"])
    path = os.path.normpath(os.path.join(SOP_DIR, row["stored"] or ""))
    if not path.startswith(os.path.normpath(SOP_DIR) + os.sep) or not os.path.exists(path):
        abort(404)
    ext = row["stored"].rsplit(".", 1)[-1]
    kind, mime = SOP_TYPES.get(ext, ("doc", "application/octet-stream"))
    download = kind == "doc" or request.args.get("dl") == "1"
    if download:
        _mark_seen(fid)
    resp = send_file(path, mimetype=mime, conditional=True, as_attachment=download,
                     download_name=row["original"] or os.path.basename(path))
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cache-Control"] = "private, max-age=3600"
    return resp


def _mark_seen(fid):
    me = current_user()
    db = get_db()
    db.execute("INSERT OR IGNORE INTO sop_file_views (file_id, user_id, seen_at) VALUES (?,?,?)",
               (fid, me["id"], now_str()))
    db.commit()


@app.route("/sop/files/<int:fid>/seen", methods=["POST"])
@login_required
def sop_seen(fid):
    if get_db().execute("SELECT 1 FROM sop_files WHERE id=?", (fid,)).fetchone() is None:
        abort(404)
    _mark_seen(fid)
    return jsonify(ok=True)


# ==========================================================================
# Home dashboards
# ==========================================================================
FIELD_ONLY_BLOCKED = {"leads", "pipeline", "partners", "lead_new"}


@app.before_request
def field_team_scope():
    me = current_user()
    if me and me["role"] == "stage3" and request.endpoint in FIELD_ONLY_BLOCKED:
        return redirect(url_for("field_home"))


@app.route("/")
@login_required
def home():
    if is_admin():
        return admin_home()
    if current_user()["role"] == "stage3":
        return redirect(url_for("field_home"))
    if current_user()["role"] in operations.OPS_ROLES:
        return redirect(url_for("ops.home"))
    return member_home()


def calls_by_day(days, user_id=None):
    db = get_db()
    start = add_days(-(days - 1))
    sql = """SELECT substr(created_at,1,10) AS day,
                    SUM(result IN ('Connected','Call back later')) AS reached,
                    SUM(result NOT IN ('Connected','Call back later')) AS missed
             FROM calls WHERE result<>'Note' AND created_at >= ?"""
    args = [start]
    if user_id:
        sql += " AND user_id=?"
        args.append(user_id)
    rows = {r["day"]: r for r in db.execute(sql + " GROUP BY day", args)}
    out = []
    for i in range(days - 1, -1, -1):
        d = now() - timedelta(days=i)
        key = d.strftime("%Y-%m-%d")
        r = rows.get(key)
        out.append(dict(label=d.strftime("%d").lstrip("0"), dow=d.strftime("%a")[:2], day=key,
                        reached=r["reached"] if r else 0, missed=r["missed"] if r else 0))
    return out


def distribution(field, options, where="1=1", args=()):
    rows = get_db().execute(
        f"SELECT l.{field} AS k, COUNT(*) AS n FROM leads l WHERE {where} GROUP BY l.{field}", args).fetchall()
    counts = {r["k"]: r["n"] for r in rows}
    items = [(o, counts.get(o, 0)) for o in options]
    unknown = sum(n for k, n in counts.items() if k not in options)
    return items, unknown


def recent_activity(limit=12, lead_where="1=1", args=()):
    return get_db().execute(
        f"""SELECT * FROM (
              SELECT 'call' AS k, c.id, c.created_at, c.lead_id, l.name AS lead_name, u.full_name AS user_name,
                     c.result AS a, c.summary AS b, c.duration_sec AS d
              FROM calls c JOIN leads l ON l.id=c.lead_id LEFT JOIN users u ON u.id=c.user_id
              WHERE {lead_where}
              UNION ALL
              SELECT 'act', a.id, a.created_at, a.lead_id, l.name, u.full_name, a.kind, a.text, 0
              FROM activities a JOIN leads l ON l.id=a.lead_id LEFT JOIN users u ON u.id=a.user_id
              WHERE {lead_where})
            ORDER BY created_at DESC, id DESC LIMIT {int(limit)}""", tuple(args) * 2).fetchall()


def admin_home():
    db = get_db()
    today, ns = today_str(), now_str()

    def one(sql, args=()):
        return db.execute(sql, args).fetchone()[0]

    phase_counts = {p: 0 for p in PHASES}
    for r in db.execute("SELECT phase, COUNT(*) n FROM leads GROUP BY phase"):
        phase_counts[r["phase"]] = r["n"]
    total = sum(phase_counts.values())

    k = dict(
        total=total,
        unassigned=one("SELECT COUNT(*) FROM leads WHERE phase='stage1' AND stage1_owner_id IS NULL"),
        transfer=phase_counts["transfer"],
        in_closing=phase_counts["stage2"],
        won=phase_counts["won"],
        overdue=one("SELECT COUNT(*) FROM leads WHERE phase IN ('stage1','stage2') AND next_action_at < ?", (ns,)),
        calls_today=one("SELECT COUNT(*) FROM calls WHERE result<>'Note' AND created_at >= ?", (today,)),
        reached_today=one("SELECT COUNT(*) FROM calls WHERE result IN ('Connected','Call back later') AND created_at >= ?", (today,)),
        talk_today=one("SELECT COALESCE(SUM(duration_sec),0) FROM calls WHERE created_at >= ?", (today,)),
        new_today=one("SELECT COUNT(*) FROM leads WHERE created_at >= ?", (today,)),
        untrained=one("SELECT COUNT(*) FROM users WHERE role='stage1' AND active=1 AND training_done_at IS NULL"),
    )
    money = db.execute(
        """SELECT COALESCE(SUM(deal_value),0) AS deal,
                  (SELECT COALESCE(SUM(p.amount),0) FROM payments p JOIN leads x ON x.id=p.lead_id WHERE x.phase='won') AS paid
           FROM leads WHERE phase='won'""").fetchone()
    month_paid = one("SELECT COALESCE(SUM(amount),0) FROM payments WHERE paid_on >= ?", (now().strftime("%Y-%m-01"),))

    funnel = [
        ("Leads", total),
        ("Allotted", one("SELECT COUNT(*) FROM leads WHERE stage1_owner_id IS NOT NULL OR stage2_owner_id IS NOT NULL")),
        ("Reached", one("SELECT COUNT(DISTINCT lead_id) FROM calls WHERE result IN ('Connected','Call back later')")),
        ("Qualified", one("SELECT COUNT(*) FROM leads WHERE transferred_at IS NOT NULL OR phase IN ('stage2','won')")),
        ("Meeting done", one("""SELECT COUNT(*) FROM leads WHERE phase='won' OR (phase='stage2' AND status IN
                                ('Meeting done','Site visit','Proposal sent','Negotiation','Agreement'))""")),
        ("Converted", phase_counts["won"]),
    ]

    temps, temp_unknown = distribution("temperature", TEMPERATURES, "l.phase IN ('stage1','transfer','stage2')")
    budgets, _ = distribution("budget", BUDGETS, "l.phase <> 'lost'")
    places = db.execute("""SELECT location_type AS k, COUNT(*) n FROM leads WHERE location_type IS NOT NULL
                           AND location_type<>'' GROUP BY location_type ORDER BY n DESC LIMIT 6""").fetchall()
    readiness = [(FLAGS[f][1], FLAGS[f][0], one(f"SELECT COUNT(*) FROM leads WHERE {f}=1 AND phase<>'lost'"))
                 for f in FLAGS]
    open_leads = one("SELECT COUNT(*) FROM leads WHERE phase<>'lost'")

    leaderboard = db.execute(
        """SELECT u.id, u.full_name, u.role, u.last_login, u.training_done_at,
              (SELECT COUNT(*) FROM leads l WHERE (u.role='stage1' AND l.stage1_owner_id=u.id AND l.phase='stage1')
                                              OR (u.role='stage2' AND l.stage2_owner_id=u.id AND l.phase='stage2')) AS active,
              (SELECT COUNT(*) FROM leads l WHERE ((u.role='stage1' AND l.stage1_owner_id=u.id AND l.phase='stage1')
                                              OR (u.role='stage2' AND l.stage2_owner_id=u.id AND l.phase='stage2'))
                                              AND l.next_action_at < :ns) AS overdue,
              (SELECT COUNT(*) FROM calls c WHERE c.user_id=u.id AND c.result<>'Note' AND c.created_at >= :today) AS calls,
              (SELECT COUNT(*) FROM calls c WHERE c.user_id=u.id AND c.result IN ('Connected','Call back later') AND c.created_at >= :today) AS reached,
              (SELECT COALESCE(SUM(duration_sec),0) FROM calls c WHERE c.user_id=u.id AND c.created_at >= :today) AS talk,
              (SELECT COUNT(*) FROM activities a WHERE a.user_id=u.id AND a.kind='transfer' AND a.created_at >= :month) AS transfers,
              (SELECT COUNT(*) FROM activities a WHERE a.user_id=u.id AND a.kind='won' AND a.created_at >= :month) AS wins
           FROM users u WHERE u.active=1 AND u.role IN ('stage1','stage2','stage3')
           ORDER BY calls DESC, u.full_name""",
        dict(ns=ns, today=today, month=now().strftime("%Y-%m-01"))).fetchall()

    meetings = db.execute(LEAD_SELECT + """ WHERE l.phase IN ('stage1','stage2') AND l.next_action_type IN (?,?,?)
                          AND l.next_action_at >= ? AND l.next_action_at < ? ORDER BY l.next_action_at LIMIT 8""",
                          (*MEETING_TYPES, today, add_days(7))).fetchall()

    return render_template(
        "home_admin.html", k=k, money=money, month_paid=month_paid, funnel=funnel,
        phase_counts=phase_counts, temps=temps, temp_unknown=temp_unknown, budgets=budgets,
        places=places, readiness=readiness, open_leads=open_leads, leaderboard=leaderboard,
        meetings=meetings, days=calls_by_day(14), recent=recent_activity(12))


def member_home():
    db = get_db()
    me = current_user()
    ns, today = now_str(), today_str()
    own_sql, own_args = owned_clause(me)
    act_sql, act_args = owned_clause(me, active_only=True)

    def one(sql, args=()):
        return db.execute(sql, args).fetchone()[0]

    home_phase = "stage1" if me["role"] == "stage1" else "stage2"
    k = dict(
        allotted=one(f"SELECT COUNT(*) FROM leads l WHERE {own_sql}", own_args),
        active=one(f"SELECT COUNT(*) FROM leads l WHERE {act_sql}", act_args),
        never=one(f"SELECT COUNT(*) FROM leads l WHERE {act_sql} AND l.call_count=0", act_args),
        due=one(f"SELECT COUNT(*) FROM leads l WHERE {act_sql} AND l.next_action_at <= ?", (*act_args, ns)),
        later=one(f"SELECT COUNT(*) FROM leads l WHERE {act_sql} AND l.next_action_at > ? AND l.next_action_at < ?",
                  (*act_args, ns, add_days(1))),
        calls_today=one("SELECT COUNT(*) FROM calls WHERE user_id=? AND result<>'Note' AND created_at >= ?", (me["id"], today)),
        reached_today=one("SELECT COUNT(*) FROM calls WHERE user_id=? AND result IN ('Connected','Call back later') AND created_at >= ?", (me["id"], today)),
        talk_today=one("SELECT COALESCE(SUM(duration_sec),0) FROM calls WHERE user_id=? AND created_at >= ?", (me["id"], today)),
        calls_total=one(f"SELECT COALESCE(SUM(l.call_count),0) FROM leads l WHERE {own_sql}", own_args),
        lost=one(f"SELECT COUNT(*) FROM leads l WHERE {own_sql} AND l.phase='lost'", own_args),
        touched=one(f"SELECT COUNT(*) FROM leads l WHERE {own_sql} AND (l.call_count>0 OR l.phase<>'{home_phase}')", own_args),
    )
    if me["role"] == "stage1":
        k["done"] = one("SELECT COUNT(*) FROM leads WHERE stage1_owner_id=? AND transferred_at IS NOT NULL", (me["id"],))
    else:
        k["done"] = one("SELECT COUNT(*) FROM leads WHERE stage2_owner_id=? AND phase='won'", (me["id"],))

    due = db.execute(LEAD_SELECT + f" WHERE {act_sql} AND l.next_action_at <= ? ORDER BY {QUEUE_ORDER} LIMIT 40",
                     (*act_args, ns)).fetchall()
    later = db.execute(LEAD_SELECT + f" WHERE {act_sql} AND l.next_action_at > ? AND l.next_action_at < ? ORDER BY l.next_action_at LIMIT 20",
                       (*act_args, ns, add_days(1))).fetchall()
    fresh = db.execute(LEAD_SELECT + f" WHERE {act_sql} AND l.call_count=0 AND l.next_action_at IS NULL ORDER BY {TEMP_ORDER}, l.allotted_at, l.id LIMIT 20",
                       act_args).fetchall()
    meetings = db.execute(LEAD_SELECT + f""" WHERE {act_sql} AND l.next_action_type IN (?,?,?)
                          AND l.next_action_at >= ? AND l.next_action_at < ? ORDER BY l.next_action_at LIMIT 8""",
                          (*act_args, *MEETING_TYPES, today, add_days(8))).fetchall()
    temps, temp_unknown = distribution("temperature", TEMPERATURES, act_sql, act_args)
    status_rows = db.execute(f"SELECT l.status AS k, COUNT(*) n FROM leads l WHERE {act_sql} GROUP BY l.status ORDER BY n DESC",
                             act_args).fetchall()
    money = None
    if me["role"] == "stage2":
        money = db.execute("""SELECT COALESCE(SUM(deal_value),0) AS deal,
                  (SELECT COALESCE(SUM(p.amount),0) FROM payments p JOIN leads x ON x.id=p.lead_id
                   WHERE x.phase='won' AND x.stage2_owner_id=:u) AS paid
                  FROM leads WHERE phase='won' AND stage2_owner_id=:u""", dict(u=me["id"])).fetchone()
    return render_template(
        "home_member.html", k=k, due=due, later=later, fresh=fresh, meetings=meetings,
        temps=temps, temp_unknown=temp_unknown, status_rows=status_rows, money=money,
        days=calls_by_day(7, me["id"]), recent=recent_activity(10, own_sql, own_args))


# ==========================================================================
# Alerts (polled by every page)
# ==========================================================================
@app.route("/api/alerts")
@login_required
def api_alerts():
    db = get_db()
    me = current_user()
    soon = fmt(now() + timedelta(hours=3))
    ns = now_str()
    extra = {}
    if me["role"] in operations.OPS_ROLES:
        links, pop, counts = operations.alert_links(me)
        return jsonify(items=[], due=sum(1 for x in links if x.get("hot")), now=ns, links=links, pop=pop,
                       approvals=counts.get("approvals", 0))
    if me["role"] == "stage3":
        rows = db.execute("""SELECT m.*, l.name, l.phone FROM field_meetings m JOIN leads l ON l.id=m.lead_id
                             WHERE m.field_user_id=? AND m.status='scheduled' AND m.scheduled_at <= ?
                             ORDER BY m.scheduled_at LIMIT 30""", (me["id"], soon)).fetchall()
        items = [dict(id=r["lead_id"], name=r["name"], phone=r["phone"], at=r["scheduled_at"],
                      when=nicedt(r["scheduled_at"]), iso=iso(r["scheduled_at"]), type=r["kind"],
                      note=r["place"] or "", temperature="", retry=0, calls=0, due=r["scheduled_at"] <= ns,
                      url=url_for("field_meeting", mid=r["id"])) for r in rows]
        return jsonify(items=items, due=sum(1 for i in items if i["due"]), now=ns)
    if me["role"] in SALES_ADMINS:
        where, args = "0", []
        extra = dict(transfer=db.execute("SELECT COUNT(*) FROM leads WHERE phase='transfer'").fetchone()[0],
                     unassigned=db.execute("SELECT COUNT(*) FROM leads WHERE phase='stage1' AND stage1_owner_id IS NULL").fetchone()[0])
    else:
        where, args = owned_clause(me, active_only=True)
    rows = db.execute(
        f"""SELECT l.id, l.name, l.phone, l.next_action_at, l.next_action_type, l.next_action_note,
                   l.temperature, l.retry_count, l.call_count
            FROM leads l WHERE {where} AND l.next_action_at IS NOT NULL AND l.next_action_at <= ?
            ORDER BY l.next_action_at LIMIT 30""", (*args, soon)).fetchall()
    items = [dict(id=r["id"], name=r["name"], phone=r["phone"], at=r["next_action_at"],
                  when=nicedt(r["next_action_at"]), iso=iso(r["next_action_at"]),
                  type=r["next_action_type"] or "Call", note=r["next_action_note"] or "",
                  temperature=r["temperature"] or "", retry=r["retry_count"], calls=r["call_count"],
                  due=r["next_action_at"] <= ns, url=url_for("lead_detail", lead_id=r["id"]))
             for r in rows]
    if me["role"] in SALES_ADMINS:
        extra["links"], extra["pop"], counts = operations.alert_links(me)
        extra["approvals"] = counts.get("approvals", 0)
    return jsonify(items=items, due=sum(1 for i in items if i["due"]), now=ns, **extra)


@app.route("/api/alerts/<int:lead_id>/snooze", methods=["POST"])
@login_required
def api_snooze(lead_id):
    lead = get_lead_or_404(lead_id)
    if not can_act(lead):
        abort(403)
    minutes = min(max(to_int(request.form.get("minutes"), 15), 5), 24 * 60)
    db = get_db()
    db.execute("UPDATE leads SET next_action_at=?, updated_at=? WHERE id=?",
               (fmt(now() + timedelta(minutes=minutes)), now_str(), lead_id))
    db.commit()
    return jsonify(ok=True)


# ==========================================================================
# Leads list
# ==========================================================================
@app.route("/leads")
@login_required
def leads():
    db = get_db()
    me = current_user()
    ns = now_str()
    q = clean(request.args.get("q"), 100)
    view = request.args.get("view", "")
    phase = request.args.get("phase", "")
    owner = request.args.get("owner", "")
    temp = request.args.get("temp", "")
    budget = request.args.get("budget", "")
    batch = clean(request.args.get("batch"), 80)
    where, args = [], []
    tabs = []

    if me["role"] in SALES_ADMINS:
        view = view or "all"
        if view == "unassigned":
            where.append("l.phase='stage1' AND l.stage1_owner_id IS NULL")
        elif view == "due":
            where.append("l.phase IN ('stage1','stage2') AND l.next_action_at <= ?")
            args.append(ns)
        if phase in PHASES:
            where.append("l.phase = ?")
            args.append(phase)
        if owner == "none":
            where.append("l.stage1_owner_id IS NULL AND l.stage2_owner_id IS NULL")
        elif owner.isdigit():
            where.append("(l.stage1_owner_id = ? OR l.stage2_owner_id = ?)")
            args += [int(owner), int(owner)]
    else:
        act_sql, act_args = owned_clause(me, active_only=True)
        own_sql, own_args = owned_clause(me)
        views = {
            "queue": ("To call now", f"{act_sql} AND (l.next_action_at <= ? OR (l.call_count=0 AND l.next_action_at IS NULL))", act_args + [ns]),
            "new": ("Never called", f"{act_sql} AND l.call_count=0", act_args),
            "followup": ("Scheduled", f"{act_sql} AND l.next_action_at > ?", act_args + [ns]),
            "retry": ("Not reached", f"{act_sql} AND l.retry_count > 0", act_args),
            "active": ("All active", act_sql, act_args),
            "done": (("Transferred" if me["role"] == "stage1" else "Converted"),
                     (f"{own_sql} AND l.transferred_at IS NOT NULL" if me["role"] == "stage1"
                      else f"{own_sql} AND l.phase='won'"), own_args),
            "closed": ("Closed", f"{own_sql} AND l.phase='lost'", own_args),
        }
        for key, (label, sql, a) in views.items():
            tabs.append((key, label, db.execute(f"SELECT COUNT(*) FROM leads l WHERE {sql}", a).fetchone()[0]))
        if me["role"] == "stage2":
            tabs.append(("overview", "All leads (view only)", None))
        view = view or "queue"
        if me["role"] == "stage2" and view == "overview":
            if phase in PHASES:
                where.append("l.phase = ?")
                args.append(phase)
        else:
            if view not in views:
                view = "queue"
            _, sql, a = views[view]
            where.append(sql)
            args += a

    if q:
        digits = norm_phone(q)
        cond = "(l.name LIKE ? OR l.city LIKE ? OR l.email LIKE ? OR l.state LIKE ?"
        args += [f"%{q}%"] * 4
        if len(digits) >= 3:
            cond += " OR l.phone LIKE ? OR l.alt_phone LIKE ?"
            args += [f"%{digits}%"] * 2
        where.append(cond + ")")
    if temp in TEMPERATURES:
        where.append("l.temperature = ?")
        args.append(temp)
    if budget in BUDGETS:
        where.append("l.budget = ?")
        args.append(budget)
    if batch:
        where.append("l.batch = ?")
        args.append(batch)

    order = QUEUE_ORDER if view in ("queue", "followup", "retry", "due", "active", "new") else "l.updated_at DESC, l.id"
    if batch and order != QUEUE_ORDER:
        order = "l.id"        # one list (e.g. one sheet tab): same order as the sheet / file it came from
    rows = db.execute(LEAD_SELECT + f" WHERE {' AND '.join(where) or '1=1'} ORDER BY {order} LIMIT 1000",
                      args).fetchall()
    batch_rows = db.execute("SELECT batch, COUNT(*) FROM leads WHERE batch IS NOT NULL GROUP BY batch "
                            "ORDER BY MAX(created_at) DESC LIMIT 80").fetchall()
    batches = [r[0] for r in batch_rows]
    batch_counts = {r[0]: r[1] for r in batch_rows}
    batch_total = db.execute("SELECT COUNT(*) FROM leads WHERE batch=?", (batch,)).fetchone()[0] if batch else 0
    return render_template("leads.html", rows=rows, q=q, view=view, phase=phase, owner=owner,
                           temp=temp, budget=budget, batch=batch, batches=batches, batch_counts=batch_counts, tabs=tabs,
                           batch_total=batch_total,
                           stage1_team=team_members("stage1"), all_team=team_members())


@app.route("/leads/assign", methods=["POST"])
@admin_required
def leads_assign():
    db = get_db()
    ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()]
    to = request.form.get("to", "")
    back = safe_next(request.form.get("back"), url_for("leads"))
    if not ids:
        flash("Tick at least one lead first.", "error")
        return redirect(back)
    members = team_members("stage1")
    names = {m["id"]: m["full_name"] for m in members}
    if to == "even":
        if not members:
            flash("Add First Impression team members first (Team page).", "error")
            return redirect(back)
        # each lead goes to whoever currently has the fewest active leads
        load = {m["id"]: db.execute("SELECT COUNT(*) FROM leads WHERE stage1_owner_id=? AND phase='stage1'",
                                    (m["id"],)).fetchone()[0] for m in members}
        plan = []
        for lead_id in ids:
            uid = min(load, key=lambda k: (load[k], names[k]))
            load[uid] += 1
            plan.append((lead_id, uid))
    elif to == "none":
        plan = [(lead_id, None) for lead_id in ids]
    elif to.isdigit() and int(to) in names:
        plan = [(lead_id, int(to)) for lead_id in ids]
    else:
        flash("Choose who to allot the leads to.", "error")
        return redirect(back)
    ts = now_str()
    moved = 0
    for lead_id, uid in plan:
        lead = db.execute("SELECT phase, stage1_owner_id FROM leads WHERE id=?", (lead_id,)).fetchone()
        if not lead or lead["phase"] != "stage1" or lead["stage1_owner_id"] == uid:
            continue
        db.execute("UPDATE leads SET stage1_owner_id=?, allotted_at=?, updated_at=? WHERE id=?",
                   (uid, ts if uid else None, ts, lead_id))
        log_activity(lead_id, "allot", f"Allotted to {names[uid]}" if uid else "Allotment removed")
        moved += 1
    db.commit()
    flash(f"Allotted {moved} lead{'s' if moved != 1 else ''}." +
          ("" if moved == len(ids) else " Leads past First Impression (or already with that person) were left as they are."), "ok")
    return redirect(back)


# ==========================================================================
# Lead add / edit
# ==========================================================================
def _lead_form_values():
    f = request.form
    return dict(
        name=clean(f.get("name"), 200),
        phone=norm_phone(f.get("phone")),
        alt_phone=norm_phone(f.get("alt_phone")),
        email=clean(f.get("email"), 200),
        city=clean(f.get("city"), 100),
        state=clean(f.get("state"), 100),
        source=clean(f.get("source"), 100),
        location_type=f.get("location_type") if f.get("location_type") in LOCATION_TYPES else None,
        budget=f.get("budget") if f.get("budget") in BUDGETS else None,
        temperature=f.get("temperature") if f.get("temperature") in TEMPERATURES else None,
        notes=clean(f.get("notes"), 5000),
    )


@app.route("/leads/new", methods=["GET", "POST"])
@roles_required(*SALES_ADMINS)       # only admins add leads; callers work what they are given
def lead_new():
    me = current_user()
    team = team_members("stage1")
    if request.method == "POST":
        v = _lead_form_values()
        if not v["name"] or not v["phone"]:
            flash("Name and phone number are required.", "error")
            return render_template("lead_form.html", c=v, is_new=True, stage1_team=team)
        dup = find_duplicate(v["phone"]) or find_duplicate(v["alt_phone"])
        if dup:
            flash(f"This number already belongs to {dup['name']} (lead #{dup['id']}).", "error")
            return render_template("lead_form.html", c=v, is_new=True, stage1_team=team)
        owner = me["id"] if me["role"] == "stage1" else to_int(request.form.get("stage1_owner_id"), None)
        if owner and owner not in {m["id"] for m in team}:
            owner = None
        ts = now_str()
        db = get_db()
        cur = db.execute(
            """INSERT INTO leads (name, phone, alt_phone, email, city, state, source, location_type, budget,
                   temperature, notes, stage1_owner_id, allotted_at, created_by, created_at, updated_at)
               VALUES (:name,:phone,:alt_phone,:email,:city,:state,:source,:location_type,:budget,
                   :temperature,:notes,:owner,:allotted,:by,:ts,:ts)""",
            dict(v, owner=owner, allotted=ts if owner else None, by=me["id"], ts=ts))
        owner_name = next((m["full_name"] for m in team if m["id"] == owner), None)
        log_activity(cur.lastrowid, "created", "Lead added" + (f" and allotted to {owner_name}" if owner_name else ""))
        db.commit()
        flash(f"Lead {v['name']} added.", "ok")
        return redirect(url_for("lead_detail", lead_id=cur.lastrowid))
    blank = dict(name="", phone=norm_phone(request.args.get("phone")), alt_phone="", email="", city="",
                 state="", source="", location_type="", budget="", temperature="", notes="")
    return render_template("lead_form.html", c=blank, is_new=True, stage1_team=team)


@app.route("/leads/<int:lead_id>/edit", methods=["GET", "POST"])
@login_required
def lead_edit(lead_id):
    lead = get_lead_or_404(lead_id)
    if not (is_admin() or can_act(lead)):
        abort(403)
    if request.method == "POST":
        v = _lead_form_values()
        if not v["name"] or not v["phone"]:
            flash("Name and phone number are required.", "error")
            return render_template("lead_form.html", c=dict(v, id=lead_id), is_new=False)
        dup = find_duplicate(v["phone"], lead_id) or find_duplicate(v["alt_phone"], lead_id)
        if dup:
            flash(f"That number already belongs to {dup['name']} (lead #{dup['id']}).", "error")
            return render_template("lead_form.html", c=dict(v, id=lead_id), is_new=False)
        db = get_db()
        db.execute("""UPDATE leads SET name=:name, phone=:phone, alt_phone=:alt_phone, email=:email, city=:city,
                         state=:state, source=:source, location_type=:location_type, budget=:budget,
                         temperature=:temperature, notes=:notes, updated_at=:ts WHERE id=:id""",
                   dict(v, ts=now_str(), id=lead_id))
        log_activity(lead_id, "edit", "Contact details updated")
        db.commit()
        flash("Details saved.", "ok")
        return redirect(url_for("lead_detail", lead_id=lead_id))
    return render_template("lead_form.html", c=lead, is_new=False)


# ==========================================================================
# Lead page + call logging
# ==========================================================================
@app.route("/leads/<int:lead_id>")
@login_required
def lead_detail(lead_id):
    lead = get_lead_or_404(lead_id)
    db = get_db()
    calls = db.execute("""SELECT c.*, u.full_name AS user_name, u.role AS user_role FROM calls c
                          LEFT JOIN users u ON u.id=c.user_id WHERE c.lead_id=?""", (lead_id,)).fetchall()
    acts = db.execute("""SELECT a.*, u.full_name AS user_name FROM activities a
                         LEFT JOIN users u ON u.id=a.user_id WHERE a.lead_id=?""", (lead_id,)).fetchall()
    timeline = sorted([("call", c) for c in calls] + [("act", a) for a in acts],
                      key=lambda x: (x[1]["created_at"], x[0] == "call", x[1]["id"]), reverse=True)
    payments = db.execute("""SELECT p.*, u.full_name AS user_name FROM payments p
                             LEFT JOIN users u ON u.id=p.recorded_by WHERE p.lead_id=? ORDER BY p.paid_on DESC, p.id DESC""",
                          (lead_id,)).fetchall()
    real_calls = [c for c in calls if c["result"] != "Note"]
    stats = dict(
        calls=len(real_calls),
        reached=sum(1 for c in real_calls if c["result"] in REACHED),
        missed=sum(1 for c in real_calls if c["result"] in RETRY_MINUTES),
        talk=sum(c["duration_sec"] or 0 for c in real_calls),
        recordings=sum(1 for c in calls if c["recording"]),
        stage1=sum(1 for c in real_calls if c["phase"] == "stage1"),
        stage2=sum(1 for c in real_calls if c["phase"] in ("stage2", "won")),
    )
    checklist = set(fromjson(lead["checklist"]))
    field = get_db().execute("""SELECT m.*, u.full_name AS field_name FROM field_meetings m
                                JOIN users u ON u.id=m.field_user_id WHERE m.lead_id=?
                                ORDER BY m.scheduled_at DESC""", (lead_id,)).fetchall()
    return render_template("lead_detail.html", c=lead, timeline=timeline, payments=payments,
                           stats=stats, checklist=checklist, field=field, field_team=field_team_load(),
                           can_field=can_book_field(lead),
                           stage1_team=team_members("stage1"), stage2_team=team_members("stage2"),
                           rec_ok=can_record_calls(current_user()))


# ==========================================================================
# Field Meetings team (Category 3)
# ==========================================================================
FIELD_PHOTO_DIR = os.path.join(DATA_DIR, "meetings")
os.makedirs(FIELD_PHOTO_DIR, exist_ok=True)
PHOTO_TYPES = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}


def field_team_load():
    return get_db().execute(
        """SELECT u.id, u.full_name,
                  (SELECT COUNT(*) FROM field_meetings m WHERE m.field_user_id=u.id AND m.status='scheduled'
                     AND m.scheduled_at >= ?) AS upcoming
           FROM users u WHERE u.role='stage3' AND u.active=1 ORDER BY u.full_name""", (today_str(),)).fetchall()


def can_book_field(lead):
    return can_act(lead) and lead["phase"] in ("stage1", "stage2", "won")


def _meeting_or_404(mid):
    m = get_db().execute("""SELECT m.*, u.full_name AS field_name, b.full_name AS booked_by
                            FROM field_meetings m JOIN users u ON u.id=m.field_user_id
                            LEFT JOIN users b ON b.id=m.created_by WHERE m.id=?""", (mid,)).fetchone()
    if m is None:
        abort(404)
    me = current_user()
    if me["role"] == "stage3" and m["field_user_id"] != me["id"]:
        abort(403)
    get_lead_or_404(m["lead_id"])        # everyone else: normal lead access rules
    return m


@app.route("/leads/<int:lead_id>/field-meeting", methods=["POST"])
@login_required
def field_book(lead_id):
    lead = get_lead_or_404(lead_id)
    if not can_book_field(lead):
        abort(403)
    db = get_db()
    fid = to_int(request.form.get("field_user_id"))
    person = db.execute("SELECT * FROM users WHERE id=? AND role='stage3' AND active=1", (fid,)).fetchone()
    when = parse_dt(request.form.get("date"), request.form.get("time"))
    kind = request.form.get("kind") if request.form.get("kind") in FIELD_KINDS else FIELD_KINDS[0]
    if not person or not when:
        flash("Choose the field team member and the date & time of the meeting.", "error")
        return redirect(url_for("lead_detail", lead_id=lead_id) + "#field")
    if when < now_str():
        flash("That time has already passed.", "error")
        return redirect(url_for("lead_detail", lead_id=lead_id) + "#field")
    place = clean(request.form.get("place"), 300) or ", ".join(x for x in (lead["city"], lead["state"]) if x)
    db.execute("""INSERT INTO field_meetings (lead_id, field_user_id, scheduled_at, kind, place, brief, created_by,
                  created_at) VALUES (?,?,?,?,?,?,?,?)""",
               (lead_id, fid, when, kind, place, clean(request.form.get("brief"), 2000), current_user()["id"],
                now_str()))
    log_activity(lead_id, "meeting", f"{kind} booked with {person['full_name']} (field) for {nicedt(when)}"
                 + (f" at {place}" if place else ""))
    db.commit()
    flash(f"{kind} booked with {person['full_name']} on {nicedt(when)}. They see it in their meetings and get an alert.",
          "ok")
    return redirect(url_for("lead_detail", lead_id=lead_id) + "#field")


@app.route("/field")
@roles_required("stage3", "stage2", "admin", "bd_admin")
def field_home():
    me = current_user()
    db = get_db()
    who = me["id"]
    team_view = me["role"] in TEAM_VIEWERS
    if team_view:
        who = to_int(request.args.get("who")) or None
    base = """SELECT m.*, l.name, l.phone, l.city, l.temperature, l.budget, l.call_count, l.phase,
                     u.full_name AS field_name FROM field_meetings m JOIN leads l ON l.id=m.lead_id
              JOIN users u ON u.id=m.field_user_id WHERE 1=1""" + (" AND m.field_user_id=?" if who else "")
    a = [who] if who else []
    today, tomorrow, ns = today_str(), add_days(1), now_str()
    todays = db.execute(base + " AND m.status='scheduled' AND m.scheduled_at >= ? AND m.scheduled_at < ? "
                        "ORDER BY m.scheduled_at", (*a, today, tomorrow)).fetchall()
    pending = db.execute(base + " AND m.status='scheduled' AND m.scheduled_at < ? ORDER BY m.scheduled_at",
                         (*a, today)).fetchall()
    upcoming = db.execute(base + " AND m.status='scheduled' AND m.scheduled_at >= ? ORDER BY m.scheduled_at LIMIT 40",
                          (*a, tomorrow)).fetchall()
    done = db.execute(base + " AND m.status<>'scheduled' ORDER BY m.done_at DESC LIMIT 25", a).fetchall()
    month = now().strftime("%Y-%m-01")
    k = dict(today=len(todays), pending=len(pending), upcoming=len(upcoming),
             month_done=db.execute("SELECT COUNT(*) FROM field_meetings WHERE status<>'scheduled' AND done_at >= ?"
                                   + (" AND field_user_id=?" if who else ""), (month, *a)).fetchone()[0],
             month_met=db.execute("SELECT COUNT(*) FROM field_meetings WHERE status='met' AND done_at >= ?"
                                  + (" AND field_user_id=?" if who else ""), (month, *a)).fetchone()[0])
    return render_template("field_home.html", todays=todays, pending=pending, upcoming=upcoming, done=done, k=k,
                           now_s=ns, team=field_team_load() if team_view else [], who=who, team_view=team_view)


@app.route("/field/<int:mid>", methods=["GET", "POST"])
@login_required
def field_meeting(mid):
    m = _meeting_or_404(mid)
    me = current_user()
    db = get_db()
    lead = get_lead_or_404(m["lead_id"])
    mine = me["role"] == "stage3" and m["field_user_id"] == me["id"]
    can_record = (mine or me["role"] in SALES_ADMINS) and m["status"] == "scheduled"
    if request.method == "POST":
        action = request.form.get("action")
        if action == "checkin" and mine and m["status"] == "scheduled":
            try:
                lat, lng = float(request.form.get("lat")), float(request.form.get("lng"))
                acc = float(request.form.get("acc") or 0)
                assert -90 <= lat <= 90 and -180 <= lng <= 180
            except (TypeError, ValueError, AssertionError):
                return jsonify(ok=False, error="Location not available."), 400
            db.execute("UPDATE field_meetings SET checkin_at=?, checkin_lat=?, checkin_lng=?, checkin_acc=? WHERE id=?",
                       (now_str(), lat, lng, acc, mid))
            log_activity(m["lead_id"], "meeting", f"{me['full_name']} checked in for the {m['kind'].lower()}")
            db.commit()
            return jsonify(ok=True, at=nicedt(now_str()))
        if action == "cancel" and m["status"] == "scheduled" and (
                me["role"] in SALES_ADMINS or m["created_by"] == me["id"] or can_act(lead)):
            db.execute("UPDATE field_meetings SET status='cancelled', done_at=?, done_by=?, outcome_note=? WHERE id=?",
                       (now_str(), me["id"], clean(request.form.get("reason"), 300) or "Cancelled by the booker", mid))
            log_activity(m["lead_id"], "meeting", f"Field {m['kind'].lower()} with {m['field_name']} cancelled")
            db.commit()
            flash("Meeting cancelled.", "ok")
            return redirect(url_for("lead_detail", lead_id=m["lead_id"]) + "#field")
        if action != "outcome" or not can_record:
            abort(403)
        status = request.form.get("status")
        if status not in FIELD_OUTCOMES:
            flash("Choose what happened.", "error")
            return redirect(url_for("field_meeting", mid=mid))
        note = clean(request.form.get("note"), 4000)
        interest = request.form.get("interest") if request.form.get("interest") in TEMPERATURES else None
        nxt = request.form.get("next_step") if request.form.get("next_step") in FIELD_NEXT else None
        new_when = parse_dt(request.form.get("new_date"), request.form.get("new_time"))
        if status == "met" and not note:
            flash("Write a few lines about the meeting — the closer needs them.", "error")
            return redirect(url_for("field_meeting", mid=mid))
        if status == "rescheduled" and (not new_when or new_when < now_str()):
            flash("Choose the new date and time.", "error")
            return redirect(url_for("field_meeting", mid=mid))
        photo = None
        f = request.files.get("photo")
        if f and f.filename:
            ext = f.filename.rsplit(".", 1)[-1].lower() if "." in f.filename else ""
            if ext not in PHOTO_TYPES:
                flash("The photo must be JPG, PNG or WEBP.", "error")
                return redirect(url_for("field_meeting", mid=mid))
            photo = f"{mid}-{secrets.token_hex(4)}.{ext}"
            f.save(os.path.join(FIELD_PHOTO_DIR, photo))
        db.execute("""UPDATE field_meetings SET status=?, outcome_note=?, interest=?, next_step=?, done_at=?, done_by=?,
                      photo=COALESCE(?, photo) WHERE id=?""",
                   (status, note, interest, nxt, now_str(), me["id"], photo, mid))
        text = f"Field {m['kind'].lower()} by {m['field_name']}: {FIELD_OUTCOMES[status]}"
        if nxt:
            text += f" · next: {nxt}"
        if note:
            text += f" — {note}"
        log_activity(m["lead_id"], "meeting", text)
        upd = {}
        if interest:
            upd["temperature"] = interest
        if status == "rescheduled":
            db.execute("""INSERT INTO field_meetings (lead_id, field_user_id, scheduled_at, kind, place, brief, created_by,
                          created_at) VALUES (?,?,?,?,?,?,?,?)""",
                       (m["lead_id"], m["field_user_id"], new_when, m["kind"], m["place"], m["brief"], me["id"], now_str()))
            log_activity(m["lead_id"], "meeting", f"New {m['kind'].lower()} time: {nicedt(new_when)}")
        elif lead["phase"] in ("stage1", "stage2"):
            # hand the result straight back to the caller / closer: it pops up in their queue now
            upd.update(next_action_at=now_str(), next_action_type="Call",
                       next_action_note=f"Field meeting result: {FIELD_OUTCOMES[status]}" + (f" · {nxt}" if nxt else ""))
        if upd:
            upd["updated_at"] = now_str()
            db.execute("UPDATE leads SET " + ", ".join(f"{k}=?" for k in upd) + " WHERE id=?", (*upd.values(), m["lead_id"]))
        db.commit()
        flash("Meeting result saved and sent to the lead's owner.", "ok")
        return redirect(url_for("field_home") if mine else url_for("lead_detail", lead_id=m["lead_id"]))
    history = db.execute("""SELECT * FROM activities WHERE lead_id=? AND kind IN ('call','meeting','transfer','status')
                            ORDER BY id DESC LIMIT 12""", (m["lead_id"],)).fetchall()
    last_calls = db.execute("SELECT * FROM calls WHERE lead_id=? AND summary IS NOT NULL AND summary<>'' "
                            "ORDER BY id DESC LIMIT 3", (m["lead_id"],)).fetchall()
    return render_template("field_meeting.html", m=m, c=lead, mine=mine, can_record=can_record, history=history,
                           last_calls=last_calls, outcomes=FIELD_OUTCOMES, next_steps=FIELD_NEXT,
                           can_cancel=m["status"] == "scheduled" and not mine and (
                               me["role"] in SALES_ADMINS or m["created_by"] == me["id"] or can_act(lead)))


@app.route("/field/<int:mid>/photo")
@login_required
def field_photo(mid):
    m = _meeting_or_404(mid)
    if not m["photo"]:
        abort(404)
    ext = m["photo"].rsplit(".", 1)[-1]
    return send_file(os.path.join(FIELD_PHOTO_DIR, os.path.basename(m["photo"])), mimetype=PHOTO_TYPES.get(ext))


def _save_recording(call_id, lead_id, file):
    if not file or not file.filename:
        return None
    mime = (file.mimetype or "").lower()
    ext = "m4a" if ("mp4" in mime or "aac" in mime) else "ogg" if "ogg" in mime else "webm"
    folder = os.path.join(REC_DIR, str(lead_id))
    os.makedirs(folder, exist_ok=True)
    name = f"{call_id}-{secrets.token_hex(4)}.{ext}"
    file.save(os.path.join(folder, name))
    return f"{lead_id}/{name}"


def _clean_transcript(raw):
    try:
        data = json.loads(raw or "[]")
    except ValueError:
        return None
    out = []
    if isinstance(data, list):
        for seg in data[:3000]:
            if isinstance(seg, dict) and str(seg.get("text", "")).strip():
                try:
                    t = round(float(seg.get("t") or 0), 1)
                except (TypeError, ValueError):
                    t = 0
                out.append({"t": t, "text": str(seg["text"]).strip()[:1000]})
    return json.dumps(out, ensure_ascii=False) if out else None


@app.route("/leads/<int:lead_id>/call", methods=["POST"])
@login_required
def lead_call(lead_id):
    lead = get_lead_or_404(lead_id)
    wants_json = request.headers.get("X-Requested-With") == "fetch"

    def fail(msg, code=400):
        if wants_json:
            return jsonify(ok=False, error=msg), code
        flash(msg, "error")
        return redirect(url_for("lead_detail", lead_id=lead_id))

    if not can_act(lead):
        return fail("You can only view this lead.", 403)
    rec_ok = can_record_calls(current_user())
    f = request.form
    db = get_db()
    me = current_user()
    ts = now()
    tss = fmt(ts)
    note_only = f.get("mode") == "note"
    result = "Note" if note_only else (f.get("result") if f.get("result") in CALL_RESULTS else "Connected")
    duration = 0 if note_only else min(max(to_int(f.get("duration_sec")), 0), 6 * 3600)
    summary = clean(f.get("summary"), 5000)
    phase, status = lead["phase"], lead["status"]
    next_at = parse_dt(f.get("next_date"), f.get("next_time"))
    next_type = f.get("next_type") if f.get("next_type") in NEXT_ACTIONS else "Call"
    next_note = clean(f.get("next_note"), 300)
    upd, events = {}, []

    if result in RETRY_MINUTES:
        retry = lead["retry_count"] + 1
        upd["retry_count"] = retry
        if not next_at:
            if retry >= MAX_RETRIES:
                next_at = add_days(1) + " 11:00"
            else:
                next_at = fmt(ts + timedelta(minutes=RETRY_MINUTES[result]))
            next_type = "Call"
            next_note = f"Auto-retry after '{result}' (miss #{retry})"
        if phase == "stage1" and status in ("New", "Trying to reach"):
            status = "Trying to reach"
    elif result in ("Not interested", "Wrong number"):
        if phase in ("stage1", "stage2"):
            phase, status = "lost", result
            upd["lost_reason"] = result + (f": {summary}" if summary else "")
            events.append(("lost", f"Closed – {result}"))
        next_at = None
    else:
        if result in REACHED:
            upd["retry_count"] = 0
        for field, options in (("temperature", TEMPERATURES), ("budget", BUDGETS),
                               ("location_type", LOCATION_TYPES)):
            if f.get(field) in options:
                upd[field] = f.get(field)
        for flag in FLAGS:
            if f.get(flag) in ("1", "0"):
                upd[flag] = int(f.get(flag))
        if clean(f.get("city")):
            upd["city"] = clean(f.get("city"), 100)
        if result == "Call back later" and not next_at:
            next_at, next_type = fmt(ts + timedelta(minutes=60)), "Call"
        choice = f.get("status", "")
        if phase == "stage1":
            if choice in STAGE1_STATUSES:
                status = choice
            elif choice == "__transfer":
                phase, status = "transfer", "Awaiting closer"
                note = clean(f.get("transfer_note"), 2000) or summary
                upd.update(transferred_at=tss, transferred_by=me["id"], transfer_note=note)
                events.append(("transfer", "Transferred to Closing Team" + (f" – {note}" if note else "")))
            elif choice == "__lost":
                phase, status = "lost", "Not interested"
                upd["lost_reason"] = "Not interested" + (f": {summary}" if summary else "")
                events.append(("lost", "Closed – not interested"))
                next_at = None
            elif status in ("New", "Trying to reach") and result in REACHED:
                status = "Follow-up"
        elif phase == "stage2":
            if choice in STAGE2_STATUSES:
                status = choice
            elif choice == "__won":
                model = f.get("deal_model") if f.get("deal_model") in FRANCHISE_MODELS else "Custom deal"
                value = to_int(f.get("deal_value")) or FRANCHISE_MODELS.get(model) or 0
                if value <= 0:
                    return fail("Enter the deal amount to mark this lead as converted.")
                phase, status = "won", "Converted"
                upd.update(converted_at=tss, deal_model=model, deal_value=value,
                           payment_due_on=parse_date(f.get("payment_due_on")),
                           checklist=json.dumps(["agreement"]))
                events.append(("won", f"Converted 🎉 {model} · {inr(value)}"))
            elif choice == "__lost":
                phase, status = "lost", "Lost"
                upd["lost_reason"] = clean(f.get("lost_reason"), 300) or summary or "Lost"
                events.append(("lost", "Closed – " + upd["lost_reason"]))
                next_at = None

    attempt_no = None if note_only else lead["call_count"] + 1
    cur = db.execute(
        """INSERT INTO calls (lead_id, user_id, phase, result, attempt_no, started_at, duration_sec, temperature,
               budget, summary, status_before, status_after, next_action_at, next_action_type, transcript, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (lead_id, me["id"], lead["phase"], result, attempt_no, fmt(ts - timedelta(seconds=duration)), duration,
         upd.get("temperature", lead["temperature"]), upd.get("budget", lead["budget"]), summary,
         lead["status"], status, next_at, next_type if next_at else None,
         _clean_transcript(f.get("transcript")) if rec_ok else None, tss))
    call_id = cur.lastrowid
    rec = _save_recording(call_id, lead_id, request.files.get("audio")) if rec_ok else None
    if rec:
        db.execute("UPDATE calls SET recording=? WHERE id=?", (rec, call_id))

    upd.update(phase=phase, status=status, next_action_at=next_at,
               next_action_type=next_type if next_at else None,
               next_action_note=next_note if next_at else None, updated_at=tss)
    if not note_only:
        upd.update(last_call_at=tss, last_result=result)
    sets = ", ".join(f"{k}=:{k}" for k in upd)
    db.execute(f"UPDATE leads SET {sets}{', call_count=call_count+1' if not note_only else ''} WHERE id=:id",
               dict(upd, id=lead_id))
    booking = to_int(f.get("booking_amount"))
    if upd.get("phase") == "won" and lead["phase"] != "won" and booking > 0:
        db.execute("""INSERT INTO payments (lead_id, amount, paid_on, mode, reference, note, recorded_by, created_at)
                      VALUES (?,?,?,?,?,?,?,?)""",
                   (lead_id, booking, today_str(),
                    f.get("booking_mode") if f.get("booking_mode") in PAYMENT_MODES else None,
                    clean(f.get("booking_ref"), 100), "Booking amount", me["id"], tss))
        events.append(("payment", f"Booking amount received: {inr(booking)}"))
    for kind, text in events:
        log_activity(lead_id, kind, text)
    db.commit()

    if result in RETRY_MINUTES:
        msg = f"Saved '{result}' (call #{attempt_no}). Auto-retry {nicedt(next_at)}."
    elif phase == "transfer" and lead["phase"] == "stage1":
        msg = f"{lead['name']} transferred to the Closing Team. Admin will assign a closer."
    elif phase == "won" and lead["phase"] != "won":
        msg = f"Congratulations! {lead['name']} is now a franchise partner 🎉"
    else:
        msg = "Saved." + (f" Next: {next_type} {nicedt(next_at)}." if next_at else "")
    flash(msg, "ok")
    target = url_for("lead_detail", lead_id=lead_id)
    if f.get("then") == "queue":
        target = url_for("leads", view="queue")
    elif f.get("then") == "home":
        target = url_for("home")
    if wants_json:
        return jsonify(ok=True, redirect=target)
    return redirect(target)


@app.route("/recordings/<int:call_id>")
@login_required
def recording(call_id):
    row = get_db().execute("SELECT * FROM calls WHERE id=?", (call_id,)).fetchone()
    if row is None or not row["recording"]:
        abort(404)
    get_lead_or_404(row["lead_id"])     # access check
    base = os.path.normpath(REC_DIR)
    path = os.path.normpath(os.path.join(base, row["recording"]))
    if not path.startswith(base + os.sep) or not os.path.exists(path):
        abort(404)
    return send_file(path, conditional=True,
                     download_name=f"call-{call_id}{os.path.splitext(path)[1]}")


@app.route("/team-activity")
@roles_required(*TEAM_VIEWERS)
def team_activity():
    """What Category 1, 2 and 3 are doing today: per person numbers + a live feed. Category 2 sees it read-only."""
    db = get_db()
    day = clean(request.args.get("day"), 10) or today_str()
    nxt = (datetime.strptime(day, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d") if re.match(r"\d{4}-\d{2}-\d{2}$", day) else add_days(1)
    people = db.execute(
        """SELECT u.id, u.full_name, u.role,
              (SELECT COUNT(*) FROM calls c WHERE c.user_id=u.id AND c.result<>'Note' AND c.created_at>=? AND c.created_at<?) AS calls,
              (SELECT COALESCE(SUM(c.duration_sec),0) FROM calls c WHERE c.user_id=u.id AND c.created_at>=? AND c.created_at<?) AS talk,
              (SELECT COUNT(*) FROM activities a WHERE a.user_id=u.id AND a.kind='transfer' AND a.created_at>=? AND a.created_at<?) AS transfers,
              (SELECT COUNT(*) FROM activities a WHERE a.user_id=u.id AND a.kind='won' AND a.created_at>=? AND a.created_at<?) AS won,
              (SELECT COUNT(*) FROM field_meetings m WHERE m.field_user_id=u.id AND m.scheduled_at>=? AND m.scheduled_at<?) AS meetings,
              (SELECT COUNT(*) FROM field_meetings m WHERE m.field_user_id=u.id AND m.status<>'scheduled' AND m.done_at>=? AND m.done_at<?) AS met,
              (SELECT COUNT(*) FROM leads l WHERE (u.role='stage1' AND l.stage1_owner_id=u.id AND l.phase='stage1')
                                              OR (u.role='stage2' AND l.stage2_owner_id=u.id AND l.phase='stage2')) AS active,
              (SELECT MAX(c.created_at) FROM calls c WHERE c.user_id=u.id) AS last_call
           FROM users u WHERE u.role IN ('stage1','stage2','stage3') AND u.active=1
           ORDER BY u.role, u.full_name""", (day, nxt) * 6).fetchall()
    feed = db.execute(
        """SELECT * FROM (
             SELECT 'call' AS t, c.id, c.lead_id, c.created_at AS at, c.result AS what, c.summary AS note, c.duration_sec AS dur,
                    (c.transcript IS NOT NULL AND c.transcript NOT IN ('','[]')) AS has_tr, u.full_name AS who, u.role AS role, l.name AS lead
               FROM calls c JOIN users u ON u.id=c.user_id JOIN leads l ON l.id=c.lead_id WHERE c.created_at>=? AND c.created_at<?
             UNION ALL
             SELECT 'act', a.id, a.lead_id, a.created_at, a.kind, a.text, 0, 0, u.full_name, u.role, l.name
               FROM activities a JOIN users u ON u.id=a.user_id JOIN leads l ON l.id=a.lead_id
              WHERE a.created_at>=? AND a.created_at<? AND a.kind IN ('transfer','won','lost','meeting','assign2')
                AND u.role IN ('stage1','stage2','stage3')
           ) ORDER BY at DESC LIMIT 80""", (day, nxt, day, nxt)).fetchall()
    return render_template("team_activity.html", people=people, feed=feed, day=day)


@app.route("/transcripts")
@roles_required("admin", "bd_admin", "stage1", "stage2")
def transcripts():
    """Every call that has a transcript or recording: admins see all, callers see their own calls."""
    me = current_user()
    db = get_db()
    q = clean(request.args.get("q"), 80)
    who = to_int(request.args.get("user")) if me["role"] in TEAM_VIEWERS else me["id"]
    d_from, d_to = clean(request.args.get("from"), 10), clean(request.args.get("to"), 10)
    where = ["c.result<>'Note'", "((c.transcript IS NOT NULL AND c.transcript NOT IN ('', '[]')) OR c.recording IS NOT NULL)"]
    args = []
    if who:
        where.append("c.user_id=?"); args.append(who)
    if q:
        where.append("(l.name LIKE ? OR l.phone LIKE ? OR c.transcript LIKE ? OR c.summary LIKE ?)")
        args += [f"%{q}%"] * 4
    if d_from:
        where.append("c.created_at >= ?"); args.append(d_from)
    if d_to:
        where.append("c.created_at < ?"); args.append(d_to + " 99")
    rows = db.execute(f"""SELECT c.*, l.name AS lead_name, l.phone AS lead_phone, u.full_name AS user_name
                          FROM calls c JOIN leads l ON l.id=c.lead_id LEFT JOIN users u ON u.id=c.user_id
                          WHERE {' AND '.join(where)} ORDER BY c.created_at DESC LIMIT 200""", args).fetchall()
    items = []
    for r in rows:
        segs = fromjson(r["transcript"]) or []
        text = " ".join(x.get("text", "") for x in segs)
        hit = ""
        if q and q.lower() in text.lower():
            i = text.lower().index(q.lower())
            hit = ("…" if i > 40 else "") + text[max(0, i - 40):i + 80] + "…"
        items.append(dict(c=r, lines=len(segs), preview=hit or text[:140]))
    callers = db.execute("SELECT id, full_name FROM users WHERE role IN ('stage1','stage2') ORDER BY full_name").fetchall() \
        if me["role"] in TEAM_VIEWERS else []
    return render_template("transcripts.html", items=items, q=q, who=who, d_from=d_from, d_to=d_to, callers=callers)


@app.route("/calls/<int:call_id>/transcript")
@login_required
def call_transcript(call_id):
    db = get_db()
    c = db.execute("""SELECT c.*, u.full_name AS user_name, u.role AS user_role FROM calls c
                      LEFT JOIN users u ON u.id=c.user_id WHERE c.id=?""", (call_id,)).fetchone()
    if c is None:
        abort(404)
    lead = get_lead_or_404(c["lead_id"])     # access check
    segs = fromjson(c["transcript"]) or []
    if request.args.get("download"):
        lines = [f"Call #{c['attempt_no'] or '?'} with {lead['name']} ({lead['phone']})",
                 f"{c['created_at']} · {c['user_name'] or ''} · {c['result']} · {mmss(c['duration_sec'] or 0)}", ""]
        if c["summary"]:
            lines += ["Summary: " + c["summary"], ""]
        lines += [f"[{mmss(x.get('t', 0))}] {x.get('text', '')}" for x in segs]
        audit("transcript_downloaded", f"call {call_id}")
        return Response("\n".join(lines), mimetype="text/plain; charset=utf-8",
                        headers={"Content-Disposition": f"attachment; filename=transcript-call-{call_id}.txt"})
    return render_template("call_transcript.html", c=c, lead=lead, segs=segs)


@app.route("/calls/<int:call_id>/delete", methods=["POST"])
@admin_required
def call_delete(call_id):
    db = get_db()
    row = db.execute("SELECT * FROM calls WHERE id=?", (call_id,)).fetchone()
    if row is None:
        abort(404)
    audit("call_deleted", f"call #{call_id} on lead #{row['lead_id']}")
    if row["recording"]:
        try:
            os.remove(os.path.join(REC_DIR, row["recording"]))
        except OSError:
            pass
    db.execute("DELETE FROM calls WHERE id=?", (call_id,))
    if row["result"] != "Note":
        db.execute("UPDATE leads SET call_count=MAX(call_count-1,0) WHERE id=?", (row["lead_id"],))
    db.commit()
    flash("Call entry removed.", "ok")
    return redirect(url_for("lead_detail", lead_id=row["lead_id"]))


def delete_leads(ids):
    """Delete leads with their calls, recordings, payments, meetings and meeting photos. Returns how many."""
    db = get_db()
    gone = 0
    for lead_id in ids:
        lead = db.execute("SELECT id, name, phone FROM leads WHERE id=?", (lead_id,)).fetchone()
        if lead is None:
            continue
        photos = [r[0] for r in db.execute("SELECT photo FROM field_meetings WHERE lead_id=? AND photo IS NOT NULL", (lead_id,))]
        db.execute("DELETE FROM leads WHERE id=?", (lead_id,))
        shutil.rmtree(os.path.join(REC_DIR, str(lead_id)), ignore_errors=True)
        for ph in photos:
            try:
                os.remove(os.path.join(FIELD_PHOTO_DIR, os.path.basename(ph)))
            except OSError:
                pass
        gone += 1
    db.commit()
    return gone


@app.route("/leads/delete", methods=["POST"])
@admin_required
def leads_delete():
    """Delete the ticked leads, or every lead in one list (batch)."""
    db = get_db()
    back = safe_next(request.form.get("back"), url_for("leads"))
    batch = clean(request.form.get("delete_batch"), 80)
    if batch:
        ids = [r[0] for r in db.execute("SELECT id FROM leads WHERE batch=?", (batch,))]
        what = f"list “{batch}”"
        back = url_for("leads")
    else:
        ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()]
        what = "selected leads"
    if not ids:
        flash("Tick at least one lead first.", "error")
        return redirect(back)
    n = delete_leads(ids)
    audit("leads_bulk_deleted", f"{n} leads ({what})")
    flash(f"Deleted {n} lead{'s' if n != 1 else ''} with their calls, recordings and payments.", "ok")
    return redirect(back)


# ---- admin actions on one lead -------------------------------------------
@app.route("/leads/<int:lead_id>/admin", methods=["POST"])
@admin_required
def lead_admin(lead_id):
    lead = get_lead_or_404(lead_id)
    db = get_db()
    action = request.form.get("action")
    ts = now_str()
    uid = to_int(request.form.get("user_id"), None)
    user = db.execute("SELECT * FROM users WHERE id=? AND active=1", (uid,)).fetchone() if uid else None

    if action == "assign1":
        if user and user["role"] != "stage1":
            abort(400)
        db.execute("UPDATE leads SET stage1_owner_id=?, allotted_at=?, updated_at=? WHERE id=?",
                   (uid if user else None, ts if user else None, ts, lead_id))
        log_activity(lead_id, "allot", f"Allotted to {user['full_name']}" if user else "Allotment removed")
    elif action == "assign2":
        if not user or user["role"] != "stage2":
            flash("Choose a Closing Team member.", "error")
            return redirect(url_for("lead_detail", lead_id=lead_id))
        new_phase = "stage2" if lead["phase"] in ("stage1", "transfer", "lost") else lead["phase"]
        new_status = "Received" if new_phase == "stage2" and lead["phase"] != "stage2" else lead["status"]
        db.execute("""UPDATE leads SET stage2_owner_id=?, phase=?, status=?, updated_at=?,
                      transferred_at=COALESCE(transferred_at, ?) WHERE id=?""",
                   (uid, new_phase, new_status, ts, ts, lead_id))
        log_activity(lead_id, "assign2", f"Assigned to closer {user['full_name']}")
    elif action == "send_back":
        db.execute("UPDATE leads SET phase='stage1', status='Follow-up', updated_at=? WHERE id=?", (ts, lead_id))
        note = clean(request.form.get("note"), 300)
        log_activity(lead_id, "phase", "Sent back to First Impression" + (f" – {note}" if note else ""))
    elif action == "reopen":
        new_phase = "stage2" if lead["stage2_owner_id"] else "stage1"
        db.execute("""UPDATE leads SET phase=?, status=?, lost_reason=NULL, retry_count=0, updated_at=?
                      WHERE id=?""", (new_phase, "Received" if new_phase == "stage2" else "Follow-up", ts, lead_id))
        log_activity(lead_id, "phase", "Lead reopened")
    elif action == "delete":
        delete_leads([lead_id])
        flash(f"Deleted {lead['name']} with all calls, recordings and payments.", "ok")
        audit("lead_deleted", f"#{lead_id} {lead['name']} {lead['phone']}")
        return redirect(url_for("leads"))
    else:
        abort(400)
    db.commit()
    flash("Updated.", "ok")
    return redirect(url_for("lead_detail", lead_id=lead_id))


# ==========================================================================
# Transfers (admin assigns closers)
# ==========================================================================
@app.route("/transfers", methods=["GET", "POST"])
@admin_required
def transfers():
    db = get_db()
    if request.method == "POST":
        lead_id = to_int(request.form.get("lead_id"))
        uid = to_int(request.form.get("user_id"))
        user = db.execute("SELECT * FROM users WHERE id=? AND role='stage2' AND active=1", (uid,)).fetchone()
        lead = db.execute("SELECT * FROM leads WHERE id=? AND phase='transfer'", (lead_id,)).fetchone()
        if not user or not lead:
            flash("Choose a Closing Team member.", "error")
        else:
            db.execute("UPDATE leads SET stage2_owner_id=?, phase='stage2', status='Received', updated_at=? WHERE id=?",
                       (uid, now_str(), lead_id))
            log_activity(lead_id, "assign2", f"Assigned to closer {user['full_name']}")
            db.commit()
            flash(f"{lead['name']} assigned to {user['full_name']}.", "ok")
        return redirect(url_for("transfers"))
    rows = db.execute(LEAD_SELECT + " WHERE l.phase='transfer' ORDER BY l.transferred_at").fetchall()
    closers = db.execute(
        """SELECT u.*, (SELECT COUNT(*) FROM leads l WHERE l.stage2_owner_id=u.id AND l.phase='stage2') AS load,
                  (SELECT COUNT(*) FROM leads l WHERE l.stage2_owner_id=u.id AND l.phase='won') AS wins
           FROM users u WHERE u.role='stage2' AND u.active=1 ORDER BY load, u.full_name""").fetchall()
    return render_template("transfers.html", rows=rows, closers=closers)


# ==========================================================================
# Pipeline overview
# ==========================================================================
@app.route("/pipeline")
@login_required
def pipeline():
    db = get_db()
    me = current_user()
    where, args = "l.phase <> 'lost'", []
    if me["role"] == "stage1":
        where += " AND l.stage1_owner_id = ?"
        args.append(me["id"])
    who = request.args.get("who", "")
    if who.isdigit() and me["role"] != "stage1":
        where += " AND (l.stage1_owner_id = ? OR l.stage2_owner_id = ?)"
        args += [int(who), int(who)]
    rows = db.execute(LEAD_SELECT + f" WHERE {where} ORDER BY {TEMP_ORDER}, l.updated_at DESC", args).fetchall()
    columns = [("New / trying", "stage1", ["New", "Trying to reach"]),
               ("Follow-up", "stage1", ["Follow-up"]),
               ("Interested", "stage1", ["Interested"]),
               ("Awaiting closer", "transfer", None),
               ("Meetings", "stage2", ["Received", "Meeting scheduled", "Meeting done"]),
               ("Visit / Proposal", "stage2", ["Site visit", "Proposal sent"]),
               ("Negotiation", "stage2", ["Negotiation", "Agreement"]),
               ("Converted", "won", None)]
    board = []
    for title, ph, statuses in columns:
        cards = [r for r in rows if r["phase"] == ph and (statuses is None or r["status"] in statuses)]
        board.append(dict(title=title, phase=ph, cards=cards,
                          value=sum((r["deal_value"] or 0) for r in cards)))
    lost_sql = "SELECT COUNT(*) FROM leads l WHERE l.phase='lost'"
    lost_args = []
    if me["role"] == "stage1":
        lost_sql += " AND l.stage1_owner_id=?"
        lost_args.append(me["id"])
    lost = db.execute(lost_sql, lost_args).fetchone()[0]
    return render_template("pipeline.html", board=board, lost=lost, who=who, all_team=team_members())


# ==========================================================================
# Partners (converted) & payments
# ==========================================================================
@app.route("/partners")
@login_required
def partners():
    db = get_db()
    me = current_user()
    where, args = "l.phase='won'", []
    if me["role"] == "stage1":
        where += " AND l.stage1_owner_id=?"
        args.append(me["id"])
    all_rows = db.execute(LEAD_SELECT + f" WHERE {where} ORDER BY l.converted_at DESC", args).fetchall()
    show = request.args.get("show", "")
    rows = [r for r in all_rows if not show or payment_status(r) == show]
    totals = dict(deal=sum(r["deal_value"] or 0 for r in all_rows), paid=sum(r["paid"] or 0 for r in all_rows),
                  count=len(all_rows))
    totals["pending"] = max(totals["deal"] - totals["paid"], 0)
    by_status = {s: sum(1 for r in all_rows if payment_status(r) == s)
                 for s in ("Fully paid", "Partially paid", "Payment pending")}
    live = sum(1 for r in all_rows if "live" in fromjson(r["checklist"]))
    overdue = [r for r in all_rows if r["payment_due_on"] and r["payment_due_on"] < today_str()
               and payment_status(r) != "Fully paid"]
    return render_template("partners.html", rows=rows, totals=totals, by_status=by_status,
                           live=live, overdue=overdue, show=show, checklist_len=len(SETUP_CHECKLIST))


@app.route("/leads/<int:lead_id>/payments", methods=["POST"])
@login_required
def payment_add(lead_id):
    lead = get_lead_or_404(lead_id)
    if not can_manage_money(lead):
        abort(403)
    amount = to_int(request.form.get("amount"))
    if amount <= 0:
        flash("Enter the amount received.", "error")
        return redirect(url_for("lead_detail", lead_id=lead_id) + "#payments")
    db = get_db()
    mode = request.form.get("mode") if request.form.get("mode") in PAYMENT_MODES else None
    db.execute("""INSERT INTO payments (lead_id, amount, paid_on, mode, reference, note, recorded_by, created_at)
                  VALUES (?,?,?,?,?,?,?,?)""",
               (lead_id, amount, parse_date(request.form.get("paid_on")) or today_str(), mode,
                clean(request.form.get("reference"), 100), clean(request.form.get("note"), 300),
                current_user()["id"], now_str()))
    if request.form.get("next_due"):
        db.execute("UPDATE leads SET payment_due_on=? WHERE id=?", (parse_date(request.form.get("next_due")), lead_id))
    log_activity(lead_id, "payment", f"Payment received: {inr(amount)}" + (f" via {mode}" if mode else ""))
    db.commit()
    flash(f"Payment of {inr(amount)} recorded.", "ok")
    return redirect(url_for("lead_detail", lead_id=lead_id) + "#payments")


@app.route("/payments/<int:pid>/delete", methods=["POST"])
@admin_required
def payment_delete(pid):
    db = get_db()
    row = db.execute("SELECT * FROM payments WHERE id=?", (pid,)).fetchone()
    if row is None:
        abort(404)
    db.execute("DELETE FROM payments WHERE id=?", (pid,))
    log_activity(row["lead_id"], "payment", f"Payment entry of {inr(row['amount'])} removed")
    db.commit()
    audit("payment_deleted", f"{inr(row['amount'])} on lead #{row['lead_id']}")
    flash("Payment entry removed.", "ok")
    return redirect(url_for("lead_detail", lead_id=row["lead_id"]) + "#payments")


@app.route("/leads/<int:lead_id>/deal", methods=["POST"])
@login_required
def deal_update(lead_id):
    lead = get_lead_or_404(lead_id)
    if not can_manage_money(lead):
        abort(403)
    db = get_db()
    model = request.form.get("deal_model") if request.form.get("deal_model") in FRANCHISE_MODELS else lead["deal_model"]
    value = to_int(request.form.get("deal_value")) or lead["deal_value"]
    db.execute("UPDATE leads SET deal_model=?, deal_value=?, payment_due_on=?, updated_at=? WHERE id=?",
               (model, value, parse_date(request.form.get("payment_due_on")), now_str(), lead_id))
    log_activity(lead_id, "deal", f"Deal updated: {model} · {inr(value)}")
    db.commit()
    flash("Deal details saved.", "ok")
    return redirect(url_for("lead_detail", lead_id=lead_id) + "#payments")


@app.route("/leads/<int:lead_id>/checklist", methods=["POST"])
@login_required
def checklist_update(lead_id):
    lead = get_lead_or_404(lead_id)
    if not can_manage_money(lead):
        abort(403)
    keys = {k for k, _ in SETUP_CHECKLIST}
    done = [k for k in request.form.getlist("done") if k in keys]
    before = set(fromjson(lead["checklist"]))
    db = get_db()
    db.execute("UPDATE leads SET checklist=?, updated_at=? WHERE id=?", (json.dumps(done), now_str(), lead_id))
    labels = dict(SETUP_CHECKLIST)
    added = [labels[k] for k in done if k not in before]
    if added:
        log_activity(lead_id, "setup", "Centre setup: " + ", ".join(added))
    db.commit()
    flash("Setup checklist saved.", "ok")
    return redirect(url_for("lead_detail", lead_id=lead_id) + "#setup")


# ==========================================================================
# Reports
# ==========================================================================
@app.route("/reports")
@admin_required
def reports():
    db = get_db()
    start = parse_date(request.args.get("start")) or add_days(-6)
    end = parse_date(request.args.get("end")) or today_str()
    if end < start:
        start, end = end, start
    end_excl = (datetime.strptime(end, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
    rng = dict(s=start, e=end_excl)

    per_member = db.execute(
        """SELECT u.id, u.full_name, u.role,
              COALESCE(SUM(c.result<>'Note'),0) AS calls,
              COALESCE(SUM(c.result IN ('Connected','Call back later')),0) AS reached,
              COALESCE(SUM(c.result IN ('Busy','No answer','Switched off')),0) AS missed,
              COALESCE(SUM(c.result IN ('Not interested','Wrong number')),0) AS dropped,
              COALESCE(SUM(c.duration_sec),0) AS talk,
              COALESCE(SUM(c.recording IS NOT NULL),0) AS recs,
              COUNT(DISTINCT CASE WHEN c.result<>'Note' THEN c.lead_id END) AS people,
              (SELECT COUNT(*) FROM activities a WHERE a.user_id=u.id AND a.kind='transfer' AND a.created_at>=:s AND a.created_at<:e) AS transfers,
              (SELECT COUNT(*) FROM activities a WHERE a.user_id=u.id AND a.kind='won' AND a.created_at>=:s AND a.created_at<:e) AS wins,
              u.active AS is_active, u.removed_at
           FROM users u LEFT JOIN calls c ON c.user_id=u.id AND c.created_at>=:s AND c.created_at<:e
           WHERE u.role IN ('stage1','stage2','stage3') GROUP BY u.id
           HAVING u.active=1 OR calls>0 OR transfers>0 OR wins>0
           ORDER BY calls DESC, u.full_name""", rng).fetchall()

    results = db.execute("""SELECT result, COUNT(*) n FROM calls WHERE result<>'Note' AND created_at>=:s AND created_at<:e
                            GROUP BY result ORDER BY n DESC""", rng).fetchall()
    per_day_rows = {r["day"]: r for r in db.execute(
        """SELECT substr(created_at,1,10) AS day, SUM(result IN ('Connected','Call back later')) AS reached,
                  SUM(result NOT IN ('Connected','Call back later')) AS missed
           FROM calls WHERE result<>'Note' AND created_at>=:s AND created_at<:e GROUP BY day""", rng)}
    per_day = []
    d = datetime.strptime(start, "%Y-%m-%d")
    while d.strftime("%Y-%m-%d") < end_excl and len(per_day) < 92:
        key = d.strftime("%Y-%m-%d")
        r = per_day_rows.get(key)
        per_day.append(dict(label=d.strftime("%d").lstrip("0"), dow=d.strftime("%a")[:2], day=key,
                            reached=r["reached"] if r else 0, missed=r["missed"] if r else 0))
        d += timedelta(days=1)

    def one(sql):
        return db.execute(sql, rng).fetchone()[0]

    k = dict(
        new=one("SELECT COUNT(*) FROM leads WHERE created_at>=:s AND created_at<:e"),
        calls=sum(r["calls"] for r in per_member),
        talk=sum(r["talk"] for r in per_member),
        transfers=one("SELECT COUNT(*) FROM activities WHERE kind='transfer' AND created_at>=:s AND created_at<:e"),
        wins=one("SELECT COUNT(*) FROM activities WHERE kind='won' AND created_at>=:s AND created_at<:e"),
        collected=one("SELECT COALESCE(SUM(amount),0) FROM payments WHERE paid_on>=:s AND paid_on<:e"),
        booked=one("SELECT COALESCE(SUM(deal_value),0) FROM leads WHERE converted_at>=:s AND converted_at<:e"),
    )
    return render_template("reports.html", start=start, end=end, per_member=per_member, results=results,
                           per_day=per_day, k=k)


# ==========================================================================
# Import (Excel / CSV / PDF -> review list -> create leads -> allot)
# ==========================================================================
IMPORT_DIR = os.path.join(DATA_DIR, "imports")
os.makedirs(IMPORT_DIR, exist_ok=True)

IMPORT_FIELDS = {  # field: label shown in the column chooser
    "name": "Name", "phone": "Phone", "alt_phone": "Alternate phone", "email": "Email",
    "city": "City", "state": "State", "source": "Source", "location_type": "Location type",
    "budget": "Budget", "temperature": "Temperature", "owner": "Allot to (team member)", "notes": "Notes",
}
HEADER_ALIASES = {
    "name": ["name", "client", "client name", "customer", "customer name", "full name", "lead", "lead name",
             "party name", "contact name", "person", "investor", "investor name", "franchisee", "applicant"],
    "phone": ["phone", "mobile", "phone number", "mobile number", "contact", "contact number", "number",
              "whatsapp", "mobile no", "phone no", "mob", "mob no", "cell", "contact no", "whatsapp number",
              "mobile no.", "phone no.", "contact no."],
    "alt_phone": ["alt phone", "alternate phone", "phone 2", "other phone", "alternate number", "mobile 2",
                  "alternate mobile", "landline"],
    "email": ["email", "e-mail", "email id", "mail", "email address"],
    "city": ["city", "location", "place", "area", "town", "district"],
    "state": ["state", "region"],
    "source": ["source", "lead source", "how they found us", "campaign"],
    "location_type": ["location type", "site type", "place type", "property type", "place they manage",
                      "type of place", "type of location", "which place do you manage", "what do you manage", "business type", "venue type"],
    "budget": ["budget", "investment", "investment budget"],
    "temperature": ["temperature", "priority", "lead type", "category"],
    "owner": ["owner", "assigned to", "assigned", "team member", "handled by", "executive", "caller", "allot to"],
    "notes": ["notes", "note", "remarks", "comment", "comments", "last conversation", "message", "requirement"],
}
PHONE_IN_TEXT = re.compile(r"(?<![\d])(\+?\d[\d \-().]{8,16}\d)(?![\d])")
EMAIL_IN_TEXT = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def _cell(v):
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return re.sub(r"\s+", " ", str(v)).strip()


def _is_phone(value):
    return len(norm_phone(value)) == 10


def _header_key(h):
    return re.sub(r"\s+", " ", re.sub(r"[_*:#?]", " ", str(h or "")).strip().lower()).rstrip(".")


def _map_headers(headers):
    mapping = {}
    for idx, h in enumerate(headers):
        key = _header_key(h)
        for field, aliases in HEADER_ALIASES.items():
            if (key in aliases or key.rstrip(".") in aliases) and field not in mapping:
                mapping[field] = idx
    return mapping


def _pdf_rows(raw):
    """Tables from a PDF; if there are none, one row per text line that has a phone number."""
    try:
        import pdfplumber
    except ImportError:
        raise ValueError("PDF support needs pdfplumber (pip install pdfplumber).")
    rows, header = [], None
    try:
        pdf = pdfplumber.open(io.BytesIO(raw))
    except Exception:
        raise ValueError("That PDF could not be opened. Is it password-protected or damaged?")
    with pdf:
        pages = pdf.pages[:200]
        for page in pages:
            for table in page.extract_tables() or []:
                for r in table:
                    cells = [_cell(c) for c in r]
                    if not any(cells):
                        continue
                    if header is None and _map_headers(cells) and not any(_is_phone(c) for c in cells):
                        header = cells
                        rows.append(cells)
                    elif header is not None and cells == header:
                        continue          # header repeated on every page
                    else:
                        rows.append(cells)
        if sum(1 for r in rows for c in r if _is_phone(c)) >= 1:
            return rows, f"PDF · {len(rows)} table rows from {len(pages)} page(s)"
        # no usable tables -> read text lines
        rows = [["Name", "Phone", "Alt phone", "Email", "Details"]]
        for page in pages:
            for line in (page.extract_text() or "").splitlines():
                # drop a leading serial number ("3." / "Sr 12)") so it isn't read as part of the phone
                line = re.sub(r"^\s*(?:s\.?\s*no\.?|sr\.?\s*no\.?)?\s*\d{1,4}\s*[.):|\-]\s+", "", line, flags=re.I)
                phones = [m for m in PHONE_IN_TEXT.findall(line) if _is_phone(m)]
                if not phones:
                    continue
                email = (EMAIL_IN_TEXT.search(line) or [None])[0] if EMAIL_IN_TEXT.search(line) else ""
                first = line.find(phones[0])
                before = line[:first]
                after = line[first:]
                for p in phones:
                    after = after.replace(p, " ")
                if email:
                    before, after = before.replace(email, " "), after.replace(email, " ")
                name = re.sub(r"^\s*(s\.?\s*no\.?|sr\.?\s*no\.?)?\s*\d{1,5}\s*[.)\-:|]?\s*", "", before, flags=re.I)
                name = re.sub(r"[|:,;\-–]+\s*$", "", name).strip(" .|,-")
                details = re.sub(r"\s{2,}", " ", after.strip(" |,-:;"))
                if not name and details:
                    name, details = details, ""
                rows.append([name, phones[0], phones[1] if len(phones) > 1 else "", email or "", details])
    if len(rows) == 1:
        raise ValueError("No phone numbers were found in that PDF. If it is a scanned image, save it as Excel first.")
    return rows, f"PDF · {len(rows) - 1} lines with phone numbers (read from the text)"


def _read_table(file):
    """Return (rows as lists of strings, description) for .xlsx / .xls / .csv / .txt / .pdf."""
    filename = (file.filename or "").lower()
    raw = file.read()
    if filename.endswith(".pdf") or raw[:5] == b"%PDF-":
        return _pdf_rows(raw)
    if filename.endswith((".xlsx", ".xlsm")):
        try:
            from openpyxl import load_workbook
        except ImportError:
            raise ValueError("Excel support needs openpyxl (pip install openpyxl). Or save the sheet as CSV.")
        try:
            wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        except Exception:
            raise ValueError("That Excel file could not be opened.")
        best, best_name = [], ""
        for ws in wb.worksheets:      # use the sheet with the most phone numbers
            rows = [[_cell(c) for c in r] for r in ws.iter_rows(values_only=True)]
            score = sum(1 for r in rows for c in r if _is_phone(c))
            if score > sum(1 for r in best for c in r if _is_phone(c)) or not best:
                best, best_name = rows, ws.title
        return best, f"Excel · sheet “{best_name}”"
    if filename.endswith(".xls"):
        try:
            import xlrd
        except ImportError:
            raise ValueError("Old .xls files need xlrd (pip install xlrd). Or save the sheet as .xlsx / CSV.")
        try:
            book = xlrd.open_workbook(file_contents=raw)
        except Exception:
            raise ValueError("That .xls file could not be opened.")
        sheet = max(book.sheets(), key=lambda s: s.nrows)
        rows = []
        for i in range(sheet.nrows):
            out = []
            for c in sheet.row(i):
                if c.ctype == xlrd.XL_CELL_DATE:
                    out.append(datetime(*xlrd.xldate_as_tuple(c.value, book.datemode)).strftime("%Y-%m-%d"))
                else:
                    out.append(_cell(c.value))
            rows.append(out)
        return rows, f"Excel (.xls) · sheet “{sheet.name}”"
    if filename.endswith((".csv", ".txt", ".tsv")) or not filename:
        text = ""
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        try:
            dialect = csv.Sniffer().sniff(text[:5000], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        return [[_cell(c) for c in r] for r in csv.reader(io.StringIO(text), dialect)], "CSV"
    raise ValueError("Upload an Excel (.xlsx / .xls), CSV or PDF file.")


def _infer_mapping(rows, mapping):
    """Fill in name / phone / email columns by looking at the values (for files without titles)."""
    ncols = max((len(r) for r in rows), default=0)
    sample = rows[:400]
    used = set(mapping.values())

    def share(col, test):
        vals = [r[col] for r in sample if col < len(r) and r[col]]
        return (sum(1 for v in vals if test(v)) / len(vals)) if vals else 0

    free = [c for c in range(ncols) if c not in used]
    if "phone" not in mapping:
        cands = sorted(((share(c, _is_phone), -c) for c in free), reverse=True)
        if cands and cands[0][0] >= 0.5:
            mapping["phone"] = -cands[0][1]
            if "alt_phone" not in mapping and len(cands) > 1 and cands[1][0] >= 0.3:
                mapping["alt_phone"] = -cands[1][1]
    used = set(mapping.values())
    free = [c for c in range(ncols) if c not in used]
    if "email" not in mapping:
        cands = sorted(((share(c, lambda v: bool(EMAIL_IN_TEXT.fullmatch(v))), -c) for c in free), reverse=True)
        if cands and cands[0][0] >= 0.5:
            mapping["email"] = -cands[0][1]
    used = set(mapping.values())
    free = [c for c in range(ncols) if c not in used]
    if "name" not in mapping:
        # a person's name: letters (dots, spaces) only, no "_" or "/" (form answers such as temple_/_trust),
        # and almost every value different (a column of places or categories repeats itself)
        namey = re.compile(r"[^\W\d_][^\d@_/|\\]{1,60}", re.U)

        def distinct(col):
            vals = [r[col].strip().lower() for r in sample if col < len(r) and r[col].strip()]
            return len(set(vals)) / len(vals) if vals else 0
        cands = sorted(((round(share(c, lambda v: bool(namey.fullmatch(v.strip()))), 1), round(distinct(c), 1), -c)
                        for c in free), reverse=True)
        cands = [x for x in cands if x[0] >= 0.5]
        if cands:
            mapping["name"] = -cands[0][2]
    return mapping


def _import_path(token):
    if not re.fullmatch(r"[a-f0-9]{16}", token or ""):
        abort(404)
    return os.path.join(IMPORT_DIR, token + ".json")


def _load_import(token):
    path = _import_path(token)
    if not os.path.exists(path):
        flash("That upload has expired. Please upload the file again.", "error")
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _save_import(token, data):
    with open(_import_path(token), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def _import_records(data):
    """Turn the uploaded rows into lead records, each with a status."""
    rows = data["rows"][1:] if data["has_header"] else data["rows"]
    m = {k: int(v) for k, v in data["mapping"].items()}
    db = get_db()
    existing = {}
    for r in db.execute("SELECT id, name, phone, alt_phone FROM leads"):
        for p in (r["phone"], r["alt_phone"]):
            if p:
                existing[p] = r["name"]
    seen, out = {}, []
    for i, row in enumerate(rows):
        def get(field):
            idx = m.get(field)
            return row[idx] if idx is not None and idx < len(row) else ""
        raw_phone = get("phone")
        phone = norm_phone(raw_phone)
        rec = dict(i=i, name=clean(get("name"), 200), phone=phone, raw_phone=raw_phone,
                   alt_phone=norm_phone(get("alt_phone")), email=clean(get("email"), 200),
                   city=clean(get("city"), 100), state=clean(get("state"), 100), source=clean(get("source"), 100),
                   location_type=_match_option(get("location_type"), LOCATION_TYPES, loose=True),
                   budget=_match_option(get("budget"), BUDGETS),
                   temperature=_match_option(get("temperature"), TEMPERATURES),
                   owner=clean(get("owner"), 100), notes=clean(get("notes"), 5000))
        if not phone:
            rec.update(status="skip", reason="No phone number")
        elif phone in existing:
            rec.update(status="skip", reason=f"Already in CRM as {existing[phone]}")
        elif phone in seen:
            rec.update(status="skip", reason=f"Repeated in this file (row {seen[phone] + 1})")
        elif len(phone) < 8 or len(phone) > 13:
            rec.update(status="skip", reason="Not a valid phone number")
        elif len(phone) != 10:
            rec.update(status="warn", reason="Unusual number length — check it")
        elif not rec["name"]:
            rec.update(status="warn", reason=f"No name — will be saved as ‘Lead {phone}’")
        else:
            rec.update(status="ok", reason="")
        if phone and phone not in seen:
            seen[phone] = i
        if not any((rec["name"], phone, rec["email"])):
            continue      # blank / decoration row
        out.append(rec)
    return out


def _match_option(value, options, loose=False):
    v = re.sub(r"[^a-z0-9]", "", str(value or "").lower())
    if not v:
        return None
    for o in options:
        if re.sub(r"[^a-z0-9]", "", o.lower()) == v:
            return o
    if loose:   # form answers such as "temple_/_trust" or "hotel_/_resort": match on a shared word
        words = {w for w in re.split(r"[^a-z]+", str(value).lower()) if len(w) >= 4}
        for o in options:
            if words & {w for w in re.split(r"[^a-z]+", o.lower()) if len(w) >= 4}:
                return o
    return None


@app.route("/import", methods=["GET", "POST"])
@admin_required
def import_leads():
    db = get_db()
    if request.method == "POST":
        file = request.files.get("file")
        if not file or not file.filename:
            flash("Choose an Excel, CSV or PDF file first.", "error")
            return redirect(url_for("import_leads"))
        try:
            rows, described = _read_table(file)
        except ValueError as e:
            flash(str(e), "error")
            return redirect(url_for("import_leads"))
        rows = [r for r in rows if any(c for c in r)]
        if not rows:
            flash("The file looks empty.", "error")
            return redirect(url_for("import_leads"))
        width = max(len(r) for r in rows)
        rows = [r + [""] * (width - len(r)) for r in rows][:20000]
        has_header = bool(_map_headers(rows[0])) and not any(_is_phone(c) for c in rows[0])
        mapping = _map_headers(rows[0]) if has_header else {}
        mapping = _infer_mapping(rows[1:] if has_header else rows, mapping)
        # tidy up old uploads (older than a day)
        for name in os.listdir(IMPORT_DIR):
            p = os.path.join(IMPORT_DIR, name)
            if time.time() - os.path.getmtime(p) > 86400:
                try:
                    os.remove(p)
                except OSError:
                    pass
        token = secrets.token_hex(8)
        stem = re.sub(r"\.[^.]+$", "", file.filename)[:60]
        _save_import(token, dict(filename=file.filename, described=described, rows=rows, has_header=has_header,
                                 mapping=mapping, batch=f"{stem} · {now().strftime('%d %b')}",
                                 by=current_user()["id"], at=now_str()))
        return redirect(url_for("import_review", token=token))
    batches = db.execute(
        """SELECT batch, COUNT(*) AS n, MIN(created_at) AS at,
                  SUM(stage1_owner_id IS NULL AND phase='stage1') AS waiting,
                  SUM(call_count > 0) AS called
           FROM leads WHERE batch IS NOT NULL GROUP BY batch ORDER BY at DESC LIMIT 30""").fetchall()
    return render_template("import.html", batches=batches)


@app.route("/import/<token>", methods=["GET", "POST"])
@admin_required
def import_review(token):
    data = _load_import(token)
    if data is None:
        return redirect(url_for("import_leads"))
    stage1_team = team_members("stage1")
    if request.method == "POST" and request.form.get("action") == "remap":
        width = len(data["rows"][0])
        mapping = {}
        for c in range(width):
            f = request.form.get(f"col{c}", "")
            if f in IMPORT_FIELDS and f not in mapping:
                mapping[f] = c
        data["mapping"] = mapping
        data["has_header"] = bool(request.form.get("has_header"))
        _save_import(token, data)
        return redirect(url_for("import_review", token=token))

    if request.method == "POST" and request.form.get("action") == "import":
        if "phone" not in data["mapping"]:
            flash("Choose which column has the phone numbers.", "error")
            return redirect(url_for("import_review", token=token))
        records = {r["i"]: r for r in _import_records(data)}
        picked = [records[int(i)] for i in request.form.getlist("pick")
                  if i.isdigit() and int(i) in records and records[int(i)]["status"] != "skip"]
        if not picked:
            flash("Tick at least one row to import.", "error")
            return redirect(url_for("import_review", token=token))
        db = get_db()
        batch = clean(request.form.get("batch"), 80) or data["batch"]
        default_source = request.form.get("source") if request.form.get("source") in SOURCES else None
        allot = request.form.get("allot", "none")
        names = {m["id"]: m["full_name"] for m in stage1_team}
        by_name = {}
        for m in stage1_team:
            by_name[m["full_name"].lower()] = m["id"]
            by_name[m["username"].lower()] = m["id"]
        load = {m["id"]: db.execute("SELECT COUNT(*) FROM leads WHERE stage1_owner_id=? AND phase='stage1'",
                                    (m["id"],)).fetchone()[0] for m in stage1_team}
        ts = now_str()
        added, per_owner = 0, {}
        for r in picked:
            if find_duplicate(r["phone"]):
                continue
            owner = None
            if allot == "even" and load:
                owner = min(load, key=lambda k: (load[k], names[k]))
            elif allot.isdigit() and int(allot) in names:
                owner = int(allot)
            elif allot == "file":
                owner = by_name.get(r["owner"].lower())
            if owner:
                load[owner] = load.get(owner, 0) + 1
                per_owner[names[owner]] = per_owner.get(names[owner], 0) + 1
            tidy = sheets.tidy
            cur = db.execute(
                """INSERT INTO leads (name, phone, alt_phone, email, city, state, source, location_type, budget,
                       temperature, notes, batch, origin, stage1_owner_id, allotted_at, created_by, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (tidy(r["name"]) or f"Lead {r['phone']}", r["phone"], r["alt_phone"], r["email"], tidy(r["city"]),
                 tidy(r["state"]), r["source"] or default_source, r["location_type"], r["budget"], r["temperature"],
                 r["notes"], batch, f"File “{data.get('filename') or 'upload'}”"[:300],
                 owner, ts if owner else None, current_user()["id"], ts, ts))
            log_activity(cur.lastrowid, "created",
                         f"Imported from {data['filename']} (list “{batch}”)" + (f" and allotted to {names[owner]}" if owner else ""))
            added += 1
        db.commit()
        try:
            os.remove(_import_path(token))
        except OSError:
            pass
        waiting = added - sum(per_owner.values())
        msg = f"Created list “{batch}” with {added} leads."
        audit("import", f"{data.get('filename')} → list “{batch}”, {added} leads")
        if per_owner:
            msg += " Allotted: " + ", ".join(f"{n} {c}" for n, c in per_owner.items()) + "."
        if waiting:
            msg += f" {waiting} are waiting to be allotted — tick them below and choose a team member."
        flash(msg, "ok")
        return redirect(url_for("leads", batch=batch, view="unassigned" if waiting else "all"))

    records = _import_records(data)
    counts = dict(total=len(records), ok=sum(r["status"] == "ok" for r in records),
                  warn=sum(r["status"] == "warn" for r in records),
                  dup=sum(r["status"] == "skip" and r["reason"].startswith(("Already", "Repeated")) for r in records),
                  nophone=sum(r["status"] == "skip" and not r["reason"].startswith(("Already", "Repeated"))
                              for r in records))
    col_for = {v: k for k, v in data["mapping"].items()}
    width = len(data["rows"][0])
    headers = data["rows"][0] if data["has_header"] else [f"Column {i + 1}" for i in range(width)]
    examples = [[r[c] for r in (data["rows"][1:] if data["has_header"] else data["rows"])[:3]] for c in range(width)]
    return render_template("import_review.html", data=data, token=token, records=records[:3000],
                           more=max(len(records) - 3000, 0), counts=counts, col_for=col_for, headers=headers,
                           examples=examples, width=width, fields=IMPORT_FIELDS, stage1_team=stage1_team)


# ==========================================================================
# Export
# ==========================================================================
def _csv_response(filename, header, rows):
    buf = io.StringIO()
    buf.write("﻿")  # lets Excel open Hindi/special characters correctly
    w = csv.writer(buf)
    w.writerow(header)
    for r in rows:
        # stop spreadsheet apps from running cell text as a formula
        w.writerow(["'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") else v for v in r])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={filename}"})


@app.route("/export/leads")
@admin_required
def export_leads():
    audit("export", "leads")
    rows = get_db().execute(LEAD_SELECT + " ORDER BY l.id").fetchall()
    return _csv_response(
        f"leads-{today_str()}.csv",
        ["ID", "Name", "Phone", "Alt Phone", "Email", "City", "State", "Source", "Location type",
         "List", "Phase", "Status", "Temperature", "Budget", "Has location", "Funds ready", "Has VR", "Has station",
         "First Impression", "Closer", "Times called", "Last call", "Last result", "Next action", "Next action at",
         "Deal model", "Deal value", "Paid", "Payment status", "Created"],
        [[r["id"], r["name"], r["phone"], r["alt_phone"], r["email"], r["city"], r["state"], r["source"],
          r["location_type"], r["batch"], PHASES.get(r["phase"]), r["status"], r["temperature"], r["budget"],
          *[{1: "Yes", 0: "No"}.get(r[f], "") for f in FLAGS],
          r["s1_name"], r["s2_name"], r["call_count"], r["last_call_at"], r["last_result"],
          r["next_action_type"], r["next_action_at"], r["deal_model"], r["deal_value"], r["paid"],
          payment_status(r) if r["phase"] == "won" else "", r["created_at"]] for r in rows])


@app.route("/export/calls")
@admin_required
def export_calls():
    audit("export", "calls")
    start = parse_date(request.args.get("start")) or "0000-01-01"
    end = parse_date(request.args.get("end")) or "9999-12-31"
    end_excl = end if end.startswith("9999") else (
        datetime.strptime(end, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
    rows = get_db().execute(
        """SELECT c.*, l.name AS lead_name, l.phone, u.full_name AS user_name FROM calls c
           JOIN leads l ON l.id=c.lead_id LEFT JOIN users u ON u.id=c.user_id
           WHERE c.created_at >= ? AND c.created_at < ? ORDER BY c.id""", (start, end_excl)).fetchall()
    return _csv_response(
        f"calls-{today_str()}.csv",
        ["Date & Time", "Team member", "Lead", "Phone", "Call #", "Result", "Duration (sec)", "Temperature",
         "Budget", "Summary", "Status before", "Status after", "Next action", "Next action at", "Recording",
         "Transcript"],
        [[r["created_at"], r["user_name"], r["lead_name"], r["phone"], r["attempt_no"], r["result"],
          r["duration_sec"], r["temperature"], r["budget"], r["summary"], r["status_before"], r["status_after"],
          r["next_action_type"], r["next_action_at"], "Yes" if r["recording"] else "",
          " ".join(s["text"] for s in fromjson(r["transcript"]))] for r in rows])


@app.route("/export/payments")
@admin_required
def export_payments():
    audit("export", "payments")
    rows = get_db().execute(
        """SELECT p.*, l.name AS lead_name, l.phone, l.deal_value, u.full_name AS user_name FROM payments p
           JOIN leads l ON l.id=p.lead_id LEFT JOIN users u ON u.id=p.recorded_by ORDER BY p.paid_on, p.id""").fetchall()
    return _csv_response(
        f"payments-{today_str()}.csv",
        ["Paid on", "Partner", "Phone", "Amount", "Mode", "Reference", "Note", "Deal value", "Recorded by"],
        [[r["paid_on"], r["lead_name"], r["phone"], r["amount"], r["mode"], r["reference"], r["note"],
          r["deal_value"], r["user_name"]] for r in rows])


# ==========================================================================
# Team (admin only)
# ==========================================================================
USERNAME_RE = re.compile(r"^(?=.{3,40}$)[A-Za-z0-9._-]+(?: [A-Za-z0-9._-]+)*$")   # single spaces allowed, e.g. "Mahesh Sharma"


@app.route("/admin")
@super_admin_required
def admin_hub():
    """Admin's own home: the three separate workspaces side by side, with their key numbers."""
    db = get_db()
    today = today_str()

    def one(sql, args=()):
        return db.execute(sql, args).fetchone()[0] or 0
    bd = dict(leads=one("SELECT COUNT(*) FROM leads"),
              calls=one("SELECT COUNT(*) FROM calls WHERE result<>'Note' AND created_at >= ?", (today,)),
              transfer=one("SELECT COUNT(*) FROM leads WHERE phase='transfer'"),
              unassigned=one("SELECT COUNT(*) FROM leads WHERE phase='stage1' AND stage1_owner_id IS NULL"),
              opps=one("SELECT COUNT(*) FROM opp_items WHERE stage NOT IN ('won','lost')"))
    st = operations.stations()
    live = [operations.station_status(s) for s in st]
    ops_n = dict(stations=len(st), open=sum(1 for code, _l in live if code == "open"),
                 approvals=one("SELECT COUNT(*) FROM ops_payments WHERE status='pending'"),
                 tickets=one("SELECT COUNT(*) FROM ops_tickets WHERE status IN ('open','in_progress')"),
                 docs=one("SELECT COUNT(*) FROM ops_documents WHERE status='uploaded'"))
    people = {k: one(f"SELECT COUNT(*) FROM users WHERE active=1 AND role IN ({','.join('?' * len(t['roles']))})", t["roles"])
              for k, t in TEAMS.items()}
    import ops as ops_helpers
    backups_list = ops_helpers.list_backups(BACKUP_DIR)
    last = (datetime.fromtimestamp(backups_list[0]["mtime"]).strftime("%d %b, %H:%M") if backups_list else None)
    adm = dict(people=people, backup=last,
               failed=one("SELECT COUNT(*) FROM audit_log WHERE action IN ('login_failed','login_locked','login_wrong_team') AND at >= ?",
                          (add_days(-6),)))
    d = storage.disk_info()
    adm["disk"] = dict(free=storage.human(d["free"]), pct=round(100 * d["used"] / d["total"]) if d["total"] else 0)
    return render_template("admin_hub.html", bd=bd, ops_n=ops_n, adm=adm)


def role_choices():
    """Business development logins this person may create: the Super Admin any, the Business Dev. Admin only callers."""
    return dict(ROLES) if current_user()["role"] == "admin" else {r: ROLES[r] for r in SALES_ROLES}


@app.route("/team", methods=["GET", "POST"])
@admin_required
def team():
    db = get_db()
    if request.method == "POST":
        full_name = clean(request.form.get("full_name"), 100)
        username = clean(request.form.get("username"), 40)
        password = request.form.get("password") or ""
        role = request.form.get("role")
        if role not in role_choices():
            abort(403)
        if not full_name or not USERNAME_RE.match(username) or role not in ROLES:
            flash("Enter a name, a login ID (3+ letters or numbers) and a category.", "error")
        elif password_problem(password, username):
            flash(password_problem(password, username), "error")
        elif db.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
            flash(f"The login ID '{username}' is already taken.", "error")
        else:
            db.execute("""INSERT INTO users (username, full_name, password_hash, role, phone, default_password, created_at)
                          VALUES (?,?,?,?,?,?,?)""",
                       (username, full_name, generate_password_hash(password), role,
                        norm_phone(request.form.get("phone")), 1 if request.form.get("must_change") else 0, now_str()))
            db.commit()
            audit("user_created", f"{username} ({ROLES[role]})")
            extra = " They must finish the training before their leads unlock." if role == "stage1" else ""
            flash(f"Added {full_name} ({ROLES[role]}). Login ID: {username} — share the password privately.{extra}", "ok")
        return redirect(url_for("team"))

    shown = list(ROLES) if current_user()["role"] == "admin" else ["bd_admin", *SALES_ROLES]
    users = db.execute(
        f"""SELECT u.*,
              (SELECT COUNT(*) FROM leads l WHERE l.stage1_owner_id=u.id OR l.stage2_owner_id=u.id) AS allotted,
              (SELECT COUNT(*) FROM leads l WHERE (u.role='stage1' AND l.stage1_owner_id=u.id AND l.phase='stage1')
                                              OR (u.role='stage2' AND l.stage2_owner_id=u.id AND l.phase='stage2')) AS active,
              (SELECT COUNT(*) FROM calls c WHERE c.user_id=u.id AND c.result<>'Note' AND c.created_at >= ?) AS calls_today,
              (SELECT COUNT(*) FROM calls c WHERE c.user_id=u.id AND c.result<>'Note') AS calls_total,
              (SELECT COUNT(*) FROM training_progress t WHERE t.user_id=u.id) AS modules_done
           FROM users u WHERE u.role IN ({','.join('?' * len(shown))}) ORDER BY u.active DESC,
              CASE u.role WHEN 'admin' THEN 0 WHEN 'bd_admin' THEN 1 WHEN 'stage1' THEN 2 ELSE 3 END, u.full_name""",
        (today_str(), *shown)).fetchall()
    show_removed = request.args.get("removed") == "1"
    n_removed = sum(1 for u_ in users if u_["removed_at"])
    users = [u_ for u_ in users if bool(u_["removed_at"]) == show_removed]
    return render_template("team.html", users=users, module_total=len(training_modules()), choices=role_choices(),
                           show_removed=show_removed, n_removed=n_removed)


def _table_exists(name):
    return get_db().execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _sheet_allots(uid):
    """Connected sheets (or single tabs) that send new leads to this person: [(sheet id, tabs json or None)]."""
    if not _table_exists("sheet_sources"):
        return []
    out = []
    for s_ in get_db().execute("SELECT id, allot, tabs FROM sheet_sources"):
        try:
            tabs = json.loads(s_["tabs"] or "[]")
        except ValueError:
            tabs = []
        if s_["allot"] == str(uid) or any(t.get("allot") == str(uid) for t in tabs):
            out.append(s_["id"])
    return out


def work_of(user):
    """Everything a person still has to do (moved by “hand over”), and what stays credited to them."""
    db = get_db()
    uid = user["id"]
    one = lambda sql, *a: db.execute(sql, a).fetchone()[0]
    w = dict(leads=0, followups=0, overdue=0, meetings=0, opps=0, tasks=0, sheets=0, calls=0, won=0)
    ns = now_str()
    if user["role"] == "stage1":
        open_sql = "stage1_owner_id=? AND (phase='stage1' OR (phase='lost' AND stage2_owner_id IS NULL))"
        w["leads"] = one(f"SELECT COUNT(*) FROM leads WHERE {open_sql}", uid)
        w["followups"] = one("SELECT COUNT(*) FROM leads WHERE stage1_owner_id=? AND phase='stage1' AND next_action_at IS NOT NULL", uid)
        w["overdue"] = one("SELECT COUNT(*) FROM leads WHERE stage1_owner_id=? AND phase='stage1' AND next_action_at<=?", uid, ns)
        w["won"] = one("SELECT COUNT(*) FROM leads WHERE stage1_owner_id=? AND phase IN ('transfer','stage2','won')", uid)
    elif user["role"] == "stage2":
        w["leads"] = one("SELECT COUNT(*) FROM leads WHERE stage2_owner_id=? AND phase IN ('transfer','stage2','lost')", uid)
        w["followups"] = one("SELECT COUNT(*) FROM leads WHERE stage2_owner_id=? AND phase='stage2' AND next_action_at IS NOT NULL", uid)
        w["overdue"] = one("SELECT COUNT(*) FROM leads WHERE stage2_owner_id=? AND phase='stage2' AND next_action_at<=?", uid, ns)
        w["won"] = one("SELECT COUNT(*) FROM leads WHERE stage2_owner_id=? AND phase='won'", uid)
    w["meetings"] = one("SELECT COUNT(*) FROM field_meetings WHERE field_user_id=? AND status='scheduled'", uid)
    if _table_exists("opp_items"):
        w["opps"] = one("""SELECT COUNT(*) FROM opp_items WHERE owner_id=? AND stage IN
                           ('new','contacted','meeting','proposal','negotiation','hold')""", uid)
    if _table_exists("admin_tasks"):
        w["tasks"] = one("SELECT COUNT(*) FROM admin_tasks WHERE owner_id=? AND status<>'done'", uid)
    w["sheets"] = len(_sheet_allots(uid))
    w["calls"] = one("SELECT COUNT(*) FROM calls WHERE user_id=? AND result<>'Note'", uid)
    w["moves"] = w["leads"] + w["meetings"] + w["opps"] + w["tasks"] + w["sheets"]
    return w


def hand_over(user, target):
    """Move all open work from user to target. Calls, notes, recordings and converted leads stay credited
    to the person who did them; every moved lead's history says it was handed over. Returns a summary dict."""
    db = get_db()
    uid, to, ts = user["id"], target["id"], now_str()
    note = f"Handed over from {user['full_name']} to {target['full_name']}"
    done = dict(leads=0, meetings=0, opps=0, tasks=0, sheets=0)
    if user["role"] in ("stage1", "stage2"):
        if user["role"] == "stage1":
            col, where = "stage1_owner_id", "stage1_owner_id=? AND (phase='stage1' OR (phase='lost' AND stage2_owner_id IS NULL))"
        else:
            col, where = "stage2_owner_id", "stage2_owner_id=? AND phase IN ('transfer','stage2','lost')"
        ids = [r[0] for r in db.execute(f"SELECT id FROM leads WHERE {where}", (uid,))]
        for lead_id in ids:
            db.execute(f"UPDATE leads SET {col}=?, updated_at=? WHERE id=?", (to, ts, lead_id))
            log_activity(lead_id, "allot", note)
        done["leads"] = len(ids)
    for m in db.execute("SELECT id, lead_id FROM field_meetings WHERE field_user_id=? AND status='scheduled'", (uid,)).fetchall():
        db.execute("UPDATE field_meetings SET field_user_id=? WHERE id=?", (to, m["id"]))
        log_activity(m["lead_id"], "allot", note + " (field meeting)")
        done["meetings"] += 1
    if _table_exists("opp_items"):
        done["opps"] = db.execute("""UPDATE opp_items SET owner_id=?, updated_at=? WHERE owner_id=? AND stage IN
                                     ('new','contacted','meeting','proposal','negotiation','hold')""", (to, ts, uid)).rowcount
    if _table_exists("admin_tasks"):
        done["tasks"] = db.execute("UPDATE admin_tasks SET owner_id=?, updated_at=? WHERE owner_id=? AND status<>'done'",
                                   (to, ts, uid)).rowcount
    for sid in _sheet_allots(uid):
        s_ = db.execute("SELECT allot, tabs FROM sheet_sources WHERE id=?", (sid,)).fetchone()
        try:
            tabs = json.loads(s_["tabs"] or "[]")
        except ValueError:
            tabs = []
        for t in tabs:
            if t.get("allot") == str(uid):
                t["allot"] = str(to)
        db.execute("UPDATE sheet_sources SET allot=?, tabs=? WHERE id=?",
                   (str(to) if s_["allot"] == str(uid) else s_["allot"], json.dumps(tabs, ensure_ascii=False) if tabs else s_["tabs"], sid))
        done["sheets"] += 1
    return done


def handover_text(d):
    parts = [(d["leads"], "lead"), (d["meetings"], "field meeting"), (d["opps"], "opportunit"),
             (d["tasks"], "task"), (d["sheets"], "Google Sheet allotment")]
    out = []
    for n, word in parts:
        if n:
            out.append(f"{n} {word}" + (("ies" if n != 1 else "y") if word.endswith("opportunit") else ("" if n == 1 else "s")))
    return ", ".join(out) or "nothing open"


@app.route("/team/<int:uid>", methods=["GET", "POST"])
@admin_required
def team_edit(uid):
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if user is None:
        abort(404)
    if user["role"] in operations.OPS_ROLES:
        return redirect(url_for("ops.person", uid=uid))
    me = current_user()
    if me["role"] != "admin" and user["role"] not in SALES_ROLES and uid != me["id"]:
        abort(403)      # only the Super Admin manages admin logins
    if request.method == "POST":
        action = request.form.get("action", "save")
        if action == "save":
            full_name = clean(request.form.get("full_name"), 100)
            username = clean(request.form.get("username"), 40)
            role = request.form.get("role") if request.form.get("role") in role_choices() else user["role"]
            active = 1 if request.form.get("active") else 0
            password = request.form.get("password") or ""
            if uid == me["id"]:
                role, active = me["role"], 1     # don't lock yourself out
            if user["removed_at"]:
                active = 0                         # use “Bring back” to undo a removal
            if not full_name or not USERNAME_RE.match(username):
                flash("Enter a name and a login ID (3+ letters or numbers).", "error")
            elif db.execute("SELECT 1 FROM users WHERE username=? AND id<>?", (username, uid)).fetchone():
                flash(f"The login ID '{username}' is already taken.", "error")
            elif password and password_problem(password, username):
                flash(password_problem(password, username), "error")
            elif role == "admin" and user["role"] != "admin" and not request.form.get("confirm_admin"):
                flash("Tick “Yes, give full Super Admin access” to make this person a Super Admin.", "error")
            else:
                db.execute("UPDATE users SET full_name=?, username=?, role=?, active=?, phone=? WHERE id=?",
                           (full_name, username, role, active, norm_phone(request.form.get("phone")), uid))
                changes = [c for c, on in (("password", bool(password)), ("role→" + role, role != user["role"]),
                                           ("switched off" if not active else "switched on", active != user["active"]),
                                           ("login ID", username != user["username"])) if on]
                if password:
                    db.execute("UPDATE users SET password_hash=?, default_password=? WHERE id=?",
                               (generate_password_hash(password), 1 if request.form.get("must_change") and uid != me["id"] else 0, uid))
                if password or role != user["role"] or not active:
                    end_sessions(uid)        # old sessions stop working straight away
                    if uid == me["id"]:
                        session["sv"] = me["session_version"] + 1
                db.commit()
                audit("user_updated", f"{username}: " + (", ".join(changes) or "details"))
                flash("Saved." + (" The new password works from now on." if password else ""), "ok")
                return redirect(url_for("team"))
        elif action in ("move", "remove"):
            remove = action == "remove"
            to = to_int(request.form.get("to_user"))
            target = db.execute("SELECT * FROM users WHERE id=? AND active=1 AND removed_at IS NULL", (to,)).fetchone() if to else None
            w = work_of(user)
            if uid == me["id"]:
                flash("You can't remove your own login.", "error")
            elif remove and user["removed_at"]:
                flash(f"{user['full_name']} has already been removed.", "error")
            elif target and (target["id"] == uid or target["role"] != user["role"]):
                flash("Choose someone from the same category to take over.", "error")
            elif w["moves"] and not target:
                flash(f"{user['full_name']} still has {handover_text(dict(leads=w['leads'], meetings=w['meetings'], opps=w['opps'], tasks=w['tasks'], sheets=w['sheets']))}. "
                      "Choose who takes over their work.", "error")
            elif remove and user["role"] == "admin" and not db.execute(
                    "SELECT 1 FROM users WHERE role='admin' AND active=1 AND id<>?", (uid,)).fetchone():
                flash("This is the only Super Admin, so it can't be removed.", "error")
            else:
                done = hand_over(user, target) if target else dict(leads=0, meetings=0, opps=0, tasks=0, sheets=0)
                moved = handover_text(done)
                if remove:
                    reason = clean(request.form.get("reason"), 200)
                    db.execute("UPDATE users SET active=0, removed_at=?, removed_by=?, removed_reason=? WHERE id=?",
                               (now_str(), me["id"], reason or None, uid))
                    end_sessions(uid)
                db.commit()
                if target:
                    audit("work_handed_over", f"{user['username']} → {target['username']}: {moved}")
                if remove:
                    audit("user_removed", f"{user['username']}" + (f" ({reason})" if reason else ""))
                    flash(f"{user['full_name']} has been removed from the team and can no longer sign in."
                          + (f" {moved[0].upper() + moved[1:]} moved to {target['full_name']}." if target and moved != "nothing open" else "")
                          + " Their calls and history stay in the reports under their name.", "ok")
                    return redirect(url_for("team"))
                flash(f"Handed over to {target['full_name']}: {moved}.", "ok")
        elif action == "restore" and user["removed_at"]:
            db.execute("UPDATE users SET active=1, removed_at=NULL, removed_by=NULL, removed_reason=NULL WHERE id=?", (uid,))
            db.commit()
            audit("user_restored", user["username"])
            flash(f"{user['full_name']} is back on the team and can sign in again. Work that was handed over stays with the new person "
                  "(move leads back from the Leads page if needed).", "ok")
        elif action == "temp_password" and uid != me["id"]:
            tmp = temp_password()
            set_password(uid, tmp, True)
            db.commit()
            audit("password_reset", f"{user['username']}: temporary password")
            flash(f"Temporary password for {user['full_name']}: {tmp} — share it privately. They choose their own when they sign in.", "ok")
            return redirect(url_for("team_edit", uid=uid))
        elif action == "signout":
            end_sessions(uid)
            db.commit()
            audit("user_signed_out_everywhere", user["username"])
            if uid == me["id"]:
                session.clear()
                return redirect(url_for("login"))
            flash(f"{user['full_name']} has been logged out on every device.", "ok")
        elif action == "training_done":
            db.execute("UPDATE users SET training_done_at=?, training_score=NULL WHERE id=?", (now_str(), uid))
            db.commit()
            audit("training_marked_done", user["username"])
            flash("Training marked complete — their leads are unlocked.", "ok")
        elif action == "training_reset":
            db.execute("UPDATE users SET training_done_at=NULL, training_score=NULL WHERE id=?", (uid,))
            db.execute("DELETE FROM training_progress WHERE user_id=?", (uid,))
            db.commit()
            audit("training_reset", user["username"])
            flash("Training reset. They must complete it again before calling.", "ok")
        elif action == "delete":
            used = db.execute("""SELECT (SELECT COUNT(*) FROM calls WHERE user_id=:u) +
                                        (SELECT COUNT(*) FROM field_meetings WHERE field_user_id=:u) +
                                        (SELECT COUNT(*) FROM leads WHERE stage1_owner_id=:u OR stage2_owner_id=:u)""",
                              dict(u=uid)).fetchone()[0]
            if uid == me["id"]:
                flash("You can't delete your own login.", "error")
            elif used:
                flash("This person has leads or call history. Switch them off instead so their history stays.", "error")
            else:
                db.execute("UPDATE activities SET user_id=NULL WHERE user_id=?", (uid,))
                db.execute("UPDATE payments SET recorded_by=NULL WHERE recorded_by=?", (uid,))
                db.execute("UPDATE leads SET created_by=NULL WHERE created_by=?", (uid,))
                db.execute("UPDATE leads SET transferred_by=NULL WHERE transferred_by=?", (uid,))
                db.execute("DELETE FROM users WHERE id=?", (uid,))
                db.commit()
                audit("user_deleted", user["username"])
                flash(f"Deleted {user['full_name']}.", "ok")
                return redirect(url_for("team"))
        return redirect(url_for("team_edit", uid=uid))

    if user["role"] in SALES_ROLES:
        same_role = [m for m in team_members(user["role"]) if m["id"] != uid and not m["removed_at"]]
    else:
        same_role = db.execute("SELECT * FROM users WHERE role=? AND active=1 AND removed_at IS NULL AND id<>? ORDER BY full_name",
                               (user["role"], uid)).fetchall()
    removed_by = db.execute("SELECT full_name FROM users WHERE id=?", (user["removed_by"],)).fetchone() if user["removed_by"] else None
    active_count = 0
    if user["role"] == "stage3":
        active_count = db.execute("SELECT COUNT(*) FROM field_meetings WHERE field_user_id=? AND status='scheduled'",
                                  (uid,)).fetchone()[0]
    elif user["role"] in ("stage1", "stage2"):
        col = "stage1_owner_id" if user["role"] == "stage1" else "stage2_owner_id"
        active_count = db.execute(f"SELECT COUNT(*) FROM leads WHERE {col}=? AND phase=?",
                                  (uid, "stage1" if user["role"] == "stage1" else "stage2")).fetchone()[0]
    return render_template("team_edit.html", choices=role_choices(), u=user, same_role=same_role, active_count=active_count,
                           st=training_state(uid), work=work_of(user), removed_by=removed_by)


# ==========================================================================
# Errors
# ==========================================================================
# ==========================================================================
# Security headers, health check, robots
# ==========================================================================
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "media-src 'self' blob:; font-src 'self'; connect-src 'self'; manifest-src 'self'; worker-src 'self'; "
       "frame-src 'self' https://www.youtube-nocookie.com https://drive.google.com; object-src 'none'; "
       "base-uri 'self'; form-action 'self'; frame-ancestors 'self'")


@app.after_request
def security_headers(resp):
    h = resp.headers
    h.setdefault("Content-Security-Policy", CSP)
    h["X-Content-Type-Options"] = "nosniff"
    h["X-Frame-Options"] = "SAMEORIGIN"
    h["Referrer-Policy"] = "same-origin"
    h["Permissions-Policy"] = "microphone=(self), camera=(self), geolocation=(self), payment=(), usb=(), interest-cohort=()"
    h["Cross-Origin-Opener-Policy"] = "same-origin"
    h["X-Robots-Tag"] = "noindex, nofollow"
    if IS_HTTPS:
        h["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    ep = request.endpoint
    if ep == "static":
        pass                                   # versioned files: browser may cache
    elif ep in ("sop_file", "recording"):
        h["Cache-Control"] = "private, max-age=3600"
    else:
        h["Cache-Control"] = "no-store"         # lead data is never kept by shared caches / the back button
    return resp


@app.route("/healthz")
def healthz():
    try:
        get_db().execute("SELECT 1").fetchone()
        return jsonify(status="ok", version=APP_VERSION)
    except sqlite3.Error:
        return jsonify(status="db-error"), 503


@app.route("/robots.txt")
def robots():
    return Response("User-agent: *\nDisallow: /\n", mimetype="text/plain")


# ==========================================================================
# Admin: security log & backups
# ==========================================================================
AUDIT_LABELS = {
    "recording_access": "Changed who can record calls", "leads_bulk_deleted": "Leads deleted in bulk", "work_handed_over": "Handed over someone's work", "user_removed": "Removed from the team",
    "user_restored": "Brought back to the team", "admin_reset_from_server": "Super Admin login reset on the server",
    "login_wrong_team": "Login on the wrong team page",
    "opp_added": "Opportunity added", "opp_edited": "Opportunity edited", "opp_stage": "Opportunity stage changed",
    "opp_meeting": "Opportunity meeting saved", "opp_file": "Opportunity file uploaded",
    "opp_deleted": "Opportunity deleted", "opp_export": "Opportunities exported",
    "ops_station_added": "Ops: station added", "ops_station_edited": "Ops: station edited",
    "ops_station_closure": "Ops: station closure", "ops_sales_corrected": "Ops: sales corrected",
    "ops_payment_approved": "Ops: payment approved", "ops_payment_rejected": "Ops: payment rejected",
    "ops_document_uploaded": "Ops: document uploaded", "ops_document_viewed": "Ops: document viewed",
    "ops_document_verified": "Ops: document verified", "ops_document_rejected": "Ops: document rejected",
    "ops_template_uploaded": "Ops: template uploaded", "ops_stock_move": "Ops: stock movement",
    "ops_broadcast": "Ops: broadcast sent", "ops_guide_saved": "Ops: guide saved", "ops_guide_deleted": "Ops: guide deleted",
    "ops_settings_saved": "Ops: settings saved",
    "login": "Logged in", "login_failed": "Wrong password", "login_locked": "Blocked (too many tries)",
    "logout": "Logged out", "transcript_downloaded": "Downloaded a call transcript", "setup_admin_created": "First Admin created", "password_changed": "Changed own password", "password_reset": "Gave a temporary password",
    "password_change_failed": "Wrong current password", "user_created": "Login created",
    "user_updated": "Login changed", "user_deleted": "Login deleted",
    "user_signed_out_everywhere": "Logged out everywhere", "training_marked_done": "Training marked done",
    "training_reset": "Training reset", "leads_moved": "Leads moved", "lead_deleted": "Lead deleted",
    "call_deleted": "Call deleted", "payment_deleted": "Payment deleted", "export": "Exported",
    "import": "Imported leads", "sop_replaced": "SOP replaced", "sop_restored": "SOP restored",
    "sop_reset_original": "SOP reset to original", "sop_section_deleted": "SOP section deleted",
    "sop_file_added": "SOP file added", "sop_file_removed": "SOP file removed", "backup_download": "Backup downloaded",
    "backup_created": "Backup made", "logins_unlocked": "Login blocks cleared",
}


@app.route("/admin/security", methods=["GET", "POST"])
@super_admin_required
def security_log():
    db = get_db()
    if request.method == "POST" and request.form.get("action") == "unlock":
        db.execute("DELETE FROM login_attempts")
        db.commit()
        audit("logins_unlocked")
        flash("All login blocks cleared.", "ok")
        return redirect(url_for("security_log"))
    action = request.args.get("action", "")
    who = clean(request.args.get("who"), 60)
    sql, args = "SELECT * FROM audit_log WHERE 1=1", []
    if action in AUDIT_LABELS:
        sql += " AND action=?"
        args.append(action)
    if who:
        sql += " AND (username LIKE ? OR detail LIKE ?)"
        args += [f"%{who}%", f"%{who}%"]
    rows = db.execute(sql + " ORDER BY id DESC LIMIT 500", args).fetchall()
    since = fmt(now() - timedelta(days=1))
    stats = dict(
        logins=db.execute("SELECT COUNT(*) FROM audit_log WHERE action='login' AND at>=?", (since,)).fetchone()[0],
        failed=db.execute("SELECT COUNT(*) FROM audit_log WHERE action='login_failed' AND at>=?", (since,)).fetchone()[0],
        blocked=db.execute("SELECT COUNT(*) FROM audit_log WHERE action='login_locked' AND at>=?", (since,)).fetchone()[0],
        locked_now=db.execute("""SELECT COUNT(*) FROM (SELECT ip, username FROM login_attempts WHERE at>?
                                 GROUP BY ip, username HAVING COUNT(*) >= ?)""",
                              (time.time() - LOCK_WINDOW, LOCK_PER_USER)).fetchone()[0])
    return render_template("security_log.html", rows=rows, labels=AUDIT_LABELS, action=action, who=who,
                           stats=stats, https=IS_HTTPS)


@app.route("/admin/backups", methods=["GET", "POST"])
@super_admin_required
def backups():
    if request.method == "POST":
        action = request.form.get("action")
        if action == "now":
            path = ops.backup_db(DB_PATH, BACKUP_DIR, "manual")
            ops.prune_backups(BACKUP_DIR, BACKUP_KEEP)
            audit("backup_created", os.path.basename(path))
            flash("Backup saved on the server. Download it below to keep a copy elsewhere.", "ok")
        elif action == "full":
            out = os.path.join(BACKUP_DIR, "full-backup-latest.zip")
            ops.full_backup_zip(DB_PATH, DATA_DIR, out)
            audit("backup_download", "full zip (database + recordings + SOP files)")
            return send_file(out, as_attachment=True,
                             download_name=f"divyanubhuti-crm-full-{now().strftime('%Y%m%d-%H%M')}.zip")
        return redirect(url_for("backups"))
    items = ops.list_backups(BACKUP_DIR)
    for b in items:
        b["when"] = datetime.fromtimestamp(b["mtime"]).strftime("%d %b %Y, %I:%M %p")

    def folder_size(path):
        return sum(os.path.getsize(os.path.join(r, f)) for r, _d, fs in os.walk(path) for f in fs)
    disk = dict(db=os.path.getsize(DB_PATH), recordings=folder_size(REC_DIR), sop=folder_size(SOP_DIR),
                backups=folder_size(BACKUP_DIR))
    return render_template("backups.html", items=items, disk=disk, every=BACKUP_EVERY_HOURS, keep=BACKUP_KEEP)


@app.route("/admin/backups/<name>")
@super_admin_required
def backup_download(name):
    names = {b["name"] for b in ops.list_backups(BACKUP_DIR)}
    if name not in names:
        abort(404)
    audit("backup_download", name)
    return send_file(os.path.join(BACKUP_DIR, name), as_attachment=True, download_name=name)


@app.errorhandler(403)
def forbidden(_e):
    return render_template("message.html", title="Not allowed",
                           text="Your login doesn't have access to this page."), 403


@app.errorhandler(404)
def not_found(_e):
    return render_template("message.html", title="Not found",
                           text="That page or lead doesn't exist."), 404


@app.errorhandler(413)
def too_large(_e):
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=False, error="The recording is too large to upload."), 413
    if request.endpoint == "sop_file_add":
        return render_template("message.html", title="File too large",
                               text=f"SOP files can be up to {SOP_MAX_UPLOAD_MB} MB. Compress the video, or upload it "
                                    "to YouTube (Unlisted) / Google Drive and add it as a link instead."), 413
    return render_template("message.html", title="File too large",
                           text="That file is too large to upload."), 413


@app.errorhandler(405)
def bad_method(_e):
    return render_template("message.html", title="Not allowed", text="That action isn't available this way."), 405


@app.errorhandler(500)
def server_error(e):
    log.exception("server error on %s %s", request.method, request.path)
    return render_template("message.html", title="Something went wrong",
                           text="The CRM hit an error. Nothing was lost — go back and try again. "
                                "If it keeps happening, tell your admin."), 500


@app.route("/recording-access", methods=["GET", "POST"])
@login_required
def recording_access():
    """Admins and the Central team choose who may record calls and get transcripts."""
    me = current_user()
    if me["role"] not in RECORDING_MANAGERS:
        abort(403)
    db = get_db()
    people = db.execute("""SELECT id, full_name, username, role, can_record FROM users
                           WHERE active=1 AND role IN ('stage1','stage2','stage3','bd_admin')
                           ORDER BY CASE role WHEN 'bd_admin' THEN 0 WHEN 'stage1' THEN 1 WHEN 'stage2' THEN 2 ELSE 3 END,
                                    full_name""").fetchall()
    if request.method == "POST":
        on = {int(x) for x in request.form.getlist("on") if x.isdigit()}
        if request.form.get("all") == "1":
            on = {p["id"] for p in people}
        elif request.form.get("all") == "0":
            on = set()
        changed = []
        for p in people:
            want = 1 if p["id"] in on else 0
            if want != p["can_record"]:
                db.execute("UPDATE users SET can_record=? WHERE id=?", (want, p["id"]))
                changed.append(("+" if want else "-") + p["username"])
        db.commit()
        if changed:
            audit("recording_access", " ".join(changed)[:400])
            flash(f"Saved. Changed for {len(changed)} {'person' if len(changed) == 1 else 'people'}.", "ok")
        else:
            flash("Nothing changed.", "ok")
        return redirect(url_for("recording_access"))
    return render_template("recording_access.html", people=people,
                           on_count=sum(1 for p in people if p["can_record"]))


def reset_super_admin_from_env():
    """Recovery: set the Super Admin's login ID and password from CRM_RESET_ADMIN_ID / CRM_RESET_ADMIN_PASSWORD.
    Applied once per value (a marker in the data folder), so a restart never undoes a later password change.
    Remove both variables after use."""
    new_id = clean(os.environ.get("CRM_RESET_ADMIN_ID"), 40)
    new_pw = os.environ.get("CRM_RESET_ADMIN_PASSWORD") or ""
    if not new_id or not new_pw:
        return
    import hashlib
    mark = hashlib.sha256(f"{new_id}\n{new_pw}".encode()).hexdigest()
    mark_path = os.path.join(DATA_DIR, "ADMIN-RESET-DONE.txt")
    if os.path.exists(mark_path) and mark in open(mark_path, encoding="utf-8").read():
        return
    db = get_db()
    admin = db.execute("SELECT * FROM users WHERE role='admin' ORDER BY active DESC, id LIMIT 1").fetchone()
    if admin is None:
        log.warning("Admin reset skipped: there is no Super Admin yet (use the setup page).")
        return
    clash = db.execute("SELECT id FROM users WHERE lower(username)=lower(?) AND id<>?", (new_id, admin["id"])).fetchone()
    if clash or len(new_pw) < MIN_PASSWORD:
        log.warning("Admin reset skipped: that login ID is taken by someone else, or the password is too short.")
        return
    db.execute("""UPDATE users SET username=?, password_hash=?, default_password=0, active=1,
                  session_version=session_version+1 WHERE id=?""",
               (new_id, generate_password_hash(new_pw), admin["id"]))
    db.execute("DELETE FROM login_attempts")
    db.execute("INSERT INTO audit_log (user_id, username, action, detail, ip, at) VALUES (?,?,?,?,?,?)",
               (admin["id"], new_id, "admin_reset_from_server", f"login ID was {admin['username']}", "server", now_str()))
    db.commit()
    with open(mark_path, "a", encoding="utf-8") as f:
        f.write(mark + "\n")
    log.warning("Super Admin login was reset from the server settings. Remove CRM_RESET_ADMIN_* now.")


with app.app_context():
    init_db()
    reset_super_admin_from_env()


# Operations workspace (stations, franchise, staff, billing, devices, tickets) - see operations.py
operations.register(__import__("sys").modules[__name__])
# Business opportunities: tenders, immersive domes / rooms, special requests (Admin + Central) - see opportunities.py
opportunities.register(__import__("sys").modules[__name__])
operations.CORE_OPEN.add("recording_access")   # Operations Admin and Central team reach it from Operations

# Guided tours (arrows + notes on every screen for new logins) - see tours.py
import tours  # noqa: E402
tours.register(__import__("sys").modules[__name__])
import india_map  # noqa: E402
india_map.register(app)
import storage  # noqa: E402
storage.register(__import__("sys").modules[__name__])
import admin_tools  # noqa: E402
admin_tools.register(__import__("sys").modules[__name__])
import sheets  # noqa: E402
sheets.register(__import__("sys").modules[__name__])
import hiring  # noqa: E402
hiring.register(__import__("sys").modules[__name__])


if __name__ == "__main__":
    # Local / office use only. On a server use gunicorn (see DEPLOY.md) - never the debug server.
    port = int(os.environ.get("PORT", "5000"))
    host = os.environ.get("CRM_HOST", "127.0.0.1")
    print(f"\n  Divyanubhuti CRM is running at  http://localhost:{port}\n")
    if _needs_setup_now():
        print(f"  First start: create the Admin with setup code  {setup_code()}\n")
    app.run(host=host, port=port, debug=_env_flag("CRM_DEBUG"))
