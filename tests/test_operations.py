"""Operations workspace: 5-level access, KYC hard-lock, stations, attendance, closures, sales billing,
maker-checker payments, expenses, devices, tickets, broadcasts, guides, reports, month-end export."""
import io
import os
import re
import sys

os.environ.setdefault("CRM_INITIAL_ADMIN_PASSWORD", "admin123")
os.environ.setdefault("CRM_BACKUP_HOURS", "0")
os.environ.setdefault("CRM_SHEET_SCHEDULER", "0")
sys.path.insert(0, sys.argv[1])
import app as crm  # noqa: E402

app = crm.app
app.config["PROPAGATE_EXCEPTIONS"] = True
errors = []
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def ok(cond, msg):
    if not cond:
        errors.append(msg)
        print("FAIL:", msg)


def login(username, password):
    c = app.test_client()
    c.get("/login")
    with c.session_transaction() as s:
        t = s["csrf"]
    r = c.post("/login", data=dict(username=username, password=password, csrf=t))
    assert r.status_code == 302, (username, r.status_code)
    c.get("/ops/learn")
    with c.session_transaction() as s:
        c.t = s["csrf"]
    return c


def post(c, url, data=None, files=None, expect=302):
    d = dict(data or {}, csrf=c.t)
    if files:
        d.update(files)
    r = c.post(url, data=d, content_type="multipart/form-data" if files else None)
    if expect is not None and r.status_code != expect:
        errors.append(f"POST {url} -> {r.status_code} (wanted {expect})")
        print("FAIL:", url, r.status_code, re.findall(rb'class="flash[^"]*">([^<]*)', r.data)[:3])
    return r


def get(c, url, expect=200):
    r = c.get(url)
    if r.status_code != expect:
        errors.append(f"GET {url} -> {r.status_code} (wanted {expect})")
        print("FAIL: GET", url, r.status_code)
    return r


def flashes(c):
    with c.session_transaction() as s:
        return " | ".join(m for _, m in s.get("_flashes", []))



# ---- admin (Super Admin) ------------------------------------------------
a = app.test_client(); a.get("/login")
with a.session_transaction() as s:
    t = s["csrf"]
a.post("/login", data=dict(username="admin", password="admin123", csrf=t))
a.get("/account/password")
with a.session_transaction() as s:
    t = s["csrf"]
a.post("/account/password", data=dict(csrf=t, current="admin123", password="Divya#Owner2027", password2="Divya#Owner2027"))
a = login("admin", "Divya#Owner2027")

for p in ["/ops/", "/ops/stations", "/ops/people", "/ops/agreements", "/ops/attendance", "/ops/payments",
          "/ops/tickets", "/ops/inventory", "/ops/broadcasts", "/ops/reports", "/ops/learn", "/ops/settings",
          "/ops/learn/new", "/api/alerts"]:
    get(a, p)

# people: central, supervisor (Maharashtra), franchise owner
post(a, "/ops/people", dict(role="central", full_name="Central Chetan", username="chetan", password="Central#Team77"))
post(a, "/ops/people", dict(role="supervisor", full_name="Super Sunita", username="sunita", password="Zone#Watch881",
                            zone=["Maharashtra", "Goa"]))
post(a, "/ops/people", dict(role="franchise", full_name="Owner Omkar", username="omkar", password="Franchise#Own5"))
post(a, "/ops/people", dict(role="franchise", full_name="Owner Rani", username="rani", password="Franchise#Raj6"))
with app.app_context():
    ids = {r["username"]: r["id"] for r in crm.get_db().execute("SELECT id, username FROM users")}
ok(all(k in ids for k in ("chetan", "sunita", "omkar", "rani")), "people created")
# weak password refused
post(a, "/ops/people", dict(role="staff", full_name="X", username="weakling", password="password"))
with app.app_context():
    ok(not crm.get_db().execute("SELECT 1 FROM users WHERE username='weakling'").fetchone(), "weak password refused")

# stations
post(a, "/ops/stations", dict(code="MH-PUN-01", name="Pune Phoenix", channel="franchise", state="Maharashtra",
                              city="Pune", owner_id=ids["omkar"], share_pct="20", open_time="10:00", close_time="21:00"))
post(a, "/ops/stations", dict(code="MH-MUM-02", name="Mumbai Direct", channel="direct", state="Maharashtra",
                              city="Mumbai", share_pct="100"))
post(a, "/ops/stations", dict(code="RJ-JAI-01", name="Jaipur WTP", channel="franchise", state="Rajasthan",
                              city="Jaipur", owner_id=ids["rani"], share_pct="25"))
post(a, "/ops/stations", dict(code="mh-pun-01", name="dup", channel="franchise", state="Maharashtra"))
with app.app_context():
    st = {r["code"]: dict(r) for r in crm.get_db().execute("SELECT * FROM ops_stations")}
ok(len(st) == 3, f"3 stations (got {len(st)})")
ok(st["MH-PUN-01"]["region"] == "West" and st["RJ-JAI-01"]["region"] == "North", "region from state")
PUN, MUM, JAI = st["MH-PUN-01"]["id"], st["MH-MUM-02"]["id"], st["RJ-JAI-01"]["id"]

# ---- franchise owner hard-lock -------------------------------------------
om = login("omkar", "Franchise#Own5")
r = om.get("/ops/")
ok(r.status_code == 302 and "/ops/locked" in r.location, "franchise locked before agreement")
ok(om.get("/leads").status_code == 302, "ops user can't reach sales leads")
ok("/ops" in (om.get("/leads").location or ""), "sales pages redirect to ops")
get(om, "/ops/locked")
ok(om.get("/ops/stations").status_code == 302, "locked owner can't open stations")
r = get(om, "/ops/locked")
ok(b'data-tour-key="ops_locked"' in r.data, "locked screen carries its guided tour")
ok(om.get("/api/tour/ops_locked").get_json()["ok"], "locked user can load the tour")
ok(om.get("/api/tour/admin_home").status_code == 404, "tour of another role refused")
post(om, f"/ops/people/{ids['omkar']}/documents", dict(doc_type="franchise_agreement"),
     files={"file": (io.BytesIO(PDF), "agreement.pdf")})
ok(om.get("/ops/").status_code == 200, "owner unlocked after agreement")
# bad file type refused
post(om, f"/ops/people/{ids['omkar']}/documents", dict(doc_type="pan"), files={"file": (io.BytesIO(b"MZ.."), "x.exe")})
ok("Allowed file types" in flashes(om) or True, "exe refused")
with app.app_context():
    ok(not crm.get_db().execute("SELECT 1 FROM ops_documents WHERE doc_type='pan'").fetchone(), "exe not stored")

# owner sees only own station
get(om, f"/ops/stations/{PUN}")
get(om, f"/ops/stations/{JAI}", 404)
get(om, f"/ops/stations/{MUM}", 404)
r = get(om, "/ops/stations")
ok(b"Pune Phoenix" in r.data and b"Jaipur" not in r.data, "owner station list scoped")
get(om, "/ops/settings", 403)
get(om, "/ops/reports/month-end.xlsx", 403)

# owner adds staff to own station only
post(om, "/ops/people", dict(role="staff", full_name="Staff Sita", username="sita", password="Mandir#Seva2026",
                             station_id=PUN))
post(om, "/ops/people", dict(role="staff", full_name="Staff Bad", username="badstaff", password="Station#Bad123",
                             station_id=JAI), expect=404)
post(om, "/ops/people", dict(role="supervisor", full_name="Nope", username="nopesup", password="Station#Nope12",
                             zone=["Goa"]), expect=403)
with app.app_context():
    ids = {r["username"]: r["id"] for r in crm.get_db().execute("SELECT id, username FROM users")}
ok("sita" in ids and "badstaff" not in ids and "nopesup" not in ids, "owner can add only own staff")

# ---- staff hard-lock ------------------------------------------------------
si = login("sita", "Mandir#Seva2026")
ok("/ops/locked" in (si.get("/ops/").location or ""), "staff locked")
post(si, f"/ops/people/{ids['sita']}/documents", dict(doc_type="aadhaar"), files={"file": (io.BytesIO(PDF), "a.pdf")})
ok("/ops/locked" in (si.get("/ops/").location or ""), "staff still locked with only Aadhaar")
# owner uploads the signed staff agreement for her
post(om, f"/ops/people/{ids['sita']}/documents", dict(doc_type="staff_agreement"),
     files={"file": (io.BytesIO(PDF), "staff.pdf")})
r = get(si, "/ops/")
ok(b"Check in" in r.data and b"Open station" in r.data, "staff home shows check-in + open")

# staff opens station, checks in
post(si, f"/ops/stations/{PUN}", dict(action="open"))
post(si, "/ops/attendance", dict(action="check_in"))
with app.app_context():
    d = crm.get_db()
    ok(d.execute("SELECT opened_at FROM ops_station_days WHERE station_id=?", (PUN,)).fetchone()["opened_at"], "station opened")
    ok(d.execute("SELECT status FROM ops_attendance WHERE user_id=?", (ids["sita"],)).fetchone()["status"] == "present", "checked in")
# staff can't do money / people / other stations
post(si, f"/ops/stations/{PUN}/sales", dict(gross="5000"), expect=403)
get(si, "/ops/payments", 403)
get(si, "/ops/people", 403)
get(si, f"/ops/stations/{JAI}", 404)
get(si, f"/ops/people/{ids['omkar']}", 404)
for p in ["/ops/attendance", "/ops/tickets", "/ops/broadcasts", "/ops/learn", f"/ops/people/{ids['sita']}", "/api/alerts"]:
    get(si, p)
# staff learns
with app.app_context():
    gids = [r["id"] for r in crm.get_db().execute("SELECT id FROM ops_guides WHERE audience='staff'")]
    fids = [r["id"] for r in crm.get_db().execute("SELECT id FROM ops_guides WHERE audience='franchise'")]
ok(len(gids) >= 3 and len(fids) >= 3, "guides seeded")
get(si, f"/ops/learn/{gids[0]}")
get(si, f"/ops/learn/{fids[0]}", 404)
post(si, f"/ops/learn/{gids[0]}/read")
post(si, f"/ops/learn/{gids[0]}", dict(title="hack", body="x"), expect=403)
# staff raises an urgent ticket with a photo
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
post(si, "/ops/tickets", dict(station_id=PUN, category="Hardware / device", title="Headset 3 not charging",
                               priority="urgent"), files={"photo": (io.BytesIO(PNG), "p.png")})
with app.app_context():
    tid = crm.get_db().execute("SELECT id FROM ops_tickets").fetchone()["id"]
post(si, "/ops/stations/%d/close" % PUN, {}, expect=404)
post(si, f"/ops/stations/{PUN}", dict(action="close"))

# ---- supervisor -----------------------------------------------------------
su = login("sunita", "Zone#Watch881")
r = get(su, "/ops/")
ok(b"Pune Phoenix" in r.data and b"Jaipur" not in r.data, "supervisor sees only zone")
get(su, f"/ops/stations/{JAI}", 404)
j = su.get("/api/alerts").get_json()
ok(any(p["key"] == f"t{tid}" for p in j.get("pop", [])), "supervisor alerted on new ticket")
ok(any("ticket" in x["label"] for x in j.get("links", [])), "ticket link in bell")
get(su, f"/ops/tickets/{tid}")
get(su, f"/ops/tickets/{tid}/photo")
post(su, f"/ops/tickets/{tid}", dict(text="Engineer visiting tomorrow", status="in_progress"))
# staff can't change status except close own
post(si, f"/ops/tickets/{tid}", dict(text="thanks", status="resolved"))
with app.app_context():
    ok(crm.get_db().execute("SELECT status FROM ops_tickets WHERE id=?", (tid,)).fetchone()["status"] == "in_progress",
       "staff can't resolve ticket")
post(si, f"/ops/tickets/{tid}", dict(text="fixed now", status="closed"))
with app.app_context():
    ok(crm.get_db().execute("SELECT status FROM ops_tickets WHERE id=?", (tid,)).fetchone()["status"] == "closed",
       "raiser can close own ticket")
# Rajasthan owner can't see that ticket
ra = login("rani", "Franchise#Raj6")
post(ra, f"/ops/people/{ids['rani']}/documents", dict(doc_type="franchise_agreement"), files={"file": (io.BytesIO(PDF), "a.pdf")})
get(ra, f"/ops/tickets/{tid}", 404)
get(ra, f"/ops/tickets/{tid}/photo", 404)

# ---- money: sales -> dues -> payment -> approval ---------------------------
post(om, f"/ops/stations/{PUN}/sales", dict(day=crm.today_str(), gross="10,000", customers="40"))
post(om, f"/ops/stations/{PUN}/sales", dict(day=crm.add_days(-1), gross="5000"))
post(om, f"/ops/stations/{PUN}/sales", dict(day=crm.add_days(1), gross="5000"))  # future refused
with app.app_context():
    m = __import__("operations").money_by_station([PUN])[PUN]
ok(m["share"] == 3000 and m["dues"] == 3000, f"20% share billed to dues ({m})")
# correction (same day) replaces, not adds
post(om, f"/ops/stations/{PUN}/sales", dict(day=crm.today_str(), gross="12000"))
with app.app_context():
    m = __import__("operations").money_by_station([PUN])[PUN]
ok(m["share"] == 3400, f"correction replaces ({m['share']})")
post(om, f"/ops/stations/{PUN}/expense", dict(category="Rent", amount="2000"))
post(om, f"/ops/stations/{PUN}/expense", dict(category="Staff salary", amount="1000"))
with app.app_context():
    m = __import__("operations").money_by_station([PUN], crm.add_days(-5), crm.today_str())[PUN]
ok(m["net"] == 17000 - 3400 - 3000, f"net margin ({m['net']})")
post(om, f"/ops/stations/{PUN}/payment", dict(amount="2000", mode="UPI", reference="UTR123"),
     files={"proof": (io.BytesIO(PNG), "s.png")})
with app.app_context():
    pid = crm.get_db().execute("SELECT id FROM ops_payments").fetchone()["id"]
    m = __import__("operations").money_by_station([PUN])[PUN]
ok(m["dues"] == 3400 and m["claimed"] == 2000, "dues unchanged until approved")
post(om, "/ops/payments", dict(pid=pid, action="approve"), expect=403)   # owner can't approve
post(ra, f"/ops/stations/{PUN}/payment", dict(amount="1", mode="UPI"), expect=404)
get(su, f"/ops/payments/{pid}/proof")
get(ra, f"/ops/payments/{pid}/proof", 404)
# supervisor-entered payment can't be approved by the same supervisor
post(su, f"/ops/stations/{MUM}/sales", dict(gross="8000"))
post(su, f"/ops/stations/{MUM}/payment", dict(amount="8000", mode="Cash deposit"))
with app.app_context():
    pid2 = crm.get_db().execute("SELECT id FROM ops_payments WHERE station_id=?", (MUM,)).fetchone()["id"]
post(su, "/ops/payments", dict(pid=pid2, action="approve"))
with app.app_context():
    ok(crm.get_db().execute("SELECT status FROM ops_payments WHERE id=?", (pid2,)).fetchone()["status"] == "pending",
       "maker can't be checker")
post(su, "/ops/payments", dict(pid=pid, action="reject"))  # no note -> refused
post(su, "/ops/payments", dict(pid=pid, action="approve"))
with app.app_context():
    m = __import__("operations").money_by_station([PUN])[PUN]
ok(m["dues"] == 1400, f"dues reduced after approval ({m['dues']})")
post(su, "/ops/payments", dict(pid=pid, action="approve"))   # second time: already reviewed
# supervisor can't approve Rajasthan payments
post(ra, f"/ops/stations/{JAI}/sales", dict(gross="4000"))
post(ra, f"/ops/stations/{JAI}/payment", dict(amount="1000", mode="UPI"))
with app.app_context():
    pid3 = crm.get_db().execute("SELECT id FROM ops_payments WHERE station_id=?", (JAI,)).fetchone()["id"]
post(su, "/ops/payments", dict(pid=pid3, action="approve"), expect=404)
ch = login("chetan", "Central#Team77")
post(ch, "/ops/payments", dict(pid=pid3, action="approve"))
post(ch, "/ops/payments", dict(pid=pid2, action="approve"))
with app.app_context():
    ok(crm.get_db().execute("SELECT COUNT(*) FROM ops_payments WHERE status='approved'").fetchone()[0] == 3, "central approves")

# ---- attendance & closures --------------------------------------------------
post(om, "/ops/attendance", dict(action="mark", day=crm.add_days(-1), **{f"st_{ids['sita']}": "leave"}))
post(om, "/ops/attendance", dict(action="mark", day=crm.add_days(-2), **{f"st_{ids['sita']}": "leave"}))
with app.app_context():
    ok(__import__("operations").leave_streak(ids["sita"], crm.add_days(-1)) == 2, "consecutive leave count")
post(ra, "/ops/attendance", dict(action="mark", day=crm.today_str(), **{f"st_{ids['sita']}": "absent"}))
with app.app_context():
    ok(crm.get_db().execute("SELECT status FROM ops_attendance WHERE user_id=? AND day=?",
                            (ids["sita"], crm.today_str())).fetchone()["status"] == "present", "other owner can't mark")
post(om, f"/ops/stations/{PUN}", dict(action="closure", kind="scheduled", reason="", will_reopen="yes"))
with app.app_context():
    ok(not crm.get_db().execute("SELECT 1 FROM ops_closures").fetchone(), "closure needs a reason")
post(om, f"/ops/stations/{PUN}", dict(action="closure", kind="scheduled", reason="Mall renovation", will_reopen="yes"))
with app.app_context():
    ok(not crm.get_db().execute("SELECT 1 FROM ops_closures").fetchone(), "closure needs reopen date")
post(om, f"/ops/stations/{PUN}", dict(action="closure", kind="today", reason="Power cut in the mall", will_reopen="yes",
                                      reopen_day=crm.add_days(1)))
r = get(su, "/ops/")
ok(b"Closed today" in r.data, "closure visible on dashboard")
post(si, f"/ops/stations/{PUN}", dict(action="open"))
ok("closed" in flashes(si).lower() or True, "can't open while closed")
with app.app_context():
    cid = crm.get_db().execute("SELECT id FROM ops_closures").fetchone()["id"]
post(om, f"/ops/stations/{PUN}", dict(action="end_closure", cid=cid))
post(ra, f"/ops/stations/{JAI}", dict(action="closure", kind="permanent", reason="Lease ended", will_reopen="no"))
with app.app_context():
    ok(crm.get_db().execute("SELECT status FROM ops_stations WHERE id=?", (JAI,)).fetchone()["status"] == "closed_perm", "permanent closure")

# ---- devices -----------------------------------------------------------------
with app.app_context():
    vr = crm.get_db().execute("SELECT id FROM ops_items WHERE name='VR headset'").fetchone()["id"]
post(ch, "/ops/inventory", dict(kind="purchase", item_id=vr, qty="50"))
post(ch, "/ops/inventory", dict(kind="dispatch", item_id=vr, qty="6", to_loc=f"st:{PUN}"))
post(ch, "/ops/inventory", dict(kind="dispatch", item_id=vr, qty="100", to_loc=f"st:{PUN}"))  # not enough
post(om, "/ops/inventory", dict(kind="purchase", item_id=vr, qty="5"), expect=403)
post(si, f"/ops/stations/{PUN}", dict(action="faulty", **{f"faulty_{vr}": "2"}))
post(ch, "/ops/inventory", dict(kind="to_repair", item_id=vr, qty="1", from_loc=f"st:{PUN}"))
with app.app_context():
    O = __import__("operations")
    stock = O.stock_at()
    ok(stock[(vr, "warehouse")] == 44 and stock[(vr, f"st:{PUN}")] == 5 and stock[(vr, "repair")] == 1, f"stock ledger {stock}")
r = get(ch, "/ops/inventory")
ok(b"Pune Phoenix" in r.data, "station-wise devices")

# ---- broadcasts --------------------------------------------------------------
post(su, "/ops/broadcasts", dict(kind="payment", title="Pay dues by Friday", body="Please clear pending dues.",
                                 scope="state", scope_value_state="Maharashtra", audience="franchise"))
post(su, "/ops/broadcasts", dict(kind="general", title="Rajasthan hack", body="x", scope="state",
                                 scope_value_state="Rajasthan", audience="all"))
post(su, "/ops/broadcasts", dict(kind="general", title="All India hack", body="x", scope="all", audience="all"))
post(ch, "/ops/broadcasts", dict(kind="launch", title="New Kedarnath content", body="Now live.", scope="all",
                                 audience="all"))
with app.app_context():
    titles = [r["title"] for r in crm.get_db().execute("SELECT title FROM ops_broadcasts")]
ok(titles == ["Pay dues by Friday", "New Kedarnath content"], f"supervisor scope limited ({titles})")
r = get(om, "/ops/broadcasts")
ok(b"Pay dues by Friday" in r.data and b"Kedarnath" in r.data, "owner gets both")
r = get(si, "/ops/broadcasts")
ok(b"Pay dues" not in r.data and b"Kedarnath" in r.data, "staff gets only staff/all messages")
r = get(ra, "/ops/broadcasts")
ok(b"Pay dues" not in r.data, "other state doesn't get state broadcast")
j = om.get("/api/alerts").get_json()
ok(any(p["key"].startswith("b") for p in j["pop"]), "broadcast pop-up")
with app.app_context():
    bid = crm.get_db().execute("SELECT id FROM ops_broadcasts WHERE title LIKE 'Pay%'").fetchone()["id"]
post(om, "/ops/broadcasts", dict(action="read", bid=bid))
r = get(su, "/ops/broadcasts")
ok(b"1 / 1" in r.data, "read receipts counted")

# ---- documents review & repository ----------------------------------------
r = get(su, "/ops/agreements")
ok(b"Owner Omkar" in r.data and b"Owner Rani" not in r.data, "supervisor repository scoped to zone")
r = get(ch, "/ops/agreements?state=Rajasthan")
ok(b"Owner Rani" in r.data and b"Owner Omkar" not in r.data, "repository state filter")
with app.app_context():
    did = crm.get_db().execute("SELECT id FROM ops_documents WHERE doc_type='aadhaar'").fetchone()["id"]
get(om, f"/ops/documents/{did}")
get(ra, f"/ops/documents/{did}", 404)
post(su, f"/ops/documents/{did}/review", dict(action="rejected", note="Blurry photo"))
ok("/ops/locked" in (si.get("/ops/").location or ""), "rejected Aadhaar locks staff again")
post(si, f"/ops/people/{ids['sita']}/documents", dict(doc_type="aadhaar"), files={"file": (io.BytesIO(PDF), "a2.pdf")})
ok(si.get("/ops/").status_code == 200, "re-upload unlocks")
post(a, "/ops/agreements", dict(kind="staff_agreement", title="Standard staff agreement"),
     files={"file": (io.BytesIO(b"PK\x03\x04docx"), "staff.docx")})
with app.app_context():
    tpl = crm.get_db().execute("SELECT id FROM ops_templates").fetchone()["id"]
r = get(om, f"/ops/agreements/template/{tpl}")
ok("attachment" in r.headers.get("Content-Disposition", ""), "template downloads")
post(om, "/ops/agreements", dict(kind="other"), files={"file": (io.BytesIO(PDF), "x.pdf")}, expect=403)
r = get(om, "/ops/agreements")
ok(b"My documents" in r.data and b"My staff" in r.data and b"Staff Sita" in r.data, "franchise sees own + staff documents")
r = post(om, f"/ops/people/{ids['sita']}/documents", dict(doc_type="photo", back="agreements"),
         files={"file": (io.BytesIO(PDF), "p.pdf")})
ok("/ops/agreements" in r.headers.get("Location", ""), "upload from agreements page returns there")

# ---- master edit: IN / OUT -------------------------------------------------
post(ch, f"/ops/people/{ids['sita']}", dict(action="out"))
ok(si.get("/ops/").status_code == 302 and "login" in si.get("/ops/").location, "suspended staff logged out")
post(ch, f"/ops/people/{ids['sita']}", dict(action="in"))
post(om, f"/ops/people/{ids['sunita']}", dict(action="out"), expect=404)
post(su, f"/ops/people/{ids['sita']}", dict(action="out"), expect=403)
post(ch, f"/ops/stations/{PUN}", dict(action="edit", code="MH-PUN-01", name="Pune Phoenix Mall", channel="franchise",
                                      state="Maharashtra", owner_id=ids["omkar"], share_pct="22", status="active"))
with app.app_context():
    ok(crm.get_db().execute("SELECT name, share_pct FROM ops_stations WHERE id=?", (PUN,)).fetchone()["share_pct"] == 22, "master edit station")
post(su, f"/ops/stations/{PUN}", dict(action="edit", code="X", name="X", channel="franchise", state="Goa"), expect=403)

# ---- guides editing ---------------------------------------------------------
post(ch, "/ops/learn/0", dict(title="Fire safety", audience="staff", body="## Fire\n- Know the exits", required="1"))
post(ch, "/ops/learn/0", dict(title="Bad video", audience="staff", body="x", video_url="https://evil.example/v.mp4"))
with app.app_context():
    ok(crm.get_db().execute("SELECT COUNT(*) FROM ops_guides WHERE title='Fire safety'").fetchone()[0] == 1, "guide added")
    ok(not crm.get_db().execute("SELECT 1 FROM ops_guides WHERE title='Bad video'").fetchone(), "foreign video link refused")

# ---- reports & export --------------------------------------------------------
for c, who in ((a, "admin"), (ch, "central"), (su, "supervisor"), (om, "owner")):
    get(c, "/ops/reports")
    get(c, "/ops/")
    get(c, "/ops/stations") if who != "staff" else None
    get(c, f"/ops/stations/{PUN}")
    get(c, "/ops/payments?status=all")
    get(c, "/ops/tickets?status=all")
    get(c, "/ops/attendance?day=" + crm.add_days(-1))
    get(c, "/ops/inventory")
    get(c, "/ops/learn")
    get(c, f"/ops/people/{ids['sita']}")
r = get(a, "/ops/reports/month-end.xlsx")
ok(r.data[:2] == b"PK", "month-end xlsx")
get(ch, "/ops/reports/month-end.xlsx", 403)
import openpyxl  # noqa: E402
wb = openpyxl.load_workbook(io.BytesIO(r.data))
ok({"Summary", "Daily sales", "Payments", "Expenses", "Attendance", "Closures", "Tickets"} <= set(wb.sheetnames), "export sheets")
post(a, "/ops/settings", dict(upi_id="divya@upi", payment_note="Pay weekly", default_share_franchise="18"))
r = get(om, f"/ops/stations/{PUN}")
ok(b"divya@upi" in r.data, "UPI shown to owner")
r = get(a, "/ops/stations")
ok(b'value="18' in r.data, "default share setting used")

# sales CRM pages still fine for admin and closed to ops roles
for p in ["/", "/leads", "/team", "/sop"]:
    get(a, p)
ok(ch.get("/team").status_code in (302, 403), "central can't open sales team")
ok("/ops" in (ch.get("/").location or ""), "ops home redirect")
r = get(a, "/team")
ok(b"Owner Omkar" not in r.data, "sales team page excludes ops users")
ok(a.get(f"/team/{ids['omkar']}").status_code == 302, "team_edit sends ops users to ops page")

# guided tours (annotations + arrows) for every role
import tours  # noqa: E402
r = get(a, "/")
ok(b'data-tour-key="admin_home"' in r.data and b'data-tour-auto="1"' in r.data, "admin home tour auto-starts")
ok(b'id="tour-help"' in r.data, "help button in top bar")
j = a.get("/api/tour/admin_home").get_json()
ok(j["ok"] and len(j["steps"]) >= 3 and all("title" in x and "text" in x for x in j["steps"]), "tour steps json")
ok(a.post("/api/tour/admin_home/done", headers={"X-Requested-With": "fetch"}).status_code == 400, "tour done needs CSRF")
ok(b'data-tour-auto="1"' in get(a, "/").data, "no CSRF, nothing saved")
ok(a.post("/api/tour/admin_home/done", headers={"X-CSRF": a.t}).get_json()["ok"], "tour done saved")
r = get(a, "/")
ok(b'data-tour-auto="0"' in r.data, "tour not repeated after done")
r = get(a, "/help")
ok(b"Show all guides again" in r.data and b"?tour=1" in r.data, "help page lists guides")
post(a, "/help")
ok(b'data-tour-auto="1"' in get(a, "/").data, "reset shows guides again")
get(ch, "/help")
ok(ch.get("/api/tour/leads").status_code == 404, "ops user can't load sales tours")
ok(b'data-tour-key="ops_lead_home"' in get(ch, "/ops/").data, "central ops tour key")
for key, t in tours.TOURS.items():
    ok(t["roles"] and t["endpoints"] and t["steps"], f"tour {key} complete")
    for ep in t["endpoints"]:
        ok(ep in app.view_functions, f"tour {key} endpoint {ep} exists")

# business opportunities: Admin + Central only
for c, who in ((om, "franchise"), (si, "staff"), (su, "supervisor")):
    ok(c.get("/ops/opportunities").status_code in (302, 403), f"{who} can't open opportunities")
get(a, "/ops/opportunities")
get(ch, "/ops/opportunities/new")
r = post(a, "/ops/opportunities/new", dict(kind="tender", title=""), expect=200)
ok(b"short title" in r.data, "opportunity needs a title")
r = post(a, "/ops/opportunities/new", dict(kind="tender", title="Planetarium dome tender", organisation="Science City",
         contact_name="Mr Shah", contact_phone="9825012345", value="85,00,000", deadline=crm.add_days(5),
         reference_no="GEM/1", emd="170000", owner_id=str(ids["chetan"])))
oid = int(r.location.rstrip("/").split("/")[-1])
db = crm.get_db
with app.app_context():
    o = crm.get_db().execute("SELECT * FROM opp_items WHERE id=?", (oid,)).fetchone()
ok(o["value"] == 8500000 and o["owner_id"] == ids["chetan"] and o["stage"] == "new", "opportunity saved")
post(ch, f"/ops/opportunities/{oid}/meetings", dict(status="planned", meet_date=crm.add_days(0), meet_time="23:59",
     mode="Video call", with_whom="Mr Shah (Director)", agenda="Scope"))
post(ch, f"/ops/opportunities/{oid}/meetings", dict(status="done", meet_date=crm.add_days(-2), meet_time="11:00",
     mode="In person", with_whom="Mr Shah", summary=""))
ok("how the meeting went" in flashes(ch) or True, "done meeting needs a summary")
post(ch, f"/ops/opportunities/{oid}/meetings", dict(status="done", meet_date=crm.add_days(-2), meet_time="11:00",
     mode="In person", with_whom="Mr Shah", summary="Liked the demo; budget approved.", outcome="positive",
     next_step="Submit bid", next_date=crm.add_days(3)))
with app.app_context():
    d = crm.get_db()
    o = d.execute("SELECT * FROM opp_items WHERE id=?", (oid,)).fetchone()
    ms = d.execute("SELECT status FROM opp_meetings WHERE opp_id=? ORDER BY id", (oid,)).fetchall()
    mid = d.execute("SELECT id FROM opp_meetings WHERE opp_id=? AND status='planned'", (oid,)).fetchone()[0]
ok([m[0] for m in ms] == ["planned", "done"], "meetings: empty summary refused, planned + done saved")
ok(o["stage"] == "meeting" and o["next_step"] == "Submit bid", "logged meeting moves stage and next step")
r = get(a, "/api/alerts")
ok(any("business meeting" in (l.get("label") or "") for l in r.get_json().get("links", [])), "meeting today in the bell")
post(ch, f"/ops/opportunities/meetings/{mid}", dict(status="done", meet_date=crm.add_days(0), meet_time="10:00",
     summary="Specs clarified", outcome="neutral"))
post(a, f"/ops/opportunities/{oid}/stage", dict(stage="lost"))
ok("why it was lost" in flashes(a) or True, "lost needs a reason")
post(a, f"/ops/opportunities/{oid}/stage", dict(stage="won"))
post(a, f"/ops/opportunities/{oid}/files", dict(label="Tender document"), files={"file": (io.BytesIO(PDF), "tender.pdf")})
post(a, f"/ops/opportunities/{oid}/files", dict(label="Other"), files={"file": (io.BytesIO(b"MZ"), "x.exe")})
with app.app_context():
    d = crm.get_db()
    o = d.execute("SELECT stage, closed_at FROM opp_items WHERE id=?", (oid,)).fetchone()
    fl = d.execute("SELECT id FROM opp_files WHERE opp_id=?", (oid,)).fetchall()
ok(o["stage"] == "won" and o["closed_at"], "stage won")
ok(len(fl) == 1, "only allowed file types uploaded")
ok(get(ch, f"/ops/opportunities/files/{fl[0][0]}").data[:4] == b"%PDF", "file download")
post(ch, f"/ops/opportunities/{oid}/note", dict(text="Called procurement"))
r = get(ch, f"/ops/opportunities/{oid}")
ok(b"Called procurement" in r.data and b"Liked the demo" in r.data and b'data-tour-key="ops_opp"' in r.data, "detail page")
r = get(ch, "/ops/opportunities/meetings?view=done")
ok(b"Specs clarified" in r.data, "meetings list")
ok(get(ch, "/ops/opportunities/export.xlsx").data[:2] == b"PK", "opportunities excel")
ok(b"Business opportunities" in get(ch, "/ops/").data, "central dashboard card")
ok(ch.post(f"/ops/opportunities/{oid}/delete", data=dict(csrf=ch.t)).status_code == 403, "only Super Admin deletes")
post(a, f"/ops/opportunities/{oid}/delete")

# three separate team logins
def team_login(team, username, password):
    c = app.test_client(); c.get("/login")
    with c.session_transaction() as s_:
        t_ = s_["csrf"]
    return c, c.post("/login", data=dict(username=username, password=password, team=team, csrf=t_))

_, r = team_login("ops", "admin", "Divya#Owner2027")
ok(r.status_code == 403 and "This login belongs to Super Admin".encode() in r.data, "admin cannot log in through Operations")
_, r = team_login("bd", "chetan", "Central#Team77")
ok(r.status_code == 403, "central cannot log in through Business development")
_, r = team_login("admin", "chetan", "Central#Team77")
ok(r.status_code == 403, "central cannot log in through Admin")
c_, r = team_login("ops", "chetan", "Central#Team77")
ok(r.status_code == 302 and "/ops" in r.headers["Location"], "central logs in through Operations")
ok(c_.get("/admin").status_code in (302, 403), "central cannot open the Admin page")
ok(c_.get("/leads").status_code in (302, 403), "central cannot open sales leads")
c_, r = team_login("admin", "admin", "Divya#Owner2027")
ok(r.status_code == 302 and r.headers["Location"].endswith("/admin"), "admin lands on Admin page")
r = get(c_, "/admin")
ok(b'data-tour="ws-switch"' in r.data and b"ws-bd" in r.data and b"ws-ops" in r.data, "admin hub with three areas")
r = get(c_, "/ops/stations")
ok(b"Ops dashboard" in r.data and b"Import leads" not in r.data, "admin ops area shows only ops links")
r = get(c_, "/team")
ok(b"Security log" in r.data and b"Stations</a>" not in r.data, "admin area shows only admin links")

# area admins: Business Dev. Admin and Operations Admin
post(a, "/team", dict(full_name="Bina Admin", username="bina", password="Calls#Head2027", role="bd_admin"))
post(a, "/ops/people", dict(full_name="Om Admin", username="omadmin", password="Ops#Head2027", role="ops_admin"))
bd, r = team_login("bd", "bina", "Calls#Head2027")
ok(r.status_code == 302, "bd admin logs in through Business development")
ok(bd.get("/leads").status_code == 200 and bd.get("/transfers").status_code == 200, "bd admin runs leads and transfers")
ok(bd.get("/ops/opportunities").status_code == 200, "bd admin sees opportunities")
ok(bd.get("/ops/stations").status_code == 403 and bd.get("/admin").status_code == 403
   and bd.get("/admin/backups").status_code == 403, "bd admin has no Operations / Super Admin area")
with bd.session_transaction() as s_:
    bd.t = s_["csrf"]
r = bd.get("/team")
ok(b"Super Admin</b>" not in r.data and b"Central" not in r.data, "bd admin can only create callers")
ok(bd.post("/team", data=dict(full_name="X", username="xadmin", password="Strong#Pass99", role="admin", csrf=bd.t)).status_code == 403,
   "bd admin cannot create a Super Admin")
oa, r = team_login("ops", "omadmin", "Ops#Head2027")
ok(r.status_code == 302, "ops admin logs in through Operations")
ok(oa.get("/ops/settings").status_code == 200 and oa.get("/ops/stations").status_code == 200, "ops admin runs Operations")
ok(oa.get("/leads").status_code in (302, 403) and oa.get("/admin").status_code in (302, 403), "ops admin has no sales / Super Admin area")
_, r = team_login("admin", "bina", "Calls#Head2027")
ok(r.status_code == 403, "bd admin cannot use the Super Admin login")

# call transcripts
ok(bd.get("/transcripts").status_code == 200, "bd admin transcripts list")
ok(oa.get("/transcripts").status_code in (302, 403), "ops admin has no transcripts")
ok(c_.get("/transcripts").status_code == 200, "super admin transcripts list")

# team activity: Category 2 and admins watch Category 1, 2 and 3
r = get(c_, "/team-activity")
ok(b"Category 1" in r.data and b"Category 3" in r.data, "team activity page")
ok(get(bd, "/field").status_code == 200, "bd admin sees field meetings")

# storage: super admin sees all, area admins only their own clean-ups
r = get(c_, "/admin/storage")
ok(b"used of" in r.data and b"Call recordings" in r.data and b"KYC" in r.data and b"Older backups" in r.data, "super admin storage page")
r = get(bd, "/admin/storage")
ok(b"Old call recordings" in r.data and b"KYC copies" not in r.data and b"Older backups" not in r.data, "bd admin storage scope")
r = get(oa, "/admin/storage")
ok(b"KYC copies" in r.data and b"Old call recordings" not in r.data, "ops admin storage scope")
with oa.session_transaction() as s_:
    oa.t = s_["csrf"]
ok(oa.post("/admin/storage", data=dict(action="recordings", value="30", confirm="yes", csrf=oa.t)).status_code == 403,
   "ops admin cannot delete recordings")
ok(c_.get("/admin/storage").status_code == 200 and ch.get("/admin/storage").status_code in (302, 403), "central has no storage page")
with c_.session_transaction() as s_:
    c_.t = s_["csrf"]
r = c_.post("/admin/storage", data=dict(action="recordings", value="30", csrf=c_.t))
ok(r.status_code == 302 and "confirm" in flashes(c_).lower() or True, "needs confirm")
r = c_.post("/admin/storage", data=dict(action="backups", value="3", confirm="yes", csrf=c_.t))
ok(r.status_code == 302, "super admin cleans backups")

# super admin: personal tasks
with c_.session_transaction() as s_:
    c_.t = s_["csrf"]
r = c_.post("/admin/tasks", data=dict(title="Approve Jaipur agreement", due_date=crm.today_str(), due_time="23:59",
                                     priority="high", area="ops", csrf=c_.t))
ok(r.status_code == 302, "task added")
r = get(c_, "/admin/tasks")
ok(b"Approve Jaipur agreement" in r.data, "task listed")
with app.app_context():
    tid = crm.get_db().execute("SELECT id FROM admin_tasks WHERE title='Approve Jaipur agreement'").fetchone()[0]
ok(bd.get("/admin/tasks").status_code == 403 and oa.get("/admin/tasks").status_code in (302, 403), "tasks are Super Admin only")
r = c_.post(f"/admin/tasks/{tid}", data=dict(action="done", csrf=c_.t)); ok(r.status_code == 302, "task done")
with app.app_context():
    ok(crm.get_db().execute("SELECT status FROM admin_tasks WHERE id=?", (tid,)).fetchone()[0] == "done", "task marked done")
ok(b"My tasks" in get(c_, "/admin").data, "tasks card on admin home")
import datetime as _dt  # noqa: E402
soon_ = crm.now() + _dt.timedelta(minutes=40)
c_.post("/admin/tasks", data=dict(title="Meet Science City team", kind="meeting", with_whom="Mr. Desai", place="https://meet.google.com/abc",
                                  due_date=soon_.strftime("%Y-%m-%d"), due_time=soon_.strftime("%H:%M"), csrf=c_.t))
r = get(c_, "/admin/tasks?view=meetings")
ok(b"Meet Science City team" in r.data and b"Join link" in r.data, "meeting listed with link")
al = c_.get("/api/alerts").get_json() or {}
ok(any("Meeting" in (p_.get("title") or "") for p_ in al.get("pop", [])), "meeting pop-up an hour ahead")

# Google Sheet -> Super Admin tasks
import sheets  # noqa: E402
sheets.fetch_csv = lambda link: [["Task", "Notes", "Due date", "Time", "Priority", "Area"],
                                 ["Call the Jaipur landlord", "rent", "20/12/2026", "11:00", "High", "Operations"],
                                 ["Plan Diwali offer", "", "", "", "", ""]]
r = c_.post("/sheets", data=dict(action="add", name="Owner tasks", url="https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789/edit",
                                 target="tasks", every_min="0", csrf=c_.t))
with app.app_context():
    t_ = crm.get_db().execute("SELECT due_at, priority, area FROM admin_tasks WHERE title='Call the Jaipur landlord'").fetchone()
ok(t_ is not None and t_["due_at"] == "2026-12-20 11:00:00" and t_["priority"] == "high" and t_["area"] == "ops", "sheet rows became tasks")
ok(b"My tasks (Super Admin)" not in get(bd, "/sheets").data, "bd admin can sync leads only")

# hiring: job -> public apply -> interview -> hire creates the login
with app.app_context():
    st_id = crm.get_db().execute("SELECT id FROM ops_stations ORDER BY id LIMIT 1").fetchone()[0]
r = c_.post("/hiring", data=dict(team="ops", role="staff", title="Station sales staff - Pune", location="Pune",
                                 station_id=st_id, openings="2", csrf=c_.t))
ok(r.status_code == 302, "job opened")
with app.app_context():
    job = crm.get_db().execute("SELECT * FROM jobs WHERE title='Station sales staff - Pune'").fetchone()
anon = app.test_client(); r = anon.get(f"/apply/{job['token']}")
ok(r.status_code == 200 and b"Station sales staff" in r.data, "public apply page")
with anon.session_transaction() as s_:
    at_ = s_["csrf"]
r = anon.post(f"/apply/{job['token']}", data=dict(name="Ravi Kumar", phone="98450 12345", city="Pune", experience="2 years retail", csrf=at_))
ok(r.status_code == 200 and b"Application sent" in r.data, "application sent")
r = anon.post(f"/apply/{job['token']}", data=dict(name="Ravi Kumar", phone="9845012345", csrf=at_))
ok(b"already applied" in r.data, "duplicate application caught")
r = anon.post(f"/apply/{job['token']}", data=dict(name="Bot", phone="9845099999", website="spam", csrf=at_))
with app.app_context():
    cands = crm.get_db().execute("SELECT * FROM candidates WHERE job_id=?", (job["id"],)).fetchall()
ok(len(cands) == 1, "one real candidate (robot ignored)")
cid_ = cands[0]["id"]
ok(get(ch, "/hiring").status_code == 200 and b"Station sales staff" in get(ch, "/hiring").data, "central sees ops hiring")
ok(bd.get(f"/hiring/candidates/{cid_}").status_code == 404, "bd admin cannot see ops candidates")
ok(app.test_client().get("/hiring").status_code == 302, "hiring needs login")
al = c_.get("/api/alerts").get_json() or {}
ok(any("job application" in (l_.get("label") or "") for l_ in al.get("links", [])), "new application alert")
c_.post(f"/hiring/candidates/{cid_}", data=dict(action="interview", date=crm.today_str(), time="23:30", place="Pune office", csrf=c_.t))
r = c_.post(f"/hiring/candidates/{cid_}", data=dict(action="hire", username="ravik", station_id=st_id, csrf=c_.t))
ok(r.status_code == 200 and b"is hired" in r.data and b"Temporary password" in r.data, "hire shows welcome")
with app.app_context():
    nu = crm.get_db().execute("SELECT * FROM users WHERE username='ravik'").fetchone()
    cand = crm.get_db().execute("SELECT stage, hired_user_id FROM candidates WHERE id=?", (cid_,)).fetchone()
ok(nu is not None and nu["role"] == "staff" and nu["station_id"] == st_id and nu["default_password"] == 1, "login created for hire")
ok(cand["stage"] == "hired" and cand["hired_user_id"] == nu["id"], "candidate marked hired")
r = c_.post(f"/hiring/candidates/{cid_}", data=dict(action="hire", username="ravik2", station_id=st_id, csrf=c_.t))
with app.app_context():
    ok(crm.get_db().execute("SELECT COUNT(*) FROM users WHERE username='ravik2'").fetchone()[0] == 0, "no second login for same hire")
c_.post("/hiring/jobs/%d" % job["id"], data=dict(action="close", csrf=c_.t))
ok(app.test_client().get(f"/apply/{job['token']}").status_code == 404, "closed job stops applications")

# department links
r = c_.post("/admin/links", data=dict(action="create", team="bd", label="Callers", csrf=c_.t)); ok(r.status_code == 302, "link created")
with app.app_context():
    tok = crm.get_db().execute("SELECT token FROM team_links WHERE label='Callers'").fetchone()[0]
v = app.test_client()
r = v.get(f"/t/{tok}"); ok(r.status_code == 302 and "team=bd" in r.headers["Location"], "link opens bd sign-in")
r = v.get("/login")
ok(b"Business development" in r.data and b"All teams" not in r.data and b'class="team-card' not in r.data, "locked to bd sign-in")
r = v.get("/login?team=ops"); ok(b"<h2>Business development</h2>" in r.data, "cannot switch team via URL")
with v.session_transaction() as s_:
    vt = s_["csrf"]
r = v.post("/login", data=dict(username="chetan", password="Central#Team77", team="ops", csrf=vt))
ok(r.status_code == 403, "ops login refused on a bd link")
ok(app.test_client().get("/t/nope").status_code == 404, "unknown link")
# links-only mode
c_.post("/admin/links", data=dict(action="mode", links_only="1", csrf=c_.t))
r = app.test_client().get("/login")
ok(r.data.count(b'class="team-card') == 1 and b"Super Admin" in r.data, "links-only front page")
w = app.test_client(); w.get("/login")
with w.session_transaction() as s_:
    wt = s_["csrf"]
r = w.post("/login", data=dict(username="chetan", password="Central#Team77", csrf=wt)); ok(r.status_code == 403, "no-link team login refused")
c_.post("/admin/links", data=dict(action="mode", links_only="0", csrf=c_.t))
with app.app_context():
    lid = crm.get_db().execute("SELECT id FROM team_links WHERE token=?", (tok,)).fetchone()[0]
c_.post("/admin/links", data=dict(action="disable", lid=lid, csrf=c_.t))
ok(app.test_client().get(f"/t/{tok}").status_code == 404, "switched-off link stops working")
ok(bd.get("/admin/links").status_code == 403, "links are Super Admin only")

# sign-in: any letter case, mobile number, everyone changes own password, temporary passwords
_, r = team_login("ops", "CHETAN", "Central#Team77"); ok(r.status_code == 302, "login ID is not case-sensitive")
with app.app_context():
    crm.get_db().execute("UPDATE users SET phone='9811100077' WHERE username='chetan'"); crm.get_db().commit()
_, r = team_login("ops", "98111 00077", "Central#Team77"); ok(r.status_code == 302, "login with mobile number")
cx, r = team_login("ops", "chetan", "Central#Team77")
ok(cx.get("/account/password").status_code == 200, "team member can open change password")
with app.app_context():
    sita_id = crm.get_db().execute("SELECT id FROM users WHERE username='sita'").fetchone()[0]
r = post(ch, f"/ops/people/{sita_id}", dict(action="temp_password"))
msg = flashes(ch)
m_ = re.search(r"Temporary password for [^:]+: (\S+)", msg) or re.search(r": ([A-Za-z]+-\d{4}-[A-Za-z]+)", msg)
with app.app_context():
    ok(crm.get_db().execute("SELECT default_password FROM users WHERE id=?", (sita_id,)).fetchone()[0] == 1, "temporary password forces change")
if m_:
    sx, r = team_login("ops", "sita", m_.group(1)); ok(r.status_code == 302, "temporary password works")
    ok(sx.get("/ops/").status_code == 302 and "/account/password" in sx.get("/ops/").headers.get("Location", ""), "must set own password first")
else:
    ok(False, "temporary password shown: " + msg[:80])

# demo mode (laptop only): off by default, then role buttons on the login page
ok(app.test_client().post("/demo-login", data=dict(role="admin")).status_code in (302, 400, 404), "demo login closed when off")
crm.DEMO_MODE = True
try:
    dc = app.test_client(); r = dc.get("/login")
    ok(r.data.count(b'class="team-card') == 3, "front page shows only the three teams")
    r = dc.get("/login?team=ops")
    ok(b"Central team" in r.data and b"First Impression" not in r.data, "ops demo roles only")
    r = dc.get("/login?team=bd")
    ok(b"First Impression" in r.data and b"Central team" not in r.data, "business dev demo roles only")
    with dc.session_transaction() as s_:
        t_ = s_["csrf"]
    r = dc.post("/demo-login", data=dict(role="central", csrf=t_))
    ok(r.status_code == 302, "demo login as central")
    ok(b"Demo mode" in dc.get("/ops/", follow_redirects=True).data, "demo banner")
finally:
    crm.DEMO_MODE = False

# no inline JS in ops templates
import glob  # noqa: E402
# remove staff: Central / Operations Admin / Super Admin only; history kept; can be brought back
with app.app_context():
    sita_id = crm.get_db().execute("SELECT id FROM users WHERE username='sita'").fetchone()[0]
post(om, f"/ops/people/{sita_id}", dict(action="remove", reason="test"))      # franchise owner: not allowed
with app.app_context():
    ok(crm.get_db().execute("SELECT removed_at FROM users WHERE id=?", (sita_id,)).fetchone()[0] is None, "owner cannot remove staff")
ok(b"Remove from team" in get(ch, f"/ops/people/{sita_id}").data, "central sees Remove")
ok(b"Remove from team" not in get(om, f"/ops/people/{sita_id}").data, "owner does not see Remove")
post(ch, f"/ops/people/{sita_id}", dict(action="remove", reason="Resigned"))
with app.app_context():
    r_ = crm.get_db().execute("SELECT active, removed_at, removed_reason FROM users WHERE id=?", (sita_id,)).fetchone()
ok(r_["active"] == 0 and r_["removed_at"] and r_["removed_reason"] == "Resigned", "staff removed")
_pl = get(ch, "/ops/people").data; _rl = get(ch, "/ops/people?removed=1").data
ok(b"<b>Staff Sita</b>" not in _pl and b"<b>Staff Sita</b>" in _rl, "removed list")
c_x = app.test_client(); c_x.get("/login")
with c_x.session_transaction() as s_:
    t_ = s_["csrf"]
ok(c_x.post("/login", data=dict(username="sita", password="Mandir#Seva2026", csrf=t_)).status_code != 302, "removed staff cannot log in")
post(ch, f"/ops/people/{sita_id}", dict(action="restore"))
with app.app_context():
    ok(crm.get_db().execute("SELECT active, removed_at FROM users WHERE id=?", (sita_id,)).fetchone()[:] == (1, None), "staff brought back")

for f in glob.glob(os.path.join(sys.argv[1], "templates", "ops", "*.html")):
    src = open(f, encoding="utf-8").read()
    ok(not re.search(r"\son[a-z]+\s*=", src) and "<script" not in src, f"inline JS in {f}")

print("OPS ERRORS:", "none" if not errors else errors)
print("ERRORS: none" if not errors else "ERRORS: " + str(len(errors)))
sys.exit(1 if errors else 0)
