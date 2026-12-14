"""Storage: how much space is used / left, what uses it, and safe clean-up actions.

Super Admin sees and cleans everything. The Business Dev. Admin cleans call recordings, meeting photos and
temporary import files; the Operations Admin cleans old KYC copies, payment proofs and ticket photos.
Clean-up never deletes leads, calls, payments or people: only old files. Transcripts and records stay.
"""
import os
import shutil
import time
from datetime import timedelta

from flask import abort, flash, redirect, render_template, request, url_for

core = None
DAY_CHOICES = (30, 60, 90, 180, 365)
AREA_OF = {"admin": ("bd", "ops", "admin"), "bd_admin": ("bd",), "ops_admin": ("ops",)}


def _p(*parts):
    return os.path.join(core.DATA_DIR, *parts)


def folder_size(path):
    total = 0
    for root, _d, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def file_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


# key, label, folder (under the data folder), area, what it is
CATEGORIES = [
    ("db", "Database", None, "admin", "Leads, calls, transcripts, payments, logins: everything typed in"),
    ("recordings", "Call recordings", "recordings", "bd", "Audio of every recorded call"),
    ("meetings", "Field meeting photos", "meetings", "bd", "Photos taken by Category 3 at meetings"),
    ("sop", "SOP & training files", "sop", "bd", "Calling SOP PDFs and videos"),
    ("imports", "Lead import files", "imports", "bd", "Excel / CSV / PDF lists being imported"),
    ("opp_files", "Opportunity files", "opp_files", "bd", "Tender documents, proposals, drawings"),
    ("hiring", "Hiring resumes", "hiring", "admin", "Resumes sent with job applications"),
    ("ops_docs", "KYC & agreements", "ops_docs", "ops", "Aadhaar, PAN, signed agreements"),
    ("ops_payments", "Payment proofs", "ops_payments", "ops", "UPI / bank screenshots sent with payments"),
    ("ops_tickets", "Ticket photos", "ops_tickets", "ops", "Photos attached to station tickets"),
    ("ops_guides", "Operations guides", "ops_guides", "ops", "Guide PDFs and videos for stations"),
    ("ops_templates", "Agreement templates", "ops_templates", "ops", "Standard templates to download"),
    ("backups", "Backups", "backups", "admin", "Automatic and manual copies of the database"),
    ("logs", "Log files", "logs", "admin", "Server logs"),
]


def disk_info():
    """Total / used / free for the disk the data lives on. CRM_STORAGE_GB caps the total (e.g. a 5 GB plan)."""
    try:
        du = shutil.disk_usage(core.DATA_DIR)
        total, free = du.total, du.free
    except OSError:
        total, free = 0, 0
    data_used = folder_size(core.DATA_DIR)
    cap = float(os.environ.get("CRM_STORAGE_GB", "0") or 0)
    if cap > 0:
        total = int(cap * 1024 ** 3)
        free = max(total - data_used, 0)
    return dict(total=total, free=free, used=max(total - free, 0), crm=data_used)


def growth_per_day():
    """Bytes added per day over the last 30 days (new files, excluding backups), for the 'how long left' estimate."""
    since = time.time() - 30 * 86400
    added = 0
    for root, _d, files in os.walk(core.DATA_DIR):
        if os.path.abspath(root).startswith(os.path.abspath(_p("backups"))):
            continue
        for f in files:
            try:
                st = os.stat(os.path.join(root, f))
            except OSError:
                continue
            if st.st_mtime >= since:
                added += st.st_size
    return added / 30.0


# --------------------------------------------------------------------------
# clean-up actions: each returns (rows, files, bytes) and, when apply=True, deletes
# --------------------------------------------------------------------------
def _cut(days):
    return (core.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


def _remove(paths, apply):
    n = size = 0
    for p in paths:
        if os.path.isfile(p):
            n += 1
            size += file_size(p)
            if apply:
                try:
                    os.remove(p)
                except OSError:
                    pass
    return n, size


def act_recordings(days, apply=False):
    db = core.get_db()
    rows = db.execute("SELECT id, recording FROM calls WHERE recording IS NOT NULL AND recording<>'' AND created_at < ?",
                      (_cut(days),)).fetchall()
    base = os.path.normpath(core.REC_DIR)
    paths = [os.path.normpath(os.path.join(base, r["recording"])) for r in rows]
    n, size = _remove([p for p in paths if p.startswith(base + os.sep)], apply)
    if apply and rows:
        db.executemany("UPDATE calls SET recording=NULL WHERE id=?", [(r["id"],) for r in rows])
        db.commit()
    return len(rows), n, size


def act_meeting_photos(days, apply=False):
    db = core.get_db()
    rows = db.execute("""SELECT id, photo FROM field_meetings WHERE photo IS NOT NULL AND photo<>''
                         AND COALESCE(done_at, scheduled_at) < ?""", (_cut(days),)).fetchall()
    n, size = _remove([os.path.join(_p("meetings"), os.path.basename(r["photo"])) for r in rows], apply)
    if apply and rows:
        db.executemany("UPDATE field_meetings SET photo=NULL WHERE id=?", [(r["id"],) for r in rows])
        db.commit()
    return len(rows), n, size


def act_imports(days, apply=False):
    cut = time.time() - days * 86400
    folder = _p("imports")
    paths = [os.path.join(folder, f) for f in (os.listdir(folder) if os.path.isdir(folder) else [])
             if os.path.getmtime(os.path.join(folder, f)) < cut]
    n, size = _remove(paths, apply)
    return n, n, size


def act_kyc_old_copies(days, apply=False):
    """Rejected documents and older copies that a newer upload of the same type has replaced."""
    db = core.get_db()
    rows = db.execute("""SELECT d.id, d.stored FROM ops_documents d
                         WHERE d.uploaded_at < ? AND (d.status='rejected' OR EXISTS (
                           SELECT 1 FROM ops_documents n WHERE n.user_id=d.user_id AND n.doc_type=d.doc_type
                             AND n.id>d.id AND n.status<>'rejected'))""", (_cut(days),)).fetchall()
    n, size = _remove([os.path.join(_p("ops_docs"), os.path.basename(r["stored"])) for r in rows], apply)
    if apply and rows:
        db.executemany("DELETE FROM ops_documents WHERE id=?", [(r["id"],) for r in rows])
        db.commit()
    return len(rows), n, size


def act_payment_proofs(days, apply=False):
    db = core.get_db()
    rows = db.execute("""SELECT id, proof FROM ops_payments WHERE proof IS NOT NULL AND proof<>'' AND status='approved'
                         AND COALESCE(reviewed_at, submitted_at) < ?""", (_cut(days),)).fetchall()
    n, size = _remove([os.path.join(_p("ops_payments"), os.path.basename(r["proof"])) for r in rows], apply)
    if apply and rows:
        db.executemany("UPDATE ops_payments SET proof=NULL WHERE id=?", [(r["id"],) for r in rows])
        db.commit()
    return len(rows), n, size


def act_ticket_photos(days, apply=False):
    db = core.get_db()
    rows = db.execute("""SELECT id, photo FROM ops_tickets WHERE photo IS NOT NULL AND photo<>''
                         AND status IN ('resolved','closed') AND COALESCE(resolved_at, updated_at, raised_at) < ?""",
                      (_cut(days),)).fetchall()
    n, size = _remove([os.path.join(_p("ops_tickets"), os.path.basename(r["photo"])) for r in rows], apply)
    if apply and rows:
        db.executemany("UPDATE ops_tickets SET photo=NULL WHERE id=?", [(r["id"],) for r in rows])
        db.commit()
    return len(rows), n, size


def act_backups(keep, apply=False):
    items = core.ops.list_backups(core.BACKUP_DIR)[keep:]
    paths = [os.path.join(core.BACKUP_DIR, b["name"]) for b in items]
    full = os.path.join(core.BACKUP_DIR, "full-backup-latest.zip")
    paths.append(full)
    n, size = _remove(paths, apply)
    return n, n, size


def act_logs(days, apply=False):
    cut = time.time() - days * 86400
    folder = _p("logs")
    paths = []
    for f in (os.listdir(folder) if os.path.isdir(folder) else []):
        p = os.path.join(folder, f)
        if os.path.getmtime(p) < cut and not f.endswith(".log"):      # keep the file being written now
            paths.append(p)
    n, size = _remove(paths, apply)
    return n, n, size


# key: (area, title, explanation, function, choices, choice label, default)
ACTIONS = {
    "recordings": ("bd", "🎙 Old call recordings", "Deletes the audio only. The call, its result and its transcript stay.",
                   act_recordings, DAY_CHOICES, "older than {} days", 180),
    "meeting_photos": ("bd", "📷 Old field meeting photos", "Deletes the photo only. The meeting result and GPS check-in stay.",
                       act_meeting_photos, DAY_CHOICES, "older than {} days", 180),
    "imports": ("bd", "📥 Lead import files", "Uploaded lists already imported (or abandoned). The leads stay.",
                act_imports, (1, 7, 30), "older than {} days", 7),
    "kyc": ("ops", "🪪 Replaced & rejected KYC copies", "Only rejected documents and older copies replaced by a newer upload. "
                                                      "The current document of every person is never touched.",
            act_kyc_old_copies, DAY_CHOICES, "uploaded more than {} days ago", 90),
    "payment_proofs": ("ops", "🧾 Proofs of approved payments", "Deletes the screenshot only. The payment, amount and approval stay.",
                       act_payment_proofs, DAY_CHOICES, "approved more than {} days ago", 365),
    "ticket_photos": ("ops", "🛠 Photos on closed tickets", "Deletes the photo only. The ticket and its history stay.",
                      act_ticket_photos, DAY_CHOICES, "closed more than {} days ago", 180),
    "backups": ("admin", "💾 Older backups", "Keeps only the newest copies (and removes the last full-backup zip). "
                                            "Download a copy first if you need it.",
                act_backups, (3, 7, 14), "keep the newest {}", 7),
    "logs": ("admin", "📜 Old log files", "Server log files that have been rotated out.",
             act_logs, (30, 90), "older than {} days", 30),
}


def human(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def storage_page():
    u = core.current_user()
    areas = AREA_OF.get(u["role"]) if u else None
    if not areas:
        abort(403)
    if request.method == "POST":
        key = request.form.get("action")
        spec = ACTIONS.get(key)
        if not spec or spec[0] not in areas:
            abort(403)
        area, title, _expl, fn, choices, _lbl, _d = spec
        val = core.to_int(request.form.get("value"))
        if val not in choices:
            abort(400)
        if request.form.get("confirm") != "yes":
            flash("Tick the box to confirm before deleting.", "error")
            return redirect(url_for("storage"))
        rows, n, size = fn(val, apply=True)
        core.audit("storage_cleanup", f"{title.split(' ', 1)[1]}: {n} files, {human(size)} ({_lbl.format(val)})")
        flash(f"Deleted {n} file(s) and freed {human(size)}." if n else "Nothing to delete for that choice.", "ok")
        return redirect(url_for("storage"))

    disk = disk_info()
    cats = []
    for key, label, folder, area, what in CATEGORIES:
        if area not in areas and not (area == "admin" and "admin" in areas):
            continue
        if key == "db":
            size = sum(file_size(core.DB_PATH + s) for s in ("", "-wal", "-shm"))
        else:
            size = folder_size(_p(folder))
        cats.append(dict(key=key, label=label, area=area, what=what, size=size))
    shown_total = sum(c["size"] for c in cats) or 1
    for c in cats:
        c["pct"] = round(100 * c["size"] / shown_total, 1)
    cats.sort(key=lambda c: -c["size"])
    per_day = growth_per_day()
    days_left = int(disk["free"] / per_day) if per_day > 0 else None
    actions = []
    for key, (area, title, expl, fn, choices, lbl, default) in ACTIONS.items():
        if area not in areas:
            continue
        opts = []
        for v in choices:
            rows, n, size = fn(v)
            opts.append(dict(value=v, label=lbl.format(v), files=n, size=size, human=human(size)))
        actions.append(dict(key=key, title=title, expl=expl, opts=opts, default=default, area=area))
    return render_template("storage.html", disk=disk, cats=cats, per_day=per_day, days_left=days_left,
                           actions=actions, human=human, areas=areas,
                           pct_used=round(100 * disk["used"] / disk["total"], 1) if disk["total"] else 0)


def register(app_module):
    global core
    core = app_module
    core.app.add_url_rule("/admin/storage", "storage", core.login_required(storage_page), methods=["GET", "POST"])
    core.operations.CORE_OPEN.add("storage")         # the Operations Admin reaches it from Operations
    core.AUDIT_LABELS["storage_cleanup"] = "Deleted old files (storage clean-up)"
