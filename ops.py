"""
Backups and housekeeping, shared by the web app (automatic daily backup,
Admin -> Backups page) and manage.py (command line / scheduled task).
"""
import os
import sqlite3
import time
import zipfile
from datetime import datetime

BACKUP_PREFIX = "crm-"


def backup_db(db_path, dest_dir, label="auto"):
    """Consistent copy of the live SQLite database (safe while the app is running)."""
    os.makedirs(dest_dir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = os.path.join(dest_dir, f"{BACKUP_PREFIX}{stamp}-{label}.db")
    src = sqlite3.connect(db_path, timeout=30)
    dst = sqlite3.connect(dest)
    try:
        with dst:
            src.backup(dst)
    finally:
        dst.close()
        src.close()
    return dest


def list_backups(dest_dir):
    if not os.path.isdir(dest_dir):
        return []
    out = []
    for name in os.listdir(dest_dir):
        if name.startswith(BACKUP_PREFIX) and name.endswith(".db"):
            path = os.path.join(dest_dir, name)
            out.append(dict(name=name, size=os.path.getsize(path), mtime=os.path.getmtime(path)))
    return sorted(out, key=lambda b: b["mtime"], reverse=True)


def prune_backups(dest_dir, keep):
    for b in list_backups(dest_dir)[keep:]:
        try:
            os.remove(os.path.join(dest_dir, b["name"]))
        except OSError:
            pass


def full_backup_zip(db_path, data_dir, out_path):
    """Database + every uploaded file (recordings, SOP, meeting photos, KYC / agreements, payment proofs,
    ticket photos, guides) in one zip, for moving server or off-site copies. The secret key is left out."""
    tmp_db = backup_db(db_path, os.path.join(data_dir, "backups"), "for-zip")
    try:
        with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
            z.write(tmp_db, "crm.db")
            for folder in ("recordings", "sop", "meetings", "ops_docs", "ops_templates", "ops_payments",
                           "ops_tickets", "ops_guides", "opp_files", "hiring"):
                root = os.path.join(data_dir, folder)
                for base, _dirs, files in os.walk(root):
                    for f in files:
                        full = os.path.join(base, f)
                        z.write(full, os.path.relpath(full, data_dir))
    finally:
        os.remove(tmp_db)
    return out_path


def acquire_lock(path, stale_seconds=3600):
    """Cross-process lock using an exclusive file create. Returns True if we got it."""
    try:
        if os.path.exists(path) and time.time() - os.path.getmtime(path) > stale_seconds:
            os.remove(path)
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
        return True
    except OSError:
        return False


def release_lock(path):
    try:
        os.remove(path)
    except OSError:
        pass
