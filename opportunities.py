"""
Business opportunities (Admin + Central team only)
Tenders, immersive domes, immersive rooms and special requests: each opportunity keeps the client,
contact, value, stage, deadline and owner, plus every meeting (with whom, when, how it went, next step),
documents (tender papers, proposals, quotations) and an activity log.

Routes live on the Operations blueprint (/ops/opportunities...), so they share its access gate,
CSRF protection and upload helpers. Plugged in with opportunities.register(app_module) after
operations.register().
"""
import io
import os
from datetime import timedelta

from functools import wraps

from flask import abort, flash, redirect, render_template, request, send_file, url_for

import operations as opsmod
from operations import bp, me, save_upload, serve, safe_cell, to_amount, DOC_EXT
from operations import level as ops_level

core = None
FOLDER = "opp_files"
MIN_LEVEL = 4            # central team (4), Operations Admin / Business Dev. Admin / Super Admin (5)


def level(u=None):
    """Opportunities only: the Business development admin counts as level 5 here (and nowhere else in Operations)."""
    u = u if u is not None else me()
    if u and u["role"] == "bd_admin":
        return 5
    return ops_level(u)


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

KINDS = {"tender": "Tender", "dome": "Immersive dome", "room": "Immersive room", "special": "Special request",
         "other": "Other"}
KIND_ICONS = {"tender": "📑", "dome": "🪐", "room": "🏛️", "special": "⭐", "other": "💼"}
STAGES = {"new": "New", "contacted": "Contacted", "meeting": "Meeting done", "proposal": "Proposal / bid sent",
          "negotiation": "Negotiation", "won": "Won", "lost": "Lost", "hold": "On hold"}
OPEN_STAGES = ("new", "contacted", "meeting", "proposal", "negotiation", "hold")
SOURCES = ["Government portal (GeM / e-tender)", "Website / enquiry", "Referral", "Event / expo", "Existing partner",
           "Cold call / outreach", "Social media", "Other"]
MEET_MODES = ["In person", "Video call", "Phone call", "Site visit", "Presentation / demo"]
MEET_STATUS = {"planned": "Planned", "done": "Done", "cancelled": "Cancelled"}
OUTCOMES = {"positive": "👍 Positive", "neutral": "😐 Neutral", "negative": "👎 Negative"}
FILE_KINDS = ["Tender document", "Proposal / bid", "Quotation", "Drawing / layout", "Photo", "Agreement / PO", "Other"]
FILE_EXT = dict(DOC_EXT, doc="application/msword",
                docx="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                xls="application/vnd.ms-excel",
                xlsx="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                ppt="application/vnd.ms-powerpoint",
                pptx="application/vnd.openxmlformats-officedocument.presentationml.presentation",
                zip="application/zip")

SCHEMA = """
CREATE TABLE IF NOT EXISTS opp_items (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    kind          TEXT NOT NULL,
    title         TEXT NOT NULL,
    organisation  TEXT,
    contact_name  TEXT, contact_role TEXT, contact_phone TEXT, contact_email TEXT,
    city          TEXT, state TEXT,
    value         REAL,
    stage         TEXT NOT NULL DEFAULT 'new',
    priority      TEXT NOT NULL DEFAULT 'normal',
    owner_id      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    source        TEXT,
    reference_no  TEXT,
    deadline      TEXT,
    emd           REAL,
    specs         TEXT,
    description   TEXT,
    next_step     TEXT,
    next_at       TEXT,
    lost_reason   TEXT,
    created_by    INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    closed_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_opp_stage ON opp_items(stage);
CREATE TABLE IF NOT EXISTS opp_meetings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    opp_id      INTEGER NOT NULL REFERENCES opp_items(id) ON DELETE CASCADE,
    status      TEXT NOT NULL DEFAULT 'planned',
    meet_at     TEXT NOT NULL,
    mode        TEXT,
    place       TEXT,
    with_whom   TEXT,
    our_team    TEXT,
    agenda      TEXT,
    summary     TEXT,
    outcome     TEXT,
    next_step   TEXT,
    next_at     TEXT,
    created_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_opp_meet ON opp_meetings(opp_id, meet_at);
CREATE TABLE IF NOT EXISTS opp_files (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    opp_id      INTEGER NOT NULL REFERENCES opp_items(id) ON DELETE CASCADE,
    label       TEXT,
    stored      TEXT NOT NULL,
    original    TEXT,
    size        INTEGER,
    uploaded_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    uploaded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS opp_events (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    opp_id   INTEGER NOT NULL REFERENCES opp_items(id) ON DELETE CASCADE,
    user_id  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    at       TEXT NOT NULL,
    kind     TEXT NOT NULL,
    text     TEXT
);
"""


def register(app_module):
    global core
    core = app_module
    os.makedirs(os.path.join(core.DATA_DIR, FOLDER), exist_ok=True)
    with core.app.app_context():
        db = core.get_db()
        db.executescript(SCHEMA)
        db.commit()
    core.app.context_processor(lambda: dict(OPP_KINDS=KINDS, OPP_STAGES=STAGES, OPP_ICONS=KIND_ICONS,
                                            opp_summary=_summary))
    opsmod.EXTRA_ALERTS.append(opp_alerts)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def owners():
    return core.get_db().execute("""SELECT id, full_name, role FROM users WHERE role IN ('admin','bd_admin','ops_admin','central') AND active=1
                                    ORDER BY role DESC, full_name""").fetchall()


def opp_or_404(oid):
    o = core.get_db().execute("""SELECT o.*, w.full_name AS owner_name, c.full_name AS creator FROM opp_items o
                                 LEFT JOIN users w ON w.id=o.owner_id LEFT JOIN users c ON c.id=o.created_by
                                 WHERE o.id=?""", (oid,)).fetchone()
    if not o:
        abort(404)
    return o


def log(oid, kind, text):
    core.get_db().execute("INSERT INTO opp_events (opp_id, user_id, at, kind, text) VALUES (?,?,?,?,?)",
                          (oid, me()["id"], core.now_str(), kind, text))


def touch(oid):
    core.get_db().execute("UPDATE opp_items SET updated_at=? WHERE id=?", (core.now_str(), oid))


def _dt(prefix, f):
    """date + optional time fields -> 'YYYY-MM-DD HH:MM' (or None)."""
    d = f.get(prefix + "_date")
    if not d:
        return None
    t = f.get(prefix + "_time") or "11:00"
    return core.parse_dt(d, t)


def _form(f):
    """Validated opportunity fields from a form, or (None, error)."""
    kind = f.get("kind") if f.get("kind") in KINDS else None
    title = core.clean(f.get("title"), 160)
    if not kind:
        return None, "Choose the type of opportunity."
    if not title:
        return None, "Give the opportunity a short title, e.g. “Science centre dome – Ahmedabad”."
    owner = core.to_int(f.get("owner_id")) or None
    if owner and owner not in {o["id"] for o in owners()}:
        owner = None
    value_raw = (f.get("value") or "").strip()
    value = to_amount(value_raw) if value_raw else None
    if value_raw and value is None:
        return None, "Write the value as a number in rupees, e.g. 2500000."
    emd_raw = (f.get("emd") or "").strip()
    emd = to_amount(emd_raw) if emd_raw else None
    deadline = core.parse_date(f.get("deadline")) if f.get("deadline") else None
    if f.get("deadline") and not deadline:
        return None, "The deadline date is not valid."
    phone = core.clean(f.get("contact_phone"), 40)
    email = core.clean(f.get("contact_email"), 120)
    if email and "@" not in email:
        return None, "The email address looks wrong."
    return dict(kind=kind, title=title, organisation=core.clean(f.get("organisation"), 160),
                contact_name=core.clean(f.get("contact_name"), 120), contact_role=core.clean(f.get("contact_role"), 120),
                contact_phone=phone, contact_email=email, city=core.clean(f.get("city"), 80),
                state=core.clean(f.get("state"), 80), value=value,
                priority="high" if f.get("priority") == "high" else "normal", owner_id=owner,
                source=core.clean(f.get("source"), 80), reference_no=core.clean(f.get("reference_no"), 120),
                deadline=deadline, emd=emd, specs=core.clean(f.get("specs"), 1000),
                description=core.clean(f.get("description"), 5000)), None


def kpis(db):
    t = core.today_str()
    week = core.add_days(7)
    row = db.execute(f"""SELECT
        SUM(stage IN {OPEN_STAGES}) AS open_n,
        COALESCE(SUM(CASE WHEN stage IN {OPEN_STAGES} THEN value END), 0) AS open_value,
        SUM(stage='won') AS won_n, COALESCE(SUM(CASE WHEN stage='won' THEN value END), 0) AS won_value,
        SUM(stage='lost') AS lost_n,
        SUM(stage IN {OPEN_STAGES} AND deadline IS NOT NULL AND deadline BETWEEN ? AND ?) AS due_n
        FROM opp_items""", (t, core.add_days(14))).fetchone()
    meet_n = db.execute("SELECT COUNT(*) FROM opp_meetings WHERE status='planned' AND substr(meet_at,1,10) BETWEEN ? AND ?",
                        (t, week)).fetchone()[0]
    return dict(open_n=row["open_n"] or 0, open_value=row["open_value"], won_n=row["won_n"] or 0,
                won_value=row["won_value"], lost_n=row["lost_n"] or 0, due_n=row["due_n"] or 0, meet_n=meet_n)


def _summary():
    db = core.get_db()
    return dict(k=kpis(db), meetings=upcoming_meetings(db, 3))


def upcoming_meetings(db, limit=8):
    return db.execute("""SELECT m.*, o.title, o.kind, o.organisation FROM opp_meetings m JOIN opp_items o ON o.id=m.opp_id
                         WHERE m.status='planned' ORDER BY m.meet_at LIMIT ?""", (limit,)).fetchall()


def opp_alerts(u, links, pop):
    """Bell links / pop-ups for the central team and Admin: meetings today, overdue updates, close deadlines."""
    if level(u) < MIN_LEVEL:
        return
    db = core.get_db()
    t = core.today_str()
    nowv = core.now_str()
    today_n = db.execute("SELECT COUNT(*) FROM opp_meetings WHERE status='planned' AND substr(meet_at,1,10)=?",
                         (t,)).fetchone()[0]
    if today_n:
        links.append(dict(label=f"{today_n} business meeting(s) today", sub="opportunities",
                          url=url_for("ops.opp_meetings"), hot=True))
    late = db.execute("SELECT COUNT(*) FROM opp_meetings WHERE status='planned' AND meet_at<? AND substr(meet_at,1,10)<?",
                      (nowv, t)).fetchone()[0]
    if late:
        links.append(dict(label=f"{late} meeting(s) to update", sub="past meetings: write how they went",
                          url=url_for("ops.opp_meetings", view="update"), hot=True))
    due = db.execute(f"""SELECT COUNT(*) FROM opp_items WHERE stage IN {OPEN_STAGES} AND deadline BETWEEN ? AND ?""",
                     (t, core.add_days(3))).fetchone()[0]
    if due:
        links.append(dict(label=f"{due} deadline(s) in 3 days", sub="tenders / proposals",
                          url=url_for("ops.opportunities", sort="deadline"), hot=True))
    soon = (core.now() + timedelta(minutes=60)).strftime("%Y-%m-%d %H:%M")
    for m in db.execute("""SELECT m.id, m.opp_id, m.meet_at, m.with_whom, m.place, o.title FROM opp_meetings m
                           JOIN opp_items o ON o.id=m.opp_id WHERE m.status='planned' AND m.meet_at BETWEEN ? AND ?""",
                        (nowv, soon)):
        pop.append(dict(key=f"om{m['id']}", title="📅 Meeting soon: " + m["title"],
                        body=f"{m['meet_at'][11:]} · {m['with_whom'] or ''} {('· ' + m['place']) if m['place'] else ''}",
                        url=url_for("ops.opportunity", oid=m["opp_id"])))


# --------------------------------------------------------------------------
# list / new / detail
# --------------------------------------------------------------------------
@bp.route("/opportunities")
@require(MIN_LEVEL)
def opportunities():
    db = core.get_db()
    kind = request.args.get("kind", "")
    stage = request.args.get("stage", "open")
    owner = core.to_int(request.args.get("owner"))
    q = core.clean(request.args.get("q"), 80)
    sort = request.args.get("sort", "")
    where, args = ["1=1"], []
    if kind in KINDS:
        where.append("o.kind=?"); args.append(kind)
    if stage == "open":
        where.append(f"o.stage IN {OPEN_STAGES}")
    elif stage in STAGES:
        where.append("o.stage=?"); args.append(stage)
    if owner:
        where.append("o.owner_id=?"); args.append(owner)
    if q:
        where.append("(o.title LIKE ? OR o.organisation LIKE ? OR o.contact_name LIKE ? OR o.city LIKE ? OR o.reference_no LIKE ?)")
        args += [f"%{q}%"] * 5
    order = {"deadline": "o.deadline IS NULL, o.deadline", "value": "COALESCE(o.value,0) DESC",
             "next": "o.next_at IS NULL, o.next_at"}.get(sort, "(o.priority='high') DESC, o.updated_at DESC")
    rows = db.execute(f"""SELECT o.*, w.full_name AS owner_name,
                            (SELECT COUNT(*) FROM opp_meetings m WHERE m.opp_id=o.id AND m.status='done') AS n_met,
                            (SELECT MAX(meet_at) FROM opp_meetings m WHERE m.opp_id=o.id AND m.status='done') AS last_met,
                            (SELECT MIN(meet_at) FROM opp_meetings m WHERE m.opp_id=o.id AND m.status='planned') AS next_meet
                          FROM opp_items o LEFT JOIN users w ON w.id=o.owner_id
                          WHERE {' AND '.join(where)} ORDER BY {order} LIMIT 500""", args).fetchall()
    kind_counts = {r[0]: r[1] for r in db.execute(
        f"SELECT kind, COUNT(*) FROM opp_items WHERE stage IN {OPEN_STAGES} GROUP BY kind")}
    return render_template("ops/opportunities.html", rows=rows, kind=kind, stage=stage, owner=owner, q=q, sort=sort,
                           owners=owners(), kind_counts=kind_counts, k=kpis(db), meetings=upcoming_meetings(db, 6),
                           today=core.today_str(), now=core.now_str())


@bp.route("/opportunities/new", methods=["GET", "POST"])
@require(MIN_LEVEL)
def opp_new():
    if request.method == "POST":
        data, err = _form(request.form)
        if err:
            flash(err, "error")
            return render_template("ops/opp_form.html", o=request.form, owners=owners(), SOURCES=SOURCES, new=True)
        db = core.get_db()
        nowv = core.now_str()
        data.update(stage="new", created_by=me()["id"], created_at=nowv, updated_at=nowv)
        data["owner_id"] = data["owner_id"] or me()["id"]
        cols = ", ".join(data)
        cur = db.execute(f"INSERT INTO opp_items ({cols}) VALUES ({', '.join('?' * len(data))})", list(data.values()))
        log(cur.lastrowid, "created", f"{KINDS[data['kind']]} added")
        db.commit()
        core.audit("opp_added", f"#{cur.lastrowid} {data['title']}")
        flash("Opportunity saved. Next: plan the first meeting or upload the tender papers.", "ok")
        return redirect(url_for("ops.opportunity", oid=cur.lastrowid))
    pre = dict(kind=request.args.get("kind") if request.args.get("kind") in KINDS else "tender",
               owner_id=me()["id"])
    return render_template("ops/opp_form.html", o=pre, owners=owners(), SOURCES=SOURCES, new=True)


@bp.route("/opportunities/<int:oid>")
@require(MIN_LEVEL)
def opportunity(oid):
    db = core.get_db()
    o = opp_or_404(oid)
    meetings = db.execute("""SELECT m.*, x.full_name AS by_name FROM opp_meetings m LEFT JOIN users x ON x.id=m.created_by
                             WHERE m.opp_id=? ORDER BY (m.status='planned') DESC,
                             CASE WHEN m.status='planned' THEN m.meet_at END ASC, m.meet_at DESC""", (oid,)).fetchall()
    files = db.execute("""SELECT f.*, x.full_name AS by_name FROM opp_files f LEFT JOIN users x ON x.id=f.uploaded_by
                          WHERE f.opp_id=? ORDER BY f.id DESC""", (oid,)).fetchall()
    events = db.execute("""SELECT e.*, x.full_name FROM opp_events e LEFT JOIN users x ON x.id=e.user_id
                           WHERE e.opp_id=? ORDER BY e.id DESC LIMIT 60""", (oid,)).fetchall()
    return render_template("ops/opportunity.html", o=o, meetings=meetings, files=files, events=events,
                           MEET_MODES=MEET_MODES, MEET_STATUS=MEET_STATUS, OUTCOMES=OUTCOMES, FILE_KINDS=FILE_KINDS,
                           today=core.today_str(), now=core.now_str(), is_admin=level() >= 5)


@bp.route("/opportunities/<int:oid>/edit", methods=["GET", "POST"])
@require(MIN_LEVEL)
def opp_edit(oid):
    o = opp_or_404(oid)
    if request.method == "POST":
        data, err = _form(request.form)
        if err:
            flash(err, "error")
            return render_template("ops/opp_form.html", o=dict(request.form, id=oid), owners=owners(), SOURCES=SOURCES,
                                   new=False)
        db = core.get_db()
        changed = [k for k, v in data.items() if (o[k] or None) != (v or None)]
        data["updated_at"] = core.now_str()
        db.execute(f"UPDATE opp_items SET {', '.join(k + '=?' for k in data)} WHERE id=?", [*data.values(), oid])
        if changed:
            log(oid, "edited", "Changed: " + ", ".join(c.replace("_", " ") for c in changed))
        db.commit()
        core.audit("opp_edited", f"#{oid}")
        flash("Saved.", "ok")
        return redirect(url_for("ops.opportunity", oid=oid))
    return render_template("ops/opp_form.html", o=o, owners=owners(), SOURCES=SOURCES, new=False)


@bp.route("/opportunities/<int:oid>/stage", methods=["POST"])
@require(MIN_LEVEL)
def opp_stage(oid):
    o = opp_or_404(oid)
    st = request.form.get("stage")
    if st not in STAGES:
        abort(400)
    reason = core.clean(request.form.get("reason"), 500)
    if st == "lost" and not reason:
        flash("Write why it was lost (e.g. price, lost the tender to another bidder, project cancelled).", "error")
        return redirect(url_for("ops.opportunity", oid=oid))
    if st == o["stage"]:
        return redirect(url_for("ops.opportunity", oid=oid))
    db = core.get_db()
    closed = core.now_str() if st in ("won", "lost") else None
    db.execute("UPDATE opp_items SET stage=?, lost_reason=?, closed_at=?, updated_at=? WHERE id=?",
               (st, reason if st == "lost" else o["lost_reason"], closed, core.now_str(), oid))
    log(oid, "stage", f"{STAGES[o['stage']]} → {STAGES[st]}" + (f": {reason}" if reason else ""))
    db.commit()
    core.audit("opp_stage", f"#{oid} {o['stage']} -> {st}")
    flash({"won": "Marked as won 🎉", "lost": "Marked as lost."}.get(st, f"Stage changed to {STAGES[st]}."), "ok")
    return redirect(url_for("ops.opportunity", oid=oid))


@bp.route("/opportunities/<int:oid>/next", methods=["POST"])
@require(MIN_LEVEL)
def opp_next(oid):
    opp_or_404(oid)
    step = core.clean(request.form.get("next_step"), 300)
    at = _dt("next", request.form)
    db = core.get_db()
    db.execute("UPDATE opp_items SET next_step=?, next_at=?, updated_at=? WHERE id=?", (step or None, at, core.now_str(), oid))
    log(oid, "next", ("Next step: " + step + (f" ({at})" if at else "")) if step else "Next step cleared")
    db.commit()
    flash("Next step saved.", "ok")
    return redirect(url_for("ops.opportunity", oid=oid))


@bp.route("/opportunities/<int:oid>/note", methods=["POST"])
@require(MIN_LEVEL)
def opp_note(oid):
    opp_or_404(oid)
    text = core.clean(request.form.get("text"), 3000)
    if not text:
        flash("Write the note first.", "error")
    else:
        log(oid, "note", text)
        touch(oid)
        core.get_db().commit()
        flash("Note added.", "ok")
    return redirect(url_for("ops.opportunity", oid=oid) + "#activity")


@bp.route("/opportunities/<int:oid>/delete", methods=["POST"])
@require(5)
def opp_delete(oid):
    o = opp_or_404(oid)
    db = core.get_db()
    for f in db.execute("SELECT stored FROM opp_files WHERE opp_id=?", (oid,)):
        try:
            os.remove(os.path.join(core.DATA_DIR, FOLDER, os.path.basename(f["stored"])))
        except OSError:
            pass
    db.execute("DELETE FROM opp_items WHERE id=?", (oid,))
    db.commit()
    core.audit("opp_deleted", f"#{oid} {o['title']}")
    flash("Opportunity deleted.", "ok")
    return redirect(url_for("ops.opportunities"))


# --------------------------------------------------------------------------
# meetings
# --------------------------------------------------------------------------
def _meeting_fields(f):
    at = _dt("meet", f)
    if not at:
        return None, "Choose the meeting date."
    status = f.get("status") if f.get("status") in MEET_STATUS else "planned"
    outcome = f.get("outcome") if f.get("outcome") in OUTCOMES else None
    summary = core.clean(f.get("summary"), 5000)
    if status == "done" and not summary:
        return None, "Write how the meeting went (what was discussed and agreed)."
    return dict(status=status, meet_at=at, mode=f.get("mode") if f.get("mode") in MEET_MODES else None,
                place=core.clean(f.get("place"), 200), with_whom=core.clean(f.get("with_whom"), 500),
                our_team=core.clean(f.get("our_team"), 300), agenda=core.clean(f.get("agenda"), 2000),
                summary=summary or None, outcome=outcome if status == "done" else None,
                next_step=core.clean(f.get("next_step"), 300) or None, next_at=_dt("next", f)), None


def _after_meeting(oid, m):
    """A finished meeting moves early-stage opportunities to 'Meeting done' and carries its next step over."""
    db = core.get_db()
    o = db.execute("SELECT stage FROM opp_items WHERE id=?", (oid,)).fetchone()
    if m["status"] == "done" and o["stage"] in ("new", "contacted"):
        db.execute("UPDATE opp_items SET stage='meeting' WHERE id=?", (oid,))
        log(oid, "stage", f"{STAGES[o['stage']]} → {STAGES['meeting']} (meeting logged)")
    if m["status"] == "done" and m.get("next_step"):
        db.execute("UPDATE opp_items SET next_step=?, next_at=? WHERE id=?", (m["next_step"], m["next_at"], oid))
    touch(oid)


@bp.route("/opportunities/<int:oid>/meetings", methods=["POST"])
@require(MIN_LEVEL)
def opp_meeting_add(oid):
    opp_or_404(oid)
    m, err = _meeting_fields(request.form)
    if err:
        flash(err, "error")
        return redirect(url_for("ops.opportunity", oid=oid) + "#meet-form")
    db = core.get_db()
    nowv = core.now_str()
    m.update(opp_id=oid, created_by=me()["id"], created_at=nowv, updated_at=nowv)
    db.execute(f"INSERT INTO opp_meetings ({', '.join(m)}) VALUES ({', '.join('?' * len(m))})", list(m.values()))
    who = f" with {m['with_whom']}" if m["with_whom"] else ""
    log(oid, "meeting", ("Meeting logged" if m["status"] == "done" else "Meeting planned") + f"{who} on {m['meet_at']}")
    _after_meeting(oid, m)
    db.commit()
    core.audit("opp_meeting", f"#{oid} {m['status']} {m['meet_at']}")
    flash("Meeting saved." if m["status"] == "done" else "Meeting planned. It will show in the 🔔 bell on the day.", "ok")
    return redirect(url_for("ops.opportunity", oid=oid) + "#meetings")


@bp.route("/opportunities/meetings/<int:mid>", methods=["GET", "POST"])
@require(MIN_LEVEL)
def opp_meeting(mid):
    db = core.get_db()
    m = db.execute("""SELECT m.*, o.title, o.kind, o.organisation FROM opp_meetings m JOIN opp_items o ON o.id=m.opp_id
                      WHERE m.id=?""", (mid,)).fetchone()
    if not m:
        abort(404)
    if request.method == "POST":
        data, err = _meeting_fields(request.form)
        if err:
            flash(err, "error")
            return redirect(url_for("ops.opp_meeting", mid=mid))
        data["updated_at"] = core.now_str()
        db.execute(f"UPDATE opp_meetings SET {', '.join(k + '=?' for k in data)} WHERE id=?", [*data.values(), mid])
        if data["status"] != m["status"]:
            log(m["opp_id"], "meeting", f"Meeting on {data['meet_at']}: {MEET_STATUS[m['status']]} → {MEET_STATUS[data['status']]}")
        else:
            log(m["opp_id"], "meeting", f"Meeting on {data['meet_at']} updated")
        _after_meeting(m["opp_id"], data)
        db.commit()
        flash("Meeting updated.", "ok")
        return redirect(url_for("ops.opportunity", oid=m["opp_id"]) + "#meetings")
    return render_template("ops/opp_meeting.html", m=m, MEET_MODES=MEET_MODES, MEET_STATUS=MEET_STATUS,
                           OUTCOMES=OUTCOMES)


@bp.route("/opportunities/meetings")
@require(MIN_LEVEL)
def opp_meetings():
    db = core.get_db()
    view = request.args.get("view", "upcoming")
    kind = request.args.get("kind", "")
    nowv = core.now_str()
    where, args, order = [], [], "m.meet_at"
    if view == "upcoming":
        where.append("m.status='planned' AND m.meet_at>=?"); args.append(core.today_str())
    elif view == "update":
        where.append("m.status='planned' AND m.meet_at<?"); args.append(nowv)
    elif view == "done":
        where.append("m.status='done'"); order = "m.meet_at DESC"
    else:
        order = "m.meet_at DESC"
    if kind in KINDS:
        where.append("o.kind=?"); args.append(kind)
    rows = db.execute(f"""SELECT m.*, o.title, o.kind, o.organisation, o.stage, x.full_name AS by_name
                          FROM opp_meetings m JOIN opp_items o ON o.id=m.opp_id LEFT JOIN users x ON x.id=m.created_by
                          WHERE {' AND '.join(where) or '1=1'} ORDER BY {order} LIMIT 400""", args).fetchall()
    late = db.execute("SELECT COUNT(*) FROM opp_meetings WHERE status='planned' AND meet_at<?", (nowv,)).fetchone()[0]
    return render_template("ops/opp_meetings.html", rows=rows, view=view, kind=kind, late=late, MEET_STATUS=MEET_STATUS,
                           OUTCOMES=OUTCOMES, now=nowv)


# --------------------------------------------------------------------------
# files
# --------------------------------------------------------------------------
@bp.route("/opportunities/<int:oid>/files", methods=["POST"])
@require(MIN_LEVEL)
def opp_file_add(oid):
    opp_or_404(oid)
    f = request.files.get("file")
    label = request.form.get("label") if request.form.get("label") in FILE_KINDS else "Other"
    try:
        stored, original, size = save_upload(f, FOLDER, FILE_EXT, f"o{oid}")
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for("ops.opportunity", oid=oid) + "#files")
    db = core.get_db()
    db.execute("INSERT INTO opp_files (opp_id, label, stored, original, size, uploaded_by, uploaded_at) VALUES (?,?,?,?,?,?,?)",
               (oid, label, stored, original, size, me()["id"], core.now_str()))
    log(oid, "file", f"{label} uploaded: {original}")
    touch(oid)
    db.commit()
    core.audit("opp_file", f"#{oid} {original}")
    flash("File uploaded.", "ok")
    return redirect(url_for("ops.opportunity", oid=oid) + "#files")


@bp.route("/opportunities/files/<int:fid>")
@require(MIN_LEVEL)
def opp_file(fid):
    r = core.get_db().execute("SELECT * FROM opp_files WHERE id=?", (fid,)).fetchone()
    if not r:
        abort(404)
    return serve(FOLDER, r["stored"], FILE_EXT, download_name=r["original"])


@bp.route("/opportunities/files/<int:fid>/delete", methods=["POST"])
@require(MIN_LEVEL)
def opp_file_delete(fid):
    db = core.get_db()
    r = db.execute("SELECT * FROM opp_files WHERE id=?", (fid,)).fetchone()
    if not r:
        abort(404)
    try:
        os.remove(os.path.join(core.DATA_DIR, FOLDER, os.path.basename(r["stored"])))
    except OSError:
        pass
    db.execute("DELETE FROM opp_files WHERE id=?", (fid,))
    log(r["opp_id"], "file", f"File removed: {r['original']}")
    db.commit()
    flash("File removed.", "ok")
    return redirect(url_for("ops.opportunity", oid=r["opp_id"]) + "#files")


# --------------------------------------------------------------------------
# export
# --------------------------------------------------------------------------
@bp.route("/opportunities/export.xlsx")
@require(MIN_LEVEL)
def opp_export():
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    db = core.get_db()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Opportunities"
    head = ["#", "Type", "Title", "Organisation", "Contact", "Designation", "Phone", "Email", "City", "State",
            "Value (₹)", "Stage", "Priority", "Owner", "Source", "Reference / tender no.", "Deadline", "EMD (₹)",
            "Specs", "Next step", "Next step on", "Meetings done", "Last meeting", "Lost reason", "Created", "Updated"]
    ws.append(head)
    for o in db.execute("""SELECT o.*, w.full_name AS owner_name,
                             (SELECT COUNT(*) FROM opp_meetings m WHERE m.opp_id=o.id AND m.status='done') AS n_met,
                             (SELECT MAX(meet_at) FROM opp_meetings m WHERE m.opp_id=o.id AND m.status='done') AS last_met
                           FROM opp_items o LEFT JOIN users w ON w.id=o.owner_id ORDER BY o.id"""):
        ws.append([safe_cell(v) for v in (o["id"], KINDS.get(o["kind"]), o["title"], o["organisation"], o["contact_name"],
                   o["contact_role"], o["contact_phone"], o["contact_email"], o["city"], o["state"], o["value"],
                   STAGES.get(o["stage"]), o["priority"], o["owner_name"], o["source"], o["reference_no"], o["deadline"],
                   o["emd"], o["specs"], o["next_step"], o["next_at"], o["n_met"], o["last_met"], o["lost_reason"],
                   o["created_at"], o["updated_at"])])
    ws2 = wb.create_sheet("Meetings")
    ws2.append(["Opportunity #", "Opportunity", "Type", "When", "Status", "Mode", "Place", "With whom", "Our team",
                "Agenda", "How it went", "Outcome", "Next step", "Next step on", "Logged by"])
    for m in db.execute("""SELECT m.*, o.title, o.kind, x.full_name AS by_name FROM opp_meetings m
                           JOIN opp_items o ON o.id=m.opp_id LEFT JOIN users x ON x.id=m.created_by ORDER BY m.meet_at"""):
        ws2.append([safe_cell(v) for v in (m["opp_id"], m["title"], KINDS.get(m["kind"]), m["meet_at"],
                    MEET_STATUS.get(m["status"]), m["mode"], m["place"], m["with_whom"], m["our_team"], m["agenda"],
                    m["summary"], OUTCOMES.get(m["outcome"], ""), m["next_step"], m["next_at"], m["by_name"])])
    for sheet in (ws, ws2):
        for c in sheet[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="3B1F52")
        sheet.freeze_panes = "A2"
        for col in sheet.columns:
            sheet.column_dimensions[col[0].column_letter].width = min(40, max(10, *(len(str(c.value or "")) for c in col[:50])))
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    core.audit("opp_export", "")
    return send_file(buf, as_attachment=True, download_name=f"business-opportunities-{core.today_str()}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
