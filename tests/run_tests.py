"""
Run all CRM tests on throw-away data (your real data folder is never touched).

    python tests/run_tests.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
failed = []
for name in ("test_security.py", "test_crm_flow.py", "test_operations.py"):
    data = tempfile.mkdtemp(prefix="crm-test-")
    env = dict(os.environ, CRM_DATA_DIR=data, CRM_BACKUP_HOURS="0", CRM_SHEET_SCHEDULER="0")
    env.pop("CRM_HTTPS", None)
    print(f"\n=== {name}")
    r = subprocess.run([sys.executable, os.path.join(HERE, name), PROJECT], env=env, cwd=PROJECT,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = [l for l in (r.stdout + r.stderr).splitlines() if " INFO AUDIT " not in l]
    print("\n".join(out[-12:]))
    if r.returncode != 0 or "ERRORS: none" not in r.stdout and "SECURITY OK" not in r.stdout:
        failed.append(name)
    shutil.rmtree(data, ignore_errors=True)
print("\nALL TESTS PASSED" if not failed else f"\nFAILED: {', '.join(failed)}")
sys.exit(1 if failed else 0)
