import os, sys, re
os.environ["CRM_BACKUP_HOURS"] = "0"
os.environ.pop("CRM_INITIAL_ADMIN_PASSWORD", None)
sys.path.insert(0, sys.argv[1])
import app as crm
app = crm.app
app.config["PROPAGATE_EXCEPTIONS"] = True
def tok(c):
    with c.session_transaction() as s: return s.get("csrf")
c = app.test_client()
# fresh server -> setup
r = c.get("/"); assert r.status_code == 302 and "/setup" in r.location, r.location
r = c.get("/login"); assert "/setup" in r.location
assert c.get("/healthz").json["status"] == "ok"
assert b"Disallow: /" in c.get("/robots.txt").data
c.get("/setup"); t = tok(c)
code = crm.setup_code()
assert os.path.exists(crm.SETUP_CODE_PATH)
r = c.post("/setup", data=dict(csrf=t, code="WRONG-CODE-0000", full_name="Owner", username="owner", password="Strong#Pass2027", password2="Strong#Pass2027"))
assert b"setup code is not right" in r.data
r = c.post("/setup", data=dict(csrf=t, code=code, full_name="Owner", username="owner", password="12345678", password2="12345678"))
assert b"too easy" in r.data
r = c.post("/setup", data=dict(csrf=t, code=code.lower(), full_name="Owner", username="owner", password="Strong#Pass2027", password2="Strong#Pass2027"))
assert r.status_code == 302, r.data[-300:]
assert not os.path.exists(crm.SETUP_CODE_PATH)
assert c.get("/setup").status_code == 302      # can't run again
# headers
r = c.get("/")
h = r.headers
assert "script-src 'self'" in h["Content-Security-Policy"] and h["X-Frame-Options"] == "SAMEORIGIN"
assert h["X-Content-Type-Options"] == "nosniff" and h["Cache-Control"] == "no-store" and "microphone=(self)" in h["Permissions-Policy"]
assert b"<script>" not in r.data and b"onclick=" not in r.data and b"fonts.googleapis" not in r.data
for p in ["/admin/security", "/admin/backups", "/account/password", "/team", "/sop/manage", "/sop/replace", "/import", "/reports"]:
    rr = c.get(p); assert rr.status_code == 200, (p, rr.status_code)
    assert b"<script>" not in rr.data and b' onclick="' not in rr.data and b' onsubmit="' not in rr.data and b' onchange="' not in rr.data, p
# backups
t = tok(c)
r = c.post("/admin/backups", data=dict(csrf=t, action="now")); assert r.status_code == 302
names = [b["name"] for b in crm.ops.list_backups(crm.BACKUP_DIR)]; assert names
r = c.get("/admin/backups/" + names[0]); assert r.status_code == 200 and r.data[:15] == b"SQLite format 3"
assert c.get("/admin/backups/..%2Fcrm.db").status_code == 404
assert c.get("/admin/backups/secret.key").status_code == 404
r = c.post("/admin/backups", data=dict(csrf=t, action="full")); assert r.status_code == 200 and r.data[:2] == b"PK"
# team member + session invalidation
c.post("/team", data=dict(csrf=t, full_name="Caller One", username="caller1", password="Calling#Day77", role="stage2"))
m = app.test_client(); m.get("/login"); mt = tok(m)
assert m.post("/login", data=dict(csrf=mt, username="caller1", password="Calling#Day77")).status_code == 302
assert m.get("/").status_code == 200
assert m.get("/account/password").status_code == 200       # everyone can change their own password
assert m.get("/admin/security").status_code == 403
with app.app_context():
    uid = crm.get_db().execute("SELECT id FROM users WHERE username='caller1'").fetchone()[0]
c.post(f"/team/{uid}", data=dict(csrf=t, action="save", full_name="Caller One", username="caller1", role="stage2", active="on", password="Changed#Pass88"))
r = m.get("/"); assert r.status_code == 302 and "/login" in r.location, "old session should end after password change"
m.get("/login"); mt = tok(m)
assert m.post("/login", data=dict(csrf=mt, username="caller1", password="Changed#Pass88")).status_code == 302
c.post(f"/team/{uid}", data=dict(csrf=t, action="signout"))
assert "/login" in (m.get("/").location or "")
# promote to admin requires confirmation
c.post(f"/team/{uid}", data=dict(csrf=t, action="save", full_name="Caller One", username="caller1", role="admin", active="on"))
with app.app_context():
    assert crm.get_db().execute("SELECT role FROM users WHERE id=?", (uid,)).fetchone()[0] == "stage2"
# open redirect
m.get("/login"); mt = tok(m)
r = m.post("/login?next=/\\evil.com", data=dict(csrf=mt, username="caller1", password="Changed#Pass88"))
assert r.location in ("/", "http://localhost/"), r.location
m.get("/"); m.post("/logout", data=dict(csrf=tok(m)))
assert "/login" in (m.get("/").location or "")
# logout needs POST + csrf
assert m.get("/logout").status_code == 302
# CSRF redirect never leaves the site
r = c.post("/team", data=dict(full_name="x"), headers={"Referer": "https://evil.example/x"})
assert r.status_code == 302 and "evil" not in r.location
# lockout: per user then per IP spraying
x = app.test_client(); x.get("/login"); xt = tok(x)
for i in range(5):
    assert x.post("/login", data=dict(csrf=xt, username="owner", password="bad")).status_code == 401
r = x.post("/login", data=dict(csrf=xt, username="owner", password="Strong#Pass2027")); assert r.status_code == 429
for i in range(20):
    x.post("/login", data=dict(csrf=xt, username=f"ghost{i}", password="bad"))
assert x.post("/login", data=dict(csrf=xt, username="caller1", password="Changed#Pass88")).status_code == 429
r = c.get("/admin/security"); assert b"Blocked" in r.data and b"Wrong password" in r.data
c.post("/admin/security", data=dict(csrf=t, action="unlock"))
assert x.post("/login", data=dict(csrf=xt, username="owner", password="Strong#Pass2027")).status_code == 302
# XSS: lead name with quotes is not executable anywhere
x.get("/leads/new"); xt = tok(x)
x.post("/leads/new", data=dict(csrf=xt, name="');alert(1);//<script>x</script>", phone="9000000001"))
with app.app_context():
    lid = crm.get_db().execute("SELECT id FROM leads WHERE phone='9000000001'").fetchone()[0]
r = x.get(f"/leads/{lid}"); assert b"<script>x</script>" not in r.data and b"alert(1)" in r.data and b"onsubmit" not in r.data
# 404 / 405 pages
assert c.get("/nope").status_code == 404
assert c.get("/sop/files/add").status_code == 405
print("SECURITY OK")
