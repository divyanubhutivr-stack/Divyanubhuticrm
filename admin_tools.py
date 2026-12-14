"""Super Admin tools: a personal task list, and department sign-in links.

Department links: the Super Admin creates a private link per team (Operations / Business development).
Opening it remembers the team on that phone or laptop, so the sign-in page shows only that team: no team
chooser, no way to switch. A link never logs anyone in by itself; the password is still needed.
Optional "links only" mode hides the public team chooser (the Super Admin sign-in always stays reachable).
"""
import secrets
from datetime import datetime, timedelta

from flask import abort, flash, redirect, render_template, request, url_for

core = None
LINK_COOKIE = "crm_team_link"
PRIORITIES = {"high": "High", "normal": "Normal", "low": "Low"}
AREAS = {"general": "General", "bd": "Business development", "ops": "Operations", "admin": "Admin / setup"}
STATUSES = {"todo": "To do", "doing": "In progress", "done": "Done"}
KINDS = {"task": "Task", "meeting": "Meeting", "call": "Call", "reminder": "Reminder"}
KIND_ICONS = {"task": "✓", "meeting": "👥", "call": "📞", "reminder": "⏰"}
LINK_TEAMS = ("ops", "bd")

SCHEMA = """
CREATE TABLE IF NOT EXISTS admin_tasks (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title      TEXT NOT NULL,
    notes      TEXT,
    due_at     TEXT,
    priority   TEXT NOT NULL DEFAULT 'normal',
    area       TEXT NOT NULL DEFAULT 'general',
    status     TEXT NOT NULL DEFAULT 'todo',
    created_at TEXT NOT NULL,
    updated_at TEXT,
    done_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_admin_tasks ON admin_tasks(owner_id, status, due_at);
CREATE TABLE IF NOT EXISTS team_links (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    token      TEXT NOT NULL UNIQUE,
    team       TEXT NOT NULL,
    label      TEXT,
    active     INTEGER NOT NULL DEFAULT 1,
    opens      INTEGER NOT NULL DEFAULT 0,
    last_open  TEXT,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS app_settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def get_setting(key, default=""):
    row = core.get_db().execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row and row["value"] is not None else default


def put_setting(key, value):
    core.get_db().execute("INSERT INTO app_settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                          (key, value))


def links_only():
    return get_setting("login_links_only") == "1"


# --------------------------------------------------------------------------
# department links: used by the login page
# --------------------------------------------------------------------------
def link_team():
    """The team this browser is locked to by a department link (None if no valid link)."""
    tok = request.cookies.get(LINK_COOKIE)
    if not tok:
        return None
    row = core.get_db().execute("SELECT team FROM team_links WHERE token=? AND active=1", (tok,)).fetchone()
    return row["team"] if row and row["team"] in core.TEAMS else None


def open_link(token):
    db = core.get_db()
    row = db.execute("SELECT * FROM team_links WHERE token=?", (token,)).fetchone()
    if row is None or not row["active"]:
        return render_template("message.html", title="This link is not active",
                               text="Ask your admin for a new sign-in link."), 404
    db.execute("UPDATE team_links SET opens=opens+1, last_open=? WHERE id=?", (core.now_str(), row["id"]))
    db.commit()
    resp = redirect(url_for("login", team=row["team"]))
    resp.set_cookie(LINK_COOKIE, token, max_age=400 * 86400, httponly=True, samesite="Lax", secure=core.IS_HTTPS)
    return resp


def links_page():
    db = core.get_db()
    me = core.current_user()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "create":
            team = request.form.get("team")
            if team not in LINK_TEAMS:
                abort(400)
            label = core.clean(request.form.get("label"), 80) or core.TEAMS[team]["title"]
            db.execute("INSERT INTO team_links (token, team, label, created_by, created_at) VALUES (?,?,?,?,?)",
                       (secrets.token_urlsafe(12), team, label, me["id"], core.now_str()))
            core.audit("team_link_created", f"{core.TEAMS[team]['title']}: {label}")
            flash("Link created. Copy it and send it to that team.", "ok")
        elif action in ("disable", "enable", "delete"):
            lid = core.to_int(request.form.get("lid"))
            row = db.execute("SELECT * FROM team_links WHERE id=?", (lid,)).fetchone()
            if row:
                if action == "delete":
                    db.execute("DELETE FROM team_links WHERE id=?", (lid,))
                else:
                    db.execute("UPDATE team_links SET active=? WHERE id=?", (1 if action == "enable" else 0, lid))
                core.audit("team_link_" + action, row["label"] or row["team"])
                flash({"disable": "Link switched off: it stops working at once.", "enable": "Link switched on again.",
                       "delete": "Link deleted."}[action], "ok")
        elif action == "mode":
            on = request.form.get("links_only") == "1"
            put_setting("login_links_only", "1" if on else "0")
            core.audit("login_mode", "department links only" if on else "open team chooser")
            flash("Front page now shows only the Super Admin sign-in; teams use their links." if on
                  else "Front page shows all three teams again.", "ok")
        db.commit()
        return redirect(url_for("team_links"))
    rows = db.execute("SELECT * FROM team_links ORDER BY active DESC, team, id DESC").fetchall()
    base = request.host_url.rstrip("/")
    links = [dict(r=r, url=base + url_for("team_link_open", token=r["token"])) for r in rows]
    return render_template("team_links.html", links=links, links_only=links_only(), LINK_TEAMS=LINK_TEAMS)


# --------------------------------------------------------------------------
# tasks
# --------------------------------------------------------------------------
def _due(form):
    d, t = (form.get("due_date") or "").strip(), (form.get("due_time") or "").strip()
    if not d:
        return None
    try:
        return datetime.strptime(f"{d} {t or '18:00'}", "%Y-%m-%d %H:%M").strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _task_or_404(tid):
    row = core.get_db().execute("SELECT * FROM admin_tasks WHERE id=? AND owner_id=?",
                                (tid, core.current_user()["id"])).fetchone()
    if row is None:
        abort(404)
    return row


def tasks_page():
    db = core.get_db()
    me = core.current_user()
    if request.method == "POST":
        title = core.clean(request.form.get("title"), 200)
        if not title:
            flash("Write what needs to be done.", "error")
        else:
            pr = request.form.get("priority") if request.form.get("priority") in PRIORITIES else "normal"
            area = request.form.get("area") if request.form.get("area") in AREAS else "general"
            kind = request.form.get("kind") if request.form.get("kind") in KINDS else "task"
            db.execute("""INSERT INTO admin_tasks (owner_id, title, notes, due_at, priority, area, kind, with_whom, place, created_at)
                          VALUES (?,?,?,?,?,?,?,?,?,?)""",
                       (me["id"], title, core.clean(request.form.get("notes"), 2000), _due(request.form), pr, area, kind,
                        core.clean(request.form.get("with_whom"), 200), core.clean(request.form.get("place"), 300),
                        core.now_str()))
            db.commit()
            flash("Task added.", "ok")
        return redirect(url_for("admin_tasks", view=request.args.get("view", "open")))
    view = request.args.get("view", "open")
    area = request.args.get("area", "")
    ns, today, tomorrow = core.now_str(), core.today_str(), core.add_days(1)
    where, args = ["owner_id=?"], [me["id"]]
    if view == "done":
        where.append("status='done'")
    elif view == "today":
        where.append("status<>'done' AND due_at IS NOT NULL AND due_at < ?"); args.append(tomorrow)
    elif view == "meetings":
        where.append("kind IN ('meeting','call') AND status<>'done'")
    elif view == "all":
        pass
    else:
        where.append("status<>'done'")
    if area in AREAS:
        where.append("area=?"); args.append(area)
    order = "done_at DESC" if view == "done" else \
        "CASE WHEN due_at IS NULL THEN 1 ELSE 0 END, due_at, CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END, id DESC"
    rows = db.execute(f"SELECT * FROM admin_tasks WHERE {' AND '.join(where)} ORDER BY {order} LIMIT 300", args).fetchall()
    one = lambda sql, *a: db.execute(sql, (me["id"], *a)).fetchone()[0]
    k = dict(open=one("SELECT COUNT(*) FROM admin_tasks WHERE owner_id=? AND status<>'done'"),
             overdue=one("SELECT COUNT(*) FROM admin_tasks WHERE owner_id=? AND status<>'done' AND due_at < ?", ns),
             today=one("SELECT COUNT(*) FROM admin_tasks WHERE owner_id=? AND status<>'done' AND due_at >= ? AND due_at < ?",
                       today, tomorrow),
             done_week=one("SELECT COUNT(*) FROM admin_tasks WHERE owner_id=? AND status='done' AND done_at >= ?",
                           core.add_days(-6)))
    edit = None
    if request.args.get("edit"):
        edit = _task_or_404(core.to_int(request.args.get("edit")))
    return render_template("admin_tasks.html", rows=rows, k=k, view=view, area=area, now_s=ns, today=today,
                           tomorrow=tomorrow, edit=edit, PRIORITIES=PRIORITIES, AREAS=AREAS, STATUSES=STATUSES,
                           KINDS=KINDS, KIND_ICONS=KIND_ICONS)


def task_update(tid):
    t = _task_or_404(tid)
    db = core.get_db()
    action = request.form.get("action")
    back = url_for("admin_tasks", view=request.form.get("view") or "open")
    if action in STATUSES:
        db.execute("UPDATE admin_tasks SET status=?, updated_at=?, done_at=? WHERE id=?",
                   (action, core.now_str(), core.now_str() if action == "done" else None, tid))
        if action == "done":
            flash("Done ✓", "ok")
    elif action == "save":
        title = core.clean(request.form.get("title"), 200) or t["title"]
        pr = request.form.get("priority") if request.form.get("priority") in PRIORITIES else t["priority"]
        area = request.form.get("area") if request.form.get("area") in AREAS else t["area"]
        kind = request.form.get("kind") if request.form.get("kind") in KINDS else t["kind"]
        db.execute("""UPDATE admin_tasks SET title=?, notes=?, due_at=?, priority=?, area=?, kind=?, with_whom=?, place=?,
                      updated_at=? WHERE id=?""",
                   (title, core.clean(request.form.get("notes"), 2000), _due(request.form), pr, area, kind,
                    core.clean(request.form.get("with_whom"), 200), core.clean(request.form.get("place"), 300), core.now_str(), tid))
        flash("Task saved.", "ok")
    elif action == "snooze":
        base = datetime.strptime(max(t["due_at"] or core.now_str(), core.now_str()), "%Y-%m-%d %H:%M:%S")
        db.execute("UPDATE admin_tasks SET due_at=?, updated_at=? WHERE id=?",
                   ((base + timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S"), core.now_str(), tid))
        flash("Moved to tomorrow.", "ok")
    elif action == "delete":
        db.execute("DELETE FROM admin_tasks WHERE id=?", (tid,))
        flash("Task deleted.", "ok")
    else:
        abort(400)
    db.commit()
    return redirect(back)


def task_alerts(u, links, pop):
    """Bell: overdue / due-today tasks; pop-up 30 minutes before a task is due."""
    if u["role"] != "admin":
        return
    db = core.get_db()
    ns = core.now_str()
    n = db.execute("SELECT COUNT(*) FROM admin_tasks WHERE owner_id=? AND status<>'done' AND due_at < ?",
                   (u["id"], core.add_days(1))).fetchone()[0]
    if n:
        late = db.execute("SELECT COUNT(*) FROM admin_tasks WHERE owner_id=? AND status<>'done' AND due_at < ?",
                          (u["id"], ns)).fetchone()[0]
        links.insert(0, dict(label=f"{n} task(s) due today" + (f" · {late} overdue" if late else ""), sub="my tasks",
                             url=url_for("admin_tasks", view="today"), hot=bool(late)))
    soon = (core.now() + timedelta(minutes=60)).strftime("%Y-%m-%d %H:%M:%S")
    half = (core.now() + timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M:%S")
    for t in db.execute("""SELECT id, title, due_at, kind, with_whom, place FROM admin_tasks WHERE owner_id=? AND status<>'done'
                           AND due_at BETWEEN ? AND ? ORDER BY due_at LIMIT 4""", (u["id"], ns, soon)):
        meet = t["kind"] in ("meeting", "call")
        if not meet and t["due_at"] > half:
            continue           # plain tasks: 30 minutes ahead; meetings and calls: an hour ahead
        what = {"meeting": "👥 Meeting", "call": "📞 Call"}.get(t["kind"], "⏰ Task due")
        body = t["title"] + (f" · with {t['with_whom']}" if t["with_whom"] else "") + (f" · {t['place']}" if t["place"] else "")
        pop.append(dict(key=f"task{t['id']}-{t['due_at']}", title=f"{what} at {t['due_at'][11:16]}", body=body,
                        url=url_for("admin_tasks", view="meetings" if meet else "today")))
    mt = db.execute("""SELECT COUNT(*) FROM admin_tasks WHERE owner_id=? AND status<>'done' AND kind IN ('meeting','call')
                       AND due_at >= ? AND due_at < ?""", (u["id"], core.today_str(), core.add_days(1))).fetchone()[0]
    if mt:
        links.insert(0, dict(label=f"{mt} meeting(s) / call(s) today", sub="my schedule",
                             url=url_for("admin_tasks", view="meetings"), hot=True))


def task_summary(uid):
    db = core.get_db()
    ns = core.now_str()
    one = lambda sql, *a: db.execute(sql, (uid, *a)).fetchone()[0]
    return dict(open=one("SELECT COUNT(*) FROM admin_tasks WHERE owner_id=? AND status<>'done'"),
                overdue=one("SELECT COUNT(*) FROM admin_tasks WHERE owner_id=? AND status<>'done' AND due_at < ?", ns),
                next=db.execute("""SELECT * FROM admin_tasks WHERE owner_id=? AND status<>'done'
                                   ORDER BY CASE WHEN due_at IS NULL THEN 1 ELSE 0 END, due_at,
                                   CASE priority WHEN 'high' THEN 0 ELSE 1 END LIMIT 4""", (uid,)).fetchall())


def register(app_module):
    global core
    core = app_module
    with core.app.app_context():
        db = core.get_db()
        db.executescript(SCHEMA)
        cols = {r[1] for r in db.execute("PRAGMA table_info(admin_tasks)")}
        for c, ddl in (("kind", "TEXT NOT NULL DEFAULT 'task'"), ("with_whom", "TEXT"), ("place", "TEXT")):
            if c not in cols:
                db.execute(f"ALTER TABLE admin_tasks ADD COLUMN {c} {ddl}")
        db.commit()
    sa = core.super_admin_required
    core.app.add_url_rule("/admin/tasks", "admin_tasks", sa(tasks_page), methods=["GET", "POST"])
    core.app.add_url_rule("/admin/tasks/<int:tid>", "admin_task_update", sa(task_update), methods=["POST"])
    core.app.add_url_rule("/admin/links", "team_links", sa(links_page), methods=["GET", "POST"])
    core.app.add_url_rule("/t/<token>", "team_link_open", open_link)
    core.ALWAYS_OPEN.add("team_link_open")
    core.operations.CORE_OPEN.add("team_link_open")
    core.operations.EXTRA_ALERTS.append(task_alerts)
    core.app.context_processor(lambda: dict(task_summary=task_summary, AREAS=AREAS, PRIORITIES=PRIORITIES))
    core.AUDIT_LABELS.update({"team_link_created": "Created a department sign-in link",
                              "team_link_disable": "Switched off a department link",
                              "team_link_enable": "Switched on a department link",
                              "team_link_delete": "Deleted a department link",
                              "login_mode": "Changed how teams sign in"})
