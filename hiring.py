"""Hiring: job openings, a public apply link, candidate pipeline, interviews with reminders, one-tap WhatsApp
messages, and "Hire" that creates the new person's CRM login (with a temporary password) in one step.

Who manages hiring: Super Admin (all), Operations Admin and Central team (Operations jobs: station staff,
franchise, supervisors), Business Dev. Admin (Business development jobs: callers, closers, field team).
"""
import re
import secrets
import time
from datetime import datetime, timedelta
from urllib.parse import quote

from flask import abort, flash, redirect, render_template, request, url_for

core = None
FOLDER = "hiring"
STAGES = {"applied": "Applied", "screening": "Screening", "interview": "Interview", "offer": "Offer",
          "hired": "Hired", "rejected": "Not selected"}
OPEN_STAGES = ("applied", "screening", "interview", "offer")
JOB_ROLES = {"ops": {"staff": "Station staff", "franchise": "Franchise owner", "supervisor": "Supervisor", "central": "Central team"},
             "bd": {"stage1": "Category 1 · First Impression", "stage2": "Category 2 · Closing", "stage3": "Category 3 · Field meetings"}}
RESUME_EXT = {"pdf": "application/pdf", "doc": "application/msword",
              "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
              "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png"}
_apply_hits = {}

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT NOT NULL,
    team        TEXT NOT NULL,
    role        TEXT NOT NULL,
    location    TEXT,
    station_id  INTEGER,
    description TEXT,
    openings    INTEGER NOT NULL DEFAULT 1,
    status      TEXT NOT NULL DEFAULT 'open',
    token       TEXT NOT NULL UNIQUE,
    created_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS candidates (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id         INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    name           TEXT NOT NULL,
    phone          TEXT,
    email          TEXT,
    city           TEXT,
    experience     TEXT,
    note           TEXT,
    resume         TEXT,
    resume_name    TEXT,
    source         TEXT,
    stage          TEXT NOT NULL DEFAULT 'applied',
    rating         INTEGER,
    interview_at   TEXT,
    interview_place TEXT,
    hired_user_id  INTEGER,
    created_at     TEXT NOT NULL,
    updated_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_cand_job ON candidates(job_id, stage);
CREATE TABLE IF NOT EXISTS candidate_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id INTEGER NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    user_id      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    text         TEXT NOT NULL,
    at           TEXT NOT NULL
);
"""


# --------------------------------------------------------------------------
# access
# --------------------------------------------------------------------------
def my_teams(u=None):
    u = u or core.current_user()
    if not u:
        return ()
    return {"admin": ("ops", "bd"), "ops_admin": ("ops",), "central": ("ops",), "bd_admin": ("bd",)}.get(u["role"], ())


def need_access(view):
    def wrapper(*a, **kw):
        u = core.current_user()
        if u is None:
            return redirect(url_for("login", next=request.path))
        if not my_teams(u):
            abort(403)
        return view(*a, **kw)
    wrapper.__name__ = view.__name__
    return wrapper


def job_or_404(jid):
    j = core.get_db().execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
    if j is None or j["team"] not in my_teams():
        abort(404)
    return j


def cand_or_404(cid):
    c = core.get_db().execute("""SELECT c.*, j.title AS job_title, j.team, j.role, j.station_id, j.location
                                 FROM candidates c JOIN jobs j ON j.id=c.job_id WHERE c.id=?""", (cid,)).fetchone()
    if c is None or c["team"] not in my_teams():
        abort(404)
    return c


def event(cid, text):
    u = core.current_user()
    core.get_db().execute("INSERT INTO candidate_events (candidate_id, user_id, text, at) VALUES (?,?,?,?)",
                          (cid, u["id"] if u else None, text, core.now_str()))


def wa_link(phone, text):
    p = re.sub(r"\D", "", phone or "")
    if len(p) == 10:
        p = "91" + p
    return f"https://wa.me/{p}?text={quote(text)}" if p else None


def messages(c):
    """Ready-to-send WhatsApp messages for each step."""
    first = (c["name"] or "").split(" ")[0]
    when = core.nicedt(c["interview_at"]) if c["interview_at"] else "[date & time]"
    place = c["interview_place"] or "[place / video link]"
    return {
        "received": f"Namaste {first} 🙏 Thank you for applying for {c['job_title']} at Divyanubhuti. We have received your application and will get back to you soon.",
        "interview": f"Namaste {first} 🙏 You are invited for an interview for {c['job_title']} at Divyanubhuti on {when}, at {place}. Please reply to confirm.",
        "offer": f"Congratulations {first}! 🎉 We are happy to offer you the role of {c['job_title']} at Divyanubhuti. We will share the joining details shortly.",
        "rejected": f"Namaste {first}, thank you for your interest in {c['job_title']} at Divyanubhuti. We will not be moving ahead this time, and we wish you all the best.",
    }


# --------------------------------------------------------------------------
# public apply page
# --------------------------------------------------------------------------
def apply(token):
    db = core.get_db()
    job = db.execute("SELECT * FROM jobs WHERE token=?", (token,)).fetchone()
    if job is None or job["status"] != "open":
        return render_template("message.html", title="This job is not open",
                               text="Applications for this role are closed. Thank you for your interest."), 404
    if request.method == "POST":
        if request.form.get("website"):            # hidden field: only robots fill it
            return render_template("apply.html", job=job, done=True)
        ip = core.client_ip()
        hits = [t for t in _apply_hits.get(ip, []) if t > time.time() - 3600]
        if len(hits) >= 8:
            return render_template("apply.html", job=job, error="Too many applications from this connection. Try again later."), 429
        name = core.clean(request.form.get("name"), 100)
        phone = core.norm_phone(request.form.get("phone"))
        if not name or not phone or len(phone) < 10:
            return render_template("apply.html", job=job, error="Please enter your name and a 10-digit mobile number.", form=request.form), 400
        if db.execute("SELECT 1 FROM candidates WHERE job_id=? AND phone=?", (job["id"], phone)).fetchone():
            return render_template("apply.html", job=job, done=True, again=True)
        stored = original = None
        f = request.files.get("resume")
        if f and f.filename:
            try:
                stored, original, _s = core.operations.save_upload(f, FOLDER, RESUME_EXT, f"cv{job['id']}")
            except ValueError as e:
                return render_template("apply.html", job=job, error=str(e), form=request.form), 400
        _apply_hits[ip] = hits + [time.time()]
        cur = db.execute("""INSERT INTO candidates (job_id, name, phone, email, city, experience, note, resume, resume_name,
                            source, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                         (job["id"], name, phone, core.clean(request.form.get("email"), 150), core.clean(request.form.get("city"), 80),
                          core.clean(request.form.get("experience"), 300), core.clean(request.form.get("note"), 1500),
                          stored, original, "Apply link", core.now_str()))
        db.execute("INSERT INTO candidate_events (candidate_id, text, at) VALUES (?,?,?)",
                   (cur.lastrowid, "Applied through the job link", core.now_str()))
        db.commit()
        return render_template("apply.html", job=job, done=True)
    return render_template("apply.html", job=job)


# --------------------------------------------------------------------------
# manager pages
# --------------------------------------------------------------------------
def hiring_home():
    db = core.get_db()
    teams = my_teams()
    u = core.current_user()
    if request.method == "POST":
        team = request.form.get("team")
        role = request.form.get("role")
        if team not in teams or role not in JOB_ROLES[team]:
            abort(400)
        title = core.clean(request.form.get("title"), 120) or JOB_ROLES[team][role]
        db.execute("""INSERT INTO jobs (title, team, role, location, station_id, description, openings, token, created_by, created_at)
                      VALUES (?,?,?,?,?,?,?,?,?,?)""",
                   (title, team, role, core.clean(request.form.get("location"), 120), core.to_int(request.form.get("station_id")) or None,
                    core.clean(request.form.get("description"), 3000), max(1, core.to_int(request.form.get("openings")) or 1),
                    secrets.token_urlsafe(9), u["id"], core.now_str()))
        db.commit()
        core.audit("job_opened", title)
        flash("Job opened. Share its apply link: every application lands here automatically.", "ok")
        return redirect(url_for("hiring"))
    q = ",".join("?" * len(teams))
    jobs = db.execute(f"""SELECT j.*,
            (SELECT COUNT(*) FROM candidates c WHERE c.job_id=j.id) AS total,
            (SELECT COUNT(*) FROM candidates c WHERE c.job_id=j.id AND c.stage='applied') AS new,
            (SELECT COUNT(*) FROM candidates c WHERE c.job_id=j.id AND c.stage='interview') AS interviews,
            (SELECT COUNT(*) FROM candidates c WHERE c.job_id=j.id AND c.stage='hired') AS hired
         FROM jobs j WHERE j.team IN ({q}) ORDER BY j.status='open' DESC, j.id DESC""", teams).fetchall()
    upcoming = db.execute(f"""SELECT c.*, j.title AS job_title FROM candidates c JOIN jobs j ON j.id=c.job_id
                              WHERE j.team IN ({q}) AND c.stage='interview' AND c.interview_at >= ?
                              ORDER BY c.interview_at LIMIT 8""", (*teams, core.today_str())).fetchall()
    counts = {s: db.execute(f"""SELECT COUNT(*) FROM candidates c JOIN jobs j ON j.id=c.job_id
                                WHERE j.team IN ({q}) AND c.stage=?""", (*teams, s)).fetchone()[0] for s in STAGES}
    base = request.host_url.rstrip("/")
    stations = core.operations.stations() if "ops" in teams and core.operations.level(u) >= 4 else []
    return render_template("hiring.html", jobs=jobs, upcoming=upcoming, counts=counts, base=base, teams=teams,
                           JOB_ROLES=JOB_ROLES, STAGES=STAGES, stations=stations)


def job_page(jid):
    job = job_or_404(jid)
    db = core.get_db()
    if request.method == "POST":
        action = request.form.get("action")
        if action in ("close", "reopen"):
            db.execute("UPDATE jobs SET status=? WHERE id=?", ("closed" if action == "close" else "open", jid))
            flash("Job closed: the apply link stops taking applications." if action == "close" else "Job open again.", "ok")
        elif action == "add":
            name = core.clean(request.form.get("name"), 100)
            phone = core.norm_phone(request.form.get("phone"))
            if not name:
                flash("Enter the candidate's name.", "error")
            else:
                cur = db.execute("""INSERT INTO candidates (job_id, name, phone, email, city, experience, source, created_at)
                                    VALUES (?,?,?,?,?,?,?,?)""",
                                 (jid, name, phone, core.clean(request.form.get("email"), 150), core.clean(request.form.get("city"), 80),
                                  core.clean(request.form.get("experience"), 300), core.clean(request.form.get("source"), 60) or "Added by team",
                                  core.now_str()))
                event(cur.lastrowid, "Added by hand")
                flash(f"{name} added.", "ok")
        db.commit()
        return redirect(url_for("hiring_job", jid=jid))
    stage = request.args.get("stage", "")
    args = [jid]
    sql = "SELECT * FROM candidates WHERE job_id=?"
    if stage in STAGES:
        sql += " AND stage=?"
        args.append(stage)
    rows = db.execute(sql + " ORDER BY CASE stage WHEN 'interview' THEN 0 WHEN 'offer' THEN 1 WHEN 'applied' THEN 2 "
                            "WHEN 'screening' THEN 3 WHEN 'hired' THEN 4 ELSE 5 END, created_at DESC", args).fetchall()
    counts = {s: db.execute("SELECT COUNT(*) FROM candidates WHERE job_id=? AND stage=?", (jid, s)).fetchone()[0] for s in STAGES}
    link = request.host_url.rstrip("/") + url_for("job_apply", token=job["token"])
    return render_template("hiring_job.html", job=job, rows=rows, counts=counts, stage=stage, STAGES=STAGES,
                           JOB_ROLES=JOB_ROLES, link=link)


def candidate_page(cid):
    c = cand_or_404(cid)
    db = core.get_db()
    u = core.current_user()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "stage":
            st = request.form.get("stage")
            if st in STAGES and st != "hired":
                db.execute("UPDATE candidates SET stage=?, updated_at=? WHERE id=?", (st, core.now_str(), cid))
                event(cid, f"Moved to {STAGES[st]}")
        elif action == "interview":
            d, t = request.form.get("date") or "", request.form.get("time") or "11:00"
            try:
                at = datetime.strptime(f"{d} {t}", "%Y-%m-%d %H:%M").strftime("%Y-%m-%d %H:%M:%S")
            except ValueError:
                flash("Choose the interview date and time.", "error")
                return redirect(url_for("hiring_candidate", cid=cid))
            place = core.clean(request.form.get("place"), 300)
            db.execute("UPDATE candidates SET stage='interview', interview_at=?, interview_place=?, updated_at=? WHERE id=?",
                       (at, place, core.now_str(), cid))
            event(cid, f"Interview set for {core.nicedt(at)}" + (f" at {place}" if place else ""))
            flash("Interview saved. You get a reminder an hour before. Send the invite on WhatsApp below.", "ok")
        elif action == "note":
            text = core.clean(request.form.get("text"), 2000)
            rating = core.to_int(request.form.get("rating"))
            if rating in (1, 2, 3, 4, 5):
                db.execute("UPDATE candidates SET rating=? WHERE id=?", (rating, cid))
            if text or rating:
                event(cid, (f"Rated {rating}/5. " if rating in (1, 2, 3, 4, 5) else "") + (text or ""))
        elif action == "hire":
            return _hire(c)
        elif action == "delete" and u["role"] in ("admin", "ops_admin", "bd_admin"):
            if c["resume"]:
                try:
                    core.os.remove(core.os.path.join(core.DATA_DIR, FOLDER, core.os.path.basename(c["resume"])))
                except OSError:
                    pass
            db.execute("DELETE FROM candidates WHERE id=?", (cid,))
            db.commit()
            core.audit("candidate_deleted", c["name"])
            flash("Candidate deleted.", "ok")
            return redirect(url_for("hiring_job", jid=c["job_id"]))
        db.commit()
        return redirect(url_for("hiring_candidate", cid=cid))
    events = db.execute("""SELECT e.*, u.full_name FROM candidate_events e LEFT JOIN users u ON u.id=e.user_id
                           WHERE candidate_id=? ORDER BY e.id DESC""", (cid,)).fetchall()
    msgs = {k: wa_link(c["phone"], v) for k, v in messages(c).items()}
    stations = core.operations.stations() if c["role"] == "staff" else []
    suggested = re.sub(r"[^a-z0-9]", "", (c["name"] or "").split(" ")[0].lower())[:12] or "user"
    if core.get_db().execute("SELECT 1 FROM users WHERE lower(username)=?", (suggested,)).fetchone():
        suggested += (c["phone"] or "")[-3:] or str(cid)
    hired_user = db.execute("SELECT id, username, full_name, role FROM users WHERE id=?", (c["hired_user_id"],)).fetchone() \
        if c["hired_user_id"] else None
    return render_template("hiring_candidate.html", c=c, events=events, msgs=msgs, STAGES=STAGES, JOB_ROLES=JOB_ROLES,
                           stations=stations, suggested=suggested, hired_user=hired_user)


def _hire(c):
    """Mark as hired and create the CRM login with a temporary password (they choose their own at first sign-in)."""
    db = core.get_db()
    cid = c["id"]
    if c["hired_user_id"]:
        flash("A login was already created for this person.", "error")
        return redirect(url_for("hiring_candidate", cid=cid))
    role = c["role"]
    username = core.clean(request.form.get("username"), 40).lower()
    if not core.USERNAME_RE.match(username or ""):
        flash("Choose a login ID: 3+ letters or numbers, no spaces.", "error")
        return redirect(url_for("hiring_candidate", cid=cid))
    if db.execute("SELECT 1 FROM users WHERE lower(username)=?", (username,)).fetchone():
        flash(f"The login ID '{username}' is already taken.", "error")
        return redirect(url_for("hiring_candidate", cid=cid))
    station_id = None
    if role == "staff":
        station_id = core.to_int(request.form.get("station_id")) or c["station_id"]
        if not station_id:
            flash("Choose the station they will work at.", "error")
            return redirect(url_for("hiring_candidate", cid=cid))
    tmp = core.temp_password()
    cur = db.execute("""INSERT INTO users (username, full_name, password_hash, role, phone, station_id, default_password, created_at)
                        VALUES (?,?,?,?,?,?,1,?)""",
                     (username, c["name"], core.generate_password_hash(tmp), role, c["phone"], station_id, core.now_str()))
    db.execute("UPDATE candidates SET stage='hired', hired_user_id=?, updated_at=? WHERE id=?", (cur.lastrowid, core.now_str(), cid))
    event(cid, f"Hired · login “{username}” created")
    db.commit()
    core.audit("candidate_hired", f"{c['name']} → {username} ({role})")
    link_row = db.execute("SELECT token FROM team_links WHERE team=? AND active=1 ORDER BY id DESC LIMIT 1", (c["team"],)).fetchone()
    login_url = request.host_url.rstrip("/") + (url_for("team_link_open", token=link_row["token"]) if link_row
                                                 else url_for("login", team=c["team"]))
    welcome = (f"Welcome to Divyanubhuti, {c['name'].split(' ')[0]}! 🙏 Your CRM login is ready.\n"
               f"Open: {login_url}\nLogin ID: {username}\nTemporary password: {tmp}\n"
               f"You will choose your own password when you sign in.")
    extra = " They also need to upload their Aadhaar and signed agreement before the login unlocks." if role in ("staff", "franchise") else ""
    flash(f"Hired! Login “{username}” created with temporary password {tmp}.{extra}", "ok")
    return render_template("hiring_welcome.html", c=c, username=username, tmp=tmp, login_url=login_url,
                           wa=wa_link(c["phone"], welcome), welcome=welcome)


def resume_file(cid):
    c = cand_or_404(cid)
    if not c["resume"]:
        abort(404)
    return core.operations.serve(FOLDER, c["resume"], RESUME_EXT, c["resume_name"])


# --------------------------------------------------------------------------
# alerts
# --------------------------------------------------------------------------
def hiring_alerts(u, links, pop):
    teams = my_teams(u)
    if not teams:
        return
    db = core.get_db()
    q = ",".join("?" * len(teams))
    new = db.execute(f"""SELECT COUNT(*) FROM candidates c JOIN jobs j ON j.id=c.job_id
                         WHERE j.team IN ({q}) AND c.stage='applied'""", teams).fetchone()[0]
    if new:
        links.append(dict(label=f"{new} new job application(s)", sub="hiring", url=url_for("hiring"), hot=False))
    today_n = db.execute(f"""SELECT COUNT(*) FROM candidates c JOIN jobs j ON j.id=c.job_id WHERE j.team IN ({q})
                             AND c.stage='interview' AND c.interview_at >= ? AND c.interview_at < ?""",
                         (*teams, core.today_str(), core.add_days(1))).fetchone()[0]
    if today_n:
        links.insert(0, dict(label=f"{today_n} interview(s) today", sub="hiring", url=url_for("hiring"), hot=True))
    ns = core.now_str()
    soon = (core.now() + timedelta(minutes=60)).strftime("%Y-%m-%d %H:%M:%S")
    for c in db.execute(f"""SELECT c.id, c.name, c.interview_at, c.interview_place, j.title FROM candidates c JOIN jobs j ON j.id=c.job_id
                            WHERE j.team IN ({q}) AND c.stage='interview' AND c.interview_at BETWEEN ? AND ? LIMIT 3""",
                        (*teams, ns, soon)):
        pop.append(dict(key=f"iv{c['id']}-{c['interview_at']}", title=f"🧑‍💼 Interview at {c['interview_at'][11:16]}",
                        body=f"{c['name']} · {c['title']}" + (f" · {c['interview_place']}" if c["interview_place"] else ""),
                        url=url_for("hiring_candidate", cid=c["id"])))


def register(app_module):
    global core
    core = app_module
    core.os.makedirs(core.os.path.join(core.DATA_DIR, FOLDER), exist_ok=True)
    with core.app.app_context():
        db = core.get_db()
        db.executescript(SCHEMA)
        db.commit()
    add = core.app.add_url_rule
    add("/hiring", "hiring", core.login_required(need_access(hiring_home)), methods=["GET", "POST"])
    add("/hiring/jobs/<int:jid>", "hiring_job", core.login_required(need_access(job_page)), methods=["GET", "POST"])
    add("/hiring/candidates/<int:cid>", "hiring_candidate", core.login_required(need_access(candidate_page)), methods=["GET", "POST"])
    add("/hiring/candidates/<int:cid>/resume", "hiring_resume", core.login_required(need_access(resume_file)))
    add("/apply/<token>", "job_apply", apply, methods=["GET", "POST"])
    core.ALWAYS_OPEN.add("job_apply")
    for ep in ("hiring", "hiring_job", "hiring_candidate", "hiring_resume", "job_apply"):
        core.operations.CORE_OPEN.add(ep)
    core.operations.EXTRA_ALERTS.append(hiring_alerts)
    core.AUDIT_LABELS.update({"job_opened": "Opened a job", "candidate_hired": "Hired a candidate (login created)",
                              "candidate_deleted": "Deleted a candidate"})
