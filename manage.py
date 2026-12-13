"""
Server commands for the Divyanubhuti CRM.

    python manage.py check                      # is this server set up safely?
    python manage.py create-admin               # add another Admin login
    python manage.py reset-password <login-id>  # forgot a password (incl. the Admin's)
    python manage.py unlock                     # clear "too many wrong tries" blocks
    python manage.py backup [--full]            # database backup (--full: zip with all uploaded files)
    python manage.py cleanup-recordings --days 365   # delete call recordings older than N days
    python manage.py release                    # make divya-crm.zip to upload to the server (no data, no demo)

Run it in the same folder and with the same settings (CRM_DATA_DIR etc.) as the web app.
In Docker:  docker compose exec crm python manage.py <command>
"""
import getpass
import os
import sys
import time
from datetime import timedelta

os.environ.setdefault("CRM_BACKUP_HOURS", "0")   # no automatic backup thread from this script


def _app():
    import app as crm
    return crm


def ask_password(crm, username):
    while True:
        pw = getpass.getpass("New password: ")
        problem = crm.password_problem(pw, username)
        if problem:
            print("  " + problem)
            continue
        if pw != getpass.getpass("Same password again: "):
            print("  The two passwords are different.")
            continue
        return pw


def cmd_create_admin(args):
    crm = _app()
    with crm.app.app_context():
        db = crm.get_db()
        username = args[0] if args else input("Login ID for the new Admin: ").strip()
        if not crm.USERNAME_RE.match(username):
            sys.exit("Login ID: 3-40 letters, numbers, dot, dash or underscore.")
        if db.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
            sys.exit(f"'{username}' already exists. Use reset-password instead.")
        name = input("Full name: ").strip() or username
        pw = ask_password(crm, username)
        db.execute("INSERT INTO users (username, full_name, password_hash, role, created_at) VALUES (?,?,?,?,?)",
                   (username, name, crm.generate_password_hash(pw), "admin", crm.now_str()))
        db.commit()
        try:
            os.remove(crm.SETUP_CODE_PATH)
        except OSError:
            pass
        print(f"Admin '{username}' created.")


def cmd_reset_password(args):
    crm = _app()
    if not args:
        sys.exit("Usage: python manage.py reset-password <login-id>")
    with crm.app.app_context():
        db = crm.get_db()
        user = db.execute("SELECT * FROM users WHERE username=?", (args[0],)).fetchone()
        if not user:
            sys.exit(f"No login called '{args[0]}'.")
        pw = ask_password(crm, user["username"])
        db.execute("UPDATE users SET password_hash=?, active=1, default_password=0, "
                   "session_version=session_version+1 WHERE id=?", (crm.generate_password_hash(pw), user["id"]))
        db.execute("DELETE FROM login_attempts WHERE username=?", (user["username"].lower(),))
        db.execute("INSERT INTO audit_log (at, username, ip, action, detail) VALUES (?,?,?,?,?)",
                   (crm.now_str(), user["username"], "server", "user_updated", "password reset from the server"))
        db.commit()
        print(f"Password for '{user['username']}' changed; their old sessions are logged out.")


def cmd_unlock(_args):
    crm = _app()
    with crm.app.app_context():
        n = crm.get_db().execute("DELETE FROM login_attempts").rowcount
        crm.get_db().commit()
        print(f"Cleared {n} failed-login records.")


def cmd_backup(args):
    crm = _app()
    import ops
    if "--full" in args:
        out = os.path.join(crm.BACKUP_DIR, f"full-{time.strftime('%Y%m%d-%H%M%S')}.zip")
        ops.full_backup_zip(crm.DB_PATH, crm.DATA_DIR, out)
        print("Full backup:", out)
    else:
        path = ops.backup_db(crm.DB_PATH, crm.BACKUP_DIR, "manual")
        ops.prune_backups(crm.BACKUP_DIR, crm.BACKUP_KEEP)
        print("Database backup:", path)


def cmd_cleanup_recordings(args):
    crm = _app()
    if "--days" not in args:
        sys.exit("Usage: python manage.py cleanup-recordings --days 365")
    days = int(args[args.index("--days") + 1])
    with crm.app.app_context():
        db = crm.get_db()
        cutoff = crm.fmt(crm.now() - timedelta(days=days))
        rows = db.execute("SELECT id, recording FROM calls WHERE recording IS NOT NULL AND created_at < ?",
                          (cutoff,)).fetchall()
        for r in rows:
            try:
                os.remove(os.path.join(crm.REC_DIR, r["recording"]))
            except OSError:
                pass
            db.execute("UPDATE calls SET recording=NULL WHERE id=?", (r["id"],))
        db.commit()
        print(f"Removed {len(rows)} recordings older than {days} days (call notes and transcripts are kept).")


def cmd_check(_args):
    crm = _app()
    problems, ok, info = [], [], []
    # the web app is started through wsgi.py, which switches these on; this console may not have them set
    via_wsgi = "  (set automatically by wsgi.py for the website)"
    if crm.IS_HTTPS:
        ok.append("CRM_HTTPS=1 (secure cookies + HSTS)")
    else:
        info.append("CRM_HTTPS=1 (secure cookies + HSTS)" + via_wsgi)
    (ok if os.environ.get("CRM_SECRET_KEY") or os.path.exists(os.path.join(crm.DATA_DIR, "secret.key"))
     else problems).append("secret key present")
    (ok if not crm._env_flag("CRM_DEBUG") else problems).append("debug mode off")
    (problems if crm._env_flag("CRM_DEMO") else ok).append(
        "CRM_DEMO is on: anyone can log in without a password - remove it" if crm._env_flag("CRM_DEMO")
        else "demo mode off (passwords required)")
    (ok if int(os.environ.get("CRM_PROXY_COUNT", "0") or 0) else info).append(
        "CRM_PROXY_COUNT set (real visitor IPs for login blocking)" + via_wsgi)
    with crm.app.app_context():
        db = crm.get_db()
        admins = db.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND active=1").fetchone()[0]
        (ok if admins else problems).append(f"{admins} active Admin login(s)")
        weak = db.execute("SELECT COUNT(*) FROM users WHERE default_password=1").fetchone()[0]
        (problems if weak else ok).append(f"{weak} login(s) still on a temporary password")
        demo = db.execute("""SELECT COUNT(*) FROM users WHERE username IN ('pooja','rahul','sneha','neha','vikram',
                             'kavita','arjun','meera','suresh','anita','deepak','rohit','pinky','sagar','amit','kiran','tanya','farhan')""").fetchone()[0]
        (problems if demo else ok).append("no demo logins" if not demo else f"{demo} demo login(s) found - start with an empty database for real use")
        (ok if db.execute("PRAGMA integrity_check").fetchone()[0] == "ok" else problems).append("database integrity")
    import ops
    b = ops.list_backups(crm.BACKUP_DIR)
    (ok if b else problems).append(f"{len(b)} backup(s) on this server")
    for line in ok:
        print("  OK   ", line)
    for line in info:
        print("  INFO ", line)
    for line in problems:
        print("  CHECK", line)
    print("\nAll good." if not problems else f"\n{len(problems)} thing(s) to check (see DEPLOY.md).")


def cmd_release(args):
    """Zip the program files only: never the data folder (database, uploads, secret key) or local tools."""
    import zipfile
    here = os.path.dirname(os.path.abspath(__file__))
    out = os.path.abspath(args[0]) if args else os.path.join(os.path.dirname(here), "divya-crm.zip")
    skip_dirs = {"data", ".venv", "venv", "__pycache__", ".git", ".pytest_cache", ".idea", ".vscode", "node_modules"}
    skip_ext = (".pyc", ".pyo", ".db", ".db-wal", ".db-shm", ".log", ".zip")
    skip_names = {".env", "secret.key", "SETUP-CODE.txt", ".DS_Store", "Thumbs.db"}
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for root, dirs, files in os.walk(here):
            dirs[:] = sorted(d for d in dirs if d not in skip_dirs and not d.startswith("."))
            for f in sorted(files):
                if f in skip_names or f.endswith(skip_ext) or f.startswith("."):
                    continue
                full = os.path.join(root, f)
                if os.path.abspath(full) == out:
                    continue
                z.write(full, os.path.join("divya-crm", os.path.relpath(full, here)))
                n += 1
    print(f"Made {out} ({n} files, {os.path.getsize(out) // 1024} KB).")
    print("It has no data folder: the live site creates its own empty database and asks for the setup code.")


COMMANDS = {"release": cmd_release, "check": cmd_check, "create-admin": cmd_create_admin, "reset-password": cmd_reset_password,
            "unlock": cmd_unlock, "backup": cmd_backup, "cleanup-recordings": cmd_cleanup_recordings}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(__doc__)
        sys.exit(1)
    COMMANDS[sys.argv[1]](sys.argv[2:])
