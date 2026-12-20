import os, re, sys, io, json
os.environ.setdefault("CRM_INITIAL_ADMIN_PASSWORD", "admin123")
os.environ.setdefault("CRM_BACKUP_HOURS", "0")
os.environ.setdefault("CRM_SHEET_SCHEDULER", "0")
sys.path.insert(0, sys.argv[1])
import app as crm
import seed_demo
seed_demo.main()
app = crm.app
errors = []

def client_for(username, password):
    c = app.test_client()
    c.get("/login")
    with c.session_transaction() as s:
        tok = s.get("csrf")
    r = c.post("/login", data=dict(username=username, password=password, csrf=tok))
    assert r.status_code == 302, (username, r.status_code, r.data[:300])
    c.get("/sop")
    with c.session_transaction() as s:
        tok = s.get("csrf")
    return c, tok

def check(c, url, who, expect=200):
    r = c.get(url)
    if r.status_code != expect:
        errors.append(f"{who} {url} -> {r.status_code}")
        if r.status_code == 500:
            pass
    return r

app.config["PROPAGATE_EXCEPTIONS"] = True
pages = ["/", "/leads", "/leads?view=unassigned", "/leads?view=due", "/leads?phase=won", "/pipeline", "/transfers",
         "/partners", "/reports", "/team", "/team/1", "/import", "/sop", "/leads/new", "/api/alerts",
         "/export/leads", "/export/calls", "/export/payments", "/partners?show=Fully+paid"]
# first login with the initial password is forced to change it
_c = app.test_client(); _c.get("/login")
with _c.session_transaction() as _s: _t = _s["csrf"]
_r = _c.post("/login", data=dict(username="admin", password="admin123", csrf=_t)); assert _r.status_code == 302
assert "/account/password" in _c.get("/").location
assert _c.get("/leads").status_code == 302
_c.get("/account/password")
with _c.session_transaction() as _s: _t = _s["csrf"]
_r = _c.post("/account/password", data=dict(csrf=_t, current="admin123", password="short", password2="short"))
assert b"at least 8" in _r.data, (_r.status_code, _r.location, re.findall(rb"flash[^<]*<", _r.data))
_r = _c.post("/account/password", data=dict(csrf=_t, current="admin123", password="Divya#Owner2027", password2="Divya#Owner2027"))
assert _r.status_code == 302, _r.data[-400:]
ADMIN_PW = "Divya#Owner2027"
admin, atok = client_for("admin", ADMIN_PW)
for p in pages:
    check(admin, p, "admin")
for lid in range(1, 47):
    check(admin, f"/leads/{lid}", "admin")
    check(admin, f"/leads/{lid}/edit", "admin")
for uid in range(2, 7):
    check(admin, f"/team/{uid}", "admin")

pooja, ptok = client_for("pooja", "demo123")
for p in ["/", "/leads", "/leads?view=new", "/leads?view=followup", "/leads?view=retry", "/leads?view=active",
          "/leads?view=done", "/leads?view=closed", "/pipeline", "/partners", "/sop", "/training", "/training/company",
          "/api/alerts"]:
    check(pooja, p, "pooja")
for p in ["/team", "/reports", "/transfers", "/import", "/export/leads", "/leads/new", "/team-activity"]:
    check(pooja, p, "pooja", 403)

neha, ntok = client_for("neha", "demo123")
for p in ["/", "/leads", "/leads?view=overview", "/leads?view=done", "/pipeline", "/partners", "/sop", "/api/alerts",
          "/team-activity", "/field", "/transcripts"]:
    check(neha, p, "neha")
check(neha, "/leads/new", "neha", 403)

sneha, stok = client_for("sneha", "demo123")
r = sneha.get("/")
assert r.status_code == 302 and "/training" in r.headers["Location"], r.headers
check(sneha, "/training", "sneha")
r = sneha.get("/training/quiz"); assert r.status_code == 302
for key in __import__("training").MODULE_KEYS:
    check(sneha, f"/training/{key}", "sneha")
    sneha.post(f"/training/{key}", data=dict(csrf=stok))
r = check(sneha, "/training/quiz", "sneha")
import training as T
# fail first
bad = {f"q{i}": q[1][1] for i, q in enumerate(T.QUIZ)}; bad["csrf"] = stok
r = sneha.post("/training/quiz", data=bad); assert b"Almost there" in r.data
good = {f"q{i}": q[1][q[2]] for i, q in enumerate(T.QUIZ)}; good["csrf"] = stok
r = sneha.post("/training/quiz", data=good); assert b"You passed" in r.data
r = sneha.get("/"); assert r.status_code == 200, "sneha unlocked"

# ---- workflow: admin adds lead, allots to pooja, pooja calls busy, then connected+transfer
r = admin.post("/leads/new", data=dict(csrf=atok, name="Test Lead", phone="+91 99999 00001", city="Jaipur"))
new_id = int(r.headers["Location"].rsplit("/", 1)[1])
r = admin.post("/leads/new", data=dict(csrf=atok, name="Dup", phone="9999900001"))
assert b"already belongs" in r.data
admin.post("/leads/assign", data=dict(csrf=atok, ids=[str(new_id)], to=str(crm_id := 2)))
with app.app_context():
    db = crm.get_db()
    pid = db.execute("SELECT id FROM users WHERE username='pooja'").fetchone()[0]
    admin.post("/leads/assign", data=dict(csrf=atok, ids=[str(new_id)], to=str(pid)))
    assert db.execute("SELECT stage1_owner_id FROM leads WHERE id=?", (new_id,)).fetchone()[0] == pid
r = pooja.post(f"/leads/{new_id}/call", data=dict(csrf=ptok, result="Busy"))
assert r.status_code == 302
with app.app_context():
    row = crm.get_db().execute("SELECT * FROM leads WHERE id=?", (new_id,)).fetchone()
    assert row["call_count"] == 1 and row["retry_count"] == 1 and row["status"] == "Trying to reach", dict(row)
    print("after busy: next", row["next_action_at"], "now", crm.now_str())
# call recording is off until an admin switches it on for the person
assert pooja.get("/recording-access").status_code == 403
r = admin.get("/recording-access"); assert r.status_code == 200 and b"Timer only" in r.data
r = admin.post("/recording-access", data=dict(csrf=atok, on=[str(pid)])); assert r.status_code == 302
with app.app_context():
    assert crm.get_db().execute("SELECT can_record FROM users WHERE id=?", (pid,)).fetchone()[0] == 1
audio = (io.BytesIO(b"\x1aE\xdf\xa3fakewebm"), "call.webm", "audio/webm")
r = pooja.post(f"/leads/{new_id}/call", headers={"X-Requested-With": "fetch"}, content_type="multipart/form-data",
               data=dict(csrf=ptok, result="Connected", duration_sec="185", temperature="Premium", budget="5 Lakh+",
                         has_location="1", funds_ready="1", has_vr="0", has_station="1", summary="Great call",
                         status="__transfer", transfer_note="Hot lead, temple location", next_date=crm.add_days(1),
                         next_time="16:00", next_type="Google Meet",
                         transcript=json.dumps([{"t": 2, "text": "namaste"}]), audio=audio))
assert r.status_code == 200 and r.json["ok"], r.data
with app.app_context():
    db = crm.get_db()
    row = db.execute("SELECT * FROM leads WHERE id=?", (new_id,)).fetchone()
    assert row["phase"] == "transfer" and row["call_count"] == 2 and row["retry_count"] == 0 and row["temperature"] == "Premium"
    call = db.execute("SELECT * FROM calls WHERE lead_id=? ORDER BY id DESC", (new_id,)).fetchone()
    assert call["recording"] and call["transcript"] and call["attempt_no"] == 2 and call["duration_sec"] == 185
    rec_call = call["id"]
r = pooja.get(f"/recordings/{rec_call}"); assert r.status_code == 200, r.status_code
# switched off again: the timer and times are saved, audio and transcript are ignored
admin.post("/recording-access", data=dict(csrf=atok))
admin.post("/leads/new", data=dict(csrf=atok, name="Timer Lead", phone="9999900077", city="Pune"))
with app.app_context():
    tl = crm.get_db().execute("SELECT id FROM leads WHERE phone='9999900077'").fetchone()[0]
admin.post("/leads/assign", data=dict(csrf=atok, ids=[str(tl)], to=str(pid)))
assert b'data-record="0"' in pooja.get(f"/leads/{tl}").data
r = pooja.post(f"/leads/{tl}/call", headers={"X-Requested-With": "fetch"}, content_type="multipart/form-data",
               data=dict(csrf=ptok, result="Connected", summary="timer only check", duration_sec="42", status="Follow-up",
                         transcript=json.dumps([{"t": 1, "text": "secret"}]),
                         audio=(io.BytesIO(b"\x1aE\xdf\xa3fakewebm"), "call.webm", "audio/webm")))
assert r.status_code == 200 and r.json["ok"], r.data
with app.app_context():
    c2 = crm.get_db().execute("SELECT recording, transcript, duration_sec, started_at FROM calls WHERE lead_id=? ORDER BY id DESC", (tl,)).fetchone()
    assert c2["duration_sec"] == 42 and c2["started_at"], dict(c2)
    assert c2["recording"] is None and not c2["transcript"], dict(c2)
r = pooja.get(f"/calls/{rec_call}/transcript"); assert r.status_code == 200 and b"namaste" in r.data
r = pooja.get(f"/calls/{rec_call}/transcript?download=1"); assert b"namaste" in r.data and r.headers["Content-Disposition"].startswith("attachment")
r = pooja.get("/transcripts?q=namaste"); assert r.status_code == 200 and b"namaste" in r.data
# storage clean-up removes old audio but keeps the call and its transcript
with app.app_context():
    crm.get_db().execute("UPDATE calls SET created_at='2020-01-01 10:00:00' WHERE id=?", (rec_call,)); crm.get_db().commit()
assert pooja.get("/admin/storage").status_code == 403
r = admin.post("/admin/storage", data=dict(csrf=atok, action="recordings", value="30", confirm="yes")); assert r.status_code == 302
with app.app_context():
    row = crm.get_db().execute("SELECT recording, transcript FROM calls WHERE id=?", (rec_call,)).fetchone()
    assert row["recording"] is None and "namaste" in row["transcript"], dict(row)
assert pooja.get(f"/calls/{rec_call}/transcript").status_code == 200
# Google Sheets: connect, first sync adds new leads, second sync adds nothing, phones never doubled
import sheets  # noqa: E402
ROWS = [["Name", "Mobile", "City"], ["Sheet Lead One", "98765 11111", "Pune"], ["Sheet Lead Two", "9876522222", "Nashik"],
        ["No Phone", "", "Goa"]]
sheets.fetch_csv = lambda link: [list(r) for r in ROWS]
assert pooja.get("/sheets").status_code == 403
r = admin.post("/sheets", data=dict(csrf=atok, action="add", name="Website", url="https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789/edit", target="leads", allot="even", every_min="60"))
assert r.status_code == 302
with app.app_context():
    d = crm.get_db()
    n1 = d.execute("SELECT COUNT(*) FROM leads WHERE phone IN ('9876511111','9876522222')").fetchone()[0]
    owner = d.execute("SELECT stage1_owner_id FROM leads WHERE phone='9876511111'").fetchone()[0]
    sid = d.execute("SELECT id FROM sheet_sources WHERE name='Website'").fetchone()[0]
assert n1 == 2 and owner, (n1, owner)
ROWS.append(["Sheet Lead Three", "9876533333", "Surat"])
admin.post("/sheets", data=dict(csrf=atok, action="sync", sid=sid))
admin.post("/sheets", data=dict(csrf=atok, action="sync", sid=sid))
with app.app_context():
    assert crm.get_db().execute("SELECT COUNT(*) FROM leads WHERE phone IN ('9876511111','9876522222','9876533333')").fetchone()[0] == 3
# choose tabs, heading row, rows and columns
TABS = {"0": [["Old list"], ["x", "9000000001"]],
        "7": [["Title row"], ["Junk", "Name", "Mobile", "City"], ["", "Tab Lead A", "9811100001", "Agra"],
              ["", "Tab Lead B", "9811100002", "Kota"], ["", "Tab Lead C", "9811100003", "Ajmer"]],
        "9": [["Name", "Mobile"], ["Tab Lead D", "9811100004"]]}
sheets.list_tabs = lambda url: [dict(gid="0", name="Sheet1"), dict(gid="7", name="Leads Dec"), dict(gid="9", name="Sheet3")]
sheets.fetch_csv = lambda link: [list(r) for r in TABS[link.rsplit("gid=", 1)[1]]]
U = "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789/edit#gid=7"
r = admin.get("/sheets/setup", query_string=dict(url=U, name="Dec")); assert r.status_code == 200 and b"Leads Dec" in r.data
r = admin.post("/sheets/setup", data=dict(csrf=atok, action="preview", url=U, name="Dec", tab=["7", "9"], header_row="2",
                                          first_row="3", last_row="4", col_from="B", col_to="D", target="leads"))
assert r.status_code == 200 and b"Tab Lead A" in r.data and b"Tab Lead B" in r.data and b"Tab Lead C" not in r.data, r.data[:300]
assert b"Add 2 leads &amp; connect" in r.data and b"Which column is which?" in r.data
r = admin.post("/sheets/setup", data=dict(csrf=atok, action="save", url=U, name="Dec", tab=["7"], header_row="2",
                                          first_row="3", last_row="4", col_from="B", col_to="D", target="leads", every_min="0"))
assert r.status_code == 302
with app.app_context():
    got = {r_[0] for r_ in crm.get_db().execute("SELECT phone FROM leads WHERE phone LIKE '98111%'")}
    sid2 = crm.get_db().execute("SELECT id FROM sheet_sources WHERE name='Dec'").fetchone()[0]
assert got == {"9811100001", "9811100002"}, got          # row 5 is past the last row, tab Sheet3 not ticked
r = admin.post("/sheets/setup", data=dict(csrf=atok, action="save", sid=sid2, url=U, name="Dec", tab=["7", "9"], header_row="2",
                                          first_row="", last_row="", col_from="B", col_to="", target="leads", every_min="0"))
with app.app_context():
    got = {r_[0] for r_ in crm.get_db().execute("SELECT phone FROM leads WHERE phone LIKE '98111%'")}
assert got == {"9811100001", "9811100002", "9811100003"}, got   # Sheet3 has headings in row 1, so row 2 is a heading there
# one-click import: every tab, headings found under a title row, each tab its own list, extra columns kept in notes
QT = {"0": [["Delhi enquiries - Dec"], [], ["Name", "Mobile", "City", "Preferred Temple"], ["Quick One", "9822200001", "Delhi", "Kedarnath"]],
      "5": [["Name", "Phone"], ["Quick Two", "9822200002"], ["Quick Three", "9822200003"]]}
sheets.list_tabs = lambda url: [dict(gid="0", name="Delhi"), dict(gid="5", name="Walk-ins")]
sheets.fetch_csv = lambda link: [list(r) for r in QT[link.rsplit("gid=", 1)[1]]]
QU = "https://docs.google.com/spreadsheets/d/1QuickQuickQuickQuickQuick0123456789/edit"
r = admin.post("/sheets/setup", data=dict(csrf=atok, action="quick", url=QU, name="Quick", target="leads", allot="none", sync_at="08:30"))
assert r.status_code == 302
with app.app_context():
    d = crm.get_db()
    got = {r_["phone"]: (r_["batch"], r_["notes"]) for r_ in d.execute("SELECT phone, batch, notes FROM leads WHERE phone LIKE '98222%'")}
    qs = d.execute("SELECT * FROM sheet_sources WHERE name='Quick'").fetchone()
assert got["9822200001"][0] == "Quick · Delhi" and "Preferred Temple: Kedarnath" in (got["9822200001"][1] or ""), got
assert got["9822200002"][0] == "Quick · Walk-ins" and len(got) == 3, got
assert qs["every_min"] == 1440 and qs["sync_at"] == "08:30" and qs["split_tabs"] == 1, dict(qs)
r = admin.get("/sheets"); assert b"Quick \xc2\xb7 Walk-ins" in r.data and b"every day at 8:30 am" in r.data
r = admin.get("/leads"); assert b"Lists by sheet" in r.data and b"Walk-ins" in r.data
r = admin.post("/sheets/setup", data=dict(csrf=atok, action="choose", url=QU, name="Quick"))
assert r.status_code == 302 and "/sheets/setup?" in r.headers["Location"]
# per-tab list name and caller
r = admin.post("/sheets/setup", data=dict(csrf=atok, action="save", sid=qs["id"], url=QU, name="Quick", target="leads",
                                          tab=["0", "5"], header_row="-1", split="1", list_5="Walk-in desk", allot_5=str(pid),
                                          every_min="1440", sync_at="08:30"))
assert r.status_code == 302
QT["5"].append(["Quick Four", "9822200004"])
admin.post("/sheets", data=dict(csrf=atok, action="sync", sid=qs["id"]))
with app.app_context():
    row = crm.get_db().execute("SELECT batch, stage1_owner_id FROM leads WHERE phone='9822200004'").fetchone()
assert row["batch"] == "Walk-in desk" and row["stage1_owner_id"] == pid, dict(row)
# daily clock: due once the time has passed, synced once, then not due again that day; admins get a pop-up
QT["0"].append(["Quick Five", "9822200005", "Noida", "Badrinath"])
with app.app_context():
    d = crm.get_db()
    d.execute("UPDATE sheet_sources SET sync_at='00:00', last_auto=NULL WHERE id=?", (qs["id"],)); d.commit()
    assert qs["id"] in sheets.due_sources(d)
    assert sheets.run_due() >= 1
    assert qs["id"] not in sheets.due_sources(d)
    assert d.execute("SELECT batch FROM leads WHERE phone='9822200005'").fetchone()[0] == "Quick · Delhi"
    d.execute("UPDATE sheet_sources SET sync_at='23:59' WHERE id=?", (qs["id"],)); d.execute("UPDATE sheet_sources SET last_auto=NULL WHERE id=?", (qs["id"],)); d.commit()
    import datetime as _dt
    if crm.now().strftime("%H:%M") < "23:59":
        assert qs["id"] not in sheets.due_sources(d)          # not yet time today
r = admin.get("/api/alerts"); assert r.status_code == 200 and "Quick: 1 new lead added" in json.dumps(r.get_json(), ensure_ascii=False), r.get_json().get("pop")
r = admin.get("/sheets"); assert b"Daily sync report" in r.data and b"Quick \xc2\xb7 Delhi: 1" in r.data
# online Excel: OneDrive / SharePoint / Google Drive links, worksheets are tabs
for good in ("https://1drv.ms/x/c/abc123/EXAMPLE", "https://contoso.sharepoint.com/:x:/s/team/EabcDEF?e=xyz",
             "https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQrStUvWxYz012345/view?usp=sharing",
             "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOpQrStUvWxYz012345/edit?usp=sharing&ouid=1&rtpof=true&sd=true"):
    assert sheets.link_kind(good) == "excel", good
for bad in ("https://example.com/a.xlsx", "http://1drv.ms/x/abc", "https://evil.sharepoint.com.example.com/x", "file:///etc/passwd"):
    try:
        sheets.link_kind(bad); raise AssertionError(bad)
    except ValueError:
        pass
assert sheets._host_ok("https://x.files.1drv.com/y") and not sheets._host_ok("http://169.254.169.254/") and not sheets._host_ok("https://evil.com/")
assert "download=1" in sheets._excel_download_urls("https://contoso.sharepoint.com/:x:/s/team/Eabc?e=xyz")[0]
sheets.fetch_workbook = lambda url: [("Jan", [["Name", "Phone", "Remark"], ["Xl One", "9833300001", "call after 6"]]),
                                     ("Feb", [["Name", "Phone"], ["Xl Two", "9833300002"]])]
r = admin.post("/sheets/setup", data=dict(csrf=atok, action="quick", url="https://1drv.ms/x/c/abc123/EXAMPLE", name="", target="leads"))
assert r.status_code == 302
with app.app_context():
    got = {r_["phone"]: (r_["batch"], r_["source"], r_["notes"]) for r_ in crm.get_db().execute("SELECT phone, batch, source, notes FROM leads WHERE phone LIKE '98333%'")}
assert got["9833300001"][0] == "Excel file · Jan" and got["9833300002"][0] == "Excel file · Feb", got
assert got["9833300001"][1] == "Excel file" and "Remark: call after 6" in got["9833300001"][2], got
r = admin.get("/sheets/setup", query_string=dict(url="https://1drv.ms/x/c/abc123/EXAMPLE")); assert r.status_code == 200 and b"Excel file" in r.data and b"Xl One" in r.data
# check page: leads shown as they will look, tidy format, sheet order, untick one, remap a column, origin + title
CT = {"3": [["Client", "Contact No.", "City", "Temple"], ["RAVI KUMAR", "9844400001", "PUNE", "Kedarnath"],
            ["sunita devi", "9844400002", "nashik", ""], ["Dont Want", "9844400003", "Goa", ""], ["Zed Last", "9844400004", "Agra", ""]]}
CU = "https://docs.google.com/spreadsheets/d/1CheckCheckCheckCheckCheck0123456789/edit"
sheets.list_tabs = lambda url: [dict(gid="3", name="Enquiries")]
sheets.fetch_csv = lambda link: [list(r_) for r_ in CT[link.rsplit("gid=", 1)[1]]]
sheets._titles[CU] = "Website Leads 2026"
r = admin.post("/sheets/setup", data=dict(csrf=atok, action="choose", url=CU))
r = admin.get(r.headers["Location"]); body = r.data.decode()
assert r.status_code == 200 and 'value="Website Leads 2026"' in body, body[:500]      # the sheet's own name
assert "Ravi Kumar" in body and "Sunita Devi" in body and "Temple: Kedarnath" in body and "Add 4 leads" in body
assert body.index("Ravi Kumar") < body.index("Sunita Devi") < body.index("Zed Last")     # sheet order
from urllib.parse import quote
with app.app_context():
    keys = {r_["phone"]: r_["key"] for r_ in sheets.prepare_tab(CT["3"], sheets.settings_of(dict(header_row=-1)), None)["records"]}
form = dict(csrf=atok, action="save", url=CU, name="Website Leads 2026", target="leads", allot="none", every_min="1440",
            sync_at="09:00", header_row="-1", tab=["3"], shown_3="1", split="1", cols_3="4",
            pick_3=[keys["9844400001"], keys["9844400002"], keys["9844400004"]])
for i, (k, ch) in enumerate([("client", "name"), ("contact no.", "phone"), ("city", "city"), ("temple", "+notes")]):
    form[f"key_3_{i}"] = k; form[f"map_3_{i}"] = ch
r = admin.post("/sheets/setup", data=form); assert r.status_code == 302
with app.app_context():
    d = crm.get_db()
    rows_ = d.execute("SELECT id, name, phone, city, origin, batch FROM leads WHERE phone LIKE '984440%' ORDER BY id").fetchall()
    cs = d.execute("SELECT * FROM sheet_sources WHERE name='Website Leads 2026'").fetchone()
assert [r_["phone"] for r_ in rows_] == ["9844400001", "9844400002", "9844400004"], [dict(x) for x in rows_]   # unticked one left out, order kept
assert rows_[0]["name"] == "Ravi Kumar" and rows_[0]["city"] == "Pune" and rows_[1]["name"] == "Sunita Devi"
assert rows_[0]["origin"] == "Google Sheet “Website Leads 2026”, tab “Enquiries” · row 2", rows_[0]["origin"]
assert rows_[0]["batch"] == "Website Leads 2026"
admin.post("/sheets", data=dict(csrf=atok, action="sync", sid=cs["id"]))       # the unticked lead stays out on later syncs
with app.app_context():
    assert crm.get_db().execute("SELECT COUNT(*) FROM leads WHERE phone='9844400003'").fetchone()[0] == 0
r = admin.get(f"/leads/{rows_[0]['id']}"); assert "row 2".encode() in r.data and b"Website Leads 2026" in r.data
r = admin.get("/leads?batch=Website+Leads+2026&view=all"); b_ = r.data.decode()
assert b_.index("Ravi Kumar") < b_.index("Sunita Devi") < b_.index("Zed Last")
# remap: say column C is the name (wrong on purpose) and the preview shows it
r = admin.post("/sheets/setup", data=dict(csrf=atok, sid=cs["id"], url=CU, name="Website Leads 2026", target="leads", tab=["3"],
                                          header_row="-1", cols_3="4", key_3_0="client", map_3_0="+notes", key_3_1="contact no.",
                                          map_3_1="phone", key_3_2="city", map_3_2="name", key_3_3="temple", map_3_3="-"))
assert r.status_code == 200 and b"<b>Pune</b>" in r.data and b"Client: RAVI KUMAR" in r.data and b"Added before" in r.data
# row check: every row accounted for, with the lead number it became
CT["3"] += [["No Number", "", "Goa", ""], ["Ravi Again", "9844400001", "Pune", ""], ["Brand New", "9844400005", "Agra", ""],
            ["Bad Num", "12345", "Agra", ""], ["", "", "", ""]]
with app.app_context():
    d = crm.get_db()
    d.execute("INSERT INTO leads (name, phone, batch, created_at, updated_at) VALUES ('Old Lead','9844400006','Old list',?,?)", (crm.now_str(), crm.now_str()))
    d.commit()
CT["3"].append(["Old Lead", "9844400006", "Delhi", ""])
r = admin.get(f"/sheets/{cs['id']}/rows"); b_ = r.data.decode()
assert r.status_code == 200 and f'#{rows_[0]["id"]}' in b_, b_[:400]
for txt in ("In the CRM", "Left out (unticked)", "No phone number", "Repeated in the sheet", "same phone as row 2",
            "Not added yet: new row", "Phone number not valid", "Was already in the CRM", "list “Old list”"):
    assert txt in b_, txt
assert "<b>9</b><span>rows in the sheet</span>" in b_.replace("\n", ""), b_[b_.find("rc-total"):b_.find("rc-total") + 200]
r = admin.get(f"/sheets/{cs['id']}/rows?csv=1"); assert r.status_code == 200 and "Brand New" in r.data.decode("utf-8-sig") and "Lead no." in r.data.decode("utf-8-sig")
assert pooja.get(f"/sheets/{cs['id']}/rows").status_code in (302, 403)
r = admin.get(f"/sheets/{cs['id']}/rows?only=new"); assert "Brand New" in r.data.decode() and "Sunita Devi" not in r.data.decode()
r = admin.get("/leads?view=all"); assert f'#{rows_[0]["id"]}</span>'.encode() in r.data
# Facebook / Instagram lead-ad layout: technical id columns left out, question labels readable, platform -> source
META = [["id", "created_time", "ad_id", "ad_name", "campaign_id", "campaign_name", "form_id", "is_organic", "platform",
         "what_is_your_investment_budget?", "full_name", "phone_number", "email", "city", "lead_status"],
        ["l:120345", "2026-12-10T10:22:33+05:30", "ag:1", "Ad 1", "c:1", "Campaign 1", "f:9", "false", "ig", "10-15_lakh",
         "MEENA IYER", "p:+919855500001", "m@x.com", "chennai", "CREATED"]]
with app.app_context():
    rec = sheets.prepare_tab(META, sheets.settings_of(dict(header_row=-1)), None)["records"][0]
assert rec["name"] == "Meena Iyer" and rec["phone"] == "9855500001" and rec["city"] == "Chennai" and rec["source"] == "Instagram", rec
assert "What is your investment budget?: 10-15 lakh" in rec["notes"] and "Campaign name: Campaign 1" in rec["notes"], rec["notes"]
assert "l:120345" not in rec["notes"] and "ag:1" not in rec["notes"] and "Created time: 2026-12-10 10:22" in rec["notes"], rec["notes"]
# a copied sheet where the date, name and city columns have no heading, and "Place They Manage" holds form answers
C1 = [["", "", "Phone Number", "Place They Manage", "", "Remarks"],
      ["2026-11-27", "DHIRENDRA TANWAR", "917737560987", "temple_/_trust", "Osian, Jodhpur", ""],
      ["2026-11-27", "Mukul Gupta", "918882245805", "tourist_spot", "Varanasi", ""],
      ["2026-11-28", "Mahen Patel", "919928007188", "shop_/_mall", "Ahemdabad", ""],
      ["2026-11-28", "Sachin", "919252774775", "hotel_/_resort", "Pushkar", ""]]
with app.app_context():
    recs = sheets.prepare_tab(C1, sheets.settings_of(dict(header_row=-1)), None)["records"]
assert [r_["name"] for r_ in recs] == ["Dhirendra Tanwar", "Mukul Gupta", "Mahen Patel", "Sachin"], [r_["name"] for r_ in recs]
assert recs[0]["city"] == "Osian, Jodhpur" and recs[0]["location_type"] == "Temple" and recs[2]["location_type"] == "Mall / Market", recs[0]
assert "Date: 2026-11-27" in recs[0]["notes"], recs[0]["notes"]
# bulk delete: ticked leads, then a whole list
with app.app_context():
    d_ = crm.get_db()
    one = d_.execute("SELECT id FROM leads WHERE phone='9811100001'").fetchone()[0]
assert pooja.post("/leads/delete", data=dict(csrf=ptok, ids=[str(one)])).status_code in (302, 403)
with app.app_context():
    assert crm.get_db().execute("SELECT COUNT(*) FROM leads WHERE id=?", (one,)).fetchone()[0] == 1   # callers cannot delete
r = admin.post("/leads/delete", data=dict(csrf=atok, ids=[str(one)])); assert r.status_code == 302
r = admin.get("/leads?batch=Dec"); assert b"Delete this whole list" in r.data
r = admin.post("/leads/delete", data=dict(csrf=atok, delete_batch="Dec")); assert r.status_code == 302
with app.app_context():
    assert crm.get_db().execute("SELECT COUNT(*) FROM leads WHERE phone LIKE '98111%'").fetchone()[0] == 0
r = admin.post("/sheets", data=dict(csrf=atok, action="add", name="Bad", url="https://example.com/x", target="leads"))
with app.app_context():
    assert crm.get_db().execute("SELECT COUNT(*) FROM sheet_sources WHERE name='Bad'").fetchone()[0] == 0

r = pooja.post(f"/leads/{new_id}/call", data=dict(csrf=ptok, result="Connected")); assert r.status_code in (302, 403)
with app.app_context():
    assert crm.get_db().execute("SELECT call_count FROM leads WHERE id=?", (new_id,)).fetchone()[0] == 2
check(pooja, f"/leads/{new_id}", "pooja")       # can still view after transfer
check(admin, "/transfers", "admin")
with app.app_context():
    nid = crm.get_db().execute("SELECT id FROM users WHERE username='neha'").fetchone()[0]
admin.post("/transfers", data=dict(csrf=atok, lead_id=new_id, user_id=nid))
r = neha.post(f"/leads/{new_id}/call", data=dict(csrf=ntok, result="Connected", status="__won",
              deal_model="Model 02 – ₹5 Lakh (7 VR + 7 chairs)", deal_value="", booking_amount="100000", booking_mode="UPI"))
assert r.status_code == 302, r.data[:500]
with app.app_context():
    row = crm.get_db().execute(crm.LEAD_SELECT + " WHERE l.id=?", (new_id,)).fetchone()
    assert row["phase"] == "won" and row["deal_value"] == 500000 and row["paid"] == 100000, dict(row)
neha.post(f"/leads/{new_id}/payments", data=dict(csrf=ntok, amount="400000", mode="Bank transfer"))
neha.post(f"/leads/{new_id}/checklist", data=dict(csrf=ntok, done=["agreement", "vr"]))
with app.app_context():
    row = crm.get_db().execute(crm.LEAD_SELECT + " WHERE l.id=?", (new_id,)).fetchone()
    assert crm.payment_status(row) == "Fully paid"
check(neha, f"/leads/{new_id}", "neha"); check(pooja, f"/leads/{new_id}", "pooja"); check(admin, "/partners", "admin")
# neha can't act on another closer's lead
with app.app_context():
    other = crm.get_db().execute("SELECT id FROM leads WHERE phase='stage2' AND stage2_owner_id<>?", (nid,)).fetchone()[0]
before = None
with app.app_context():
    before = crm.get_db().execute("SELECT call_count FROM leads WHERE id=?", (other,)).fetchone()[0]
r = neha.post(f"/leads/{other}/call", data=dict(csrf=ntok, result="Busy"))
with app.app_context():
    assert crm.get_db().execute("SELECT call_count FROM leads WHERE id=?", (other,)).fetchone()[0] == before
# csrf required
r = admin.post("/team", data=dict(full_name="X", username="xx1", password="secret1", role="stage1"))
assert r.status_code == 302
with app.app_context():
    assert not crm.get_db().execute("SELECT 1 FROM users WHERE username='xx1'").fetchone()
# team create + login + training gate
admin.post("/team", data=dict(csrf=atok, full_name="New Caller", username="newbie", password="secret1", role="stage1"))
with app.app_context(): assert not crm.get_db().execute("SELECT 1 FROM users WHERE username='newbie'").fetchone()
admin.post("/team", data=dict(csrf=atok, full_name="New Caller", username="newbie", password="Caller#Fresh29", role="stage1"))
nb, nbt = client_for("newbie", "Caller#Fresh29")
assert nb.get("/leads").status_code == 302
# import: upload -> review -> create list -> allot
IMP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
def do_import(path, name, batch, allot="even", expect_min=1):
    raw = open(path, "rb").read()
    r = admin.post("/import", content_type="multipart/form-data", data=dict(csrf=atok, file=(io.BytesIO(raw), name)))
    assert r.status_code == 302 and "/import/" in r.location, (name, r.status_code, r.data[-600:])
    rv = admin.get(r.location); assert rv.status_code == 200, (name, rv.status_code)
    picks = re.findall(rb'name="pick" value="(\d+)" class="pick" checked', rv.data)
    names = re.findall(rb'<td><b>([^<]+)</b>', rv.data)
    print(name, "picks", len(picks), [n.decode() for n in names][:6])
    assert len(picks) >= expect_min, rv.data[-1500:]
    r2 = admin.post(r.location, data=dict(csrf=atok, action="import", pick=[p.decode() for p in picks],
                                         batch=batch, source="Event / Expo", allot=allot))
    assert r2.status_code == 302, r2.status_code
    with app.app_context():
        rows = crm.get_db().execute("SELECT name, phone, city, stage1_owner_id AS owner_id, source FROM leads WHERE batch=?", (batch,)).fetchall()
    print("  ->", [(x["name"], x["phone"], x["city"], x["owner_id"], x["source"]) for x in rows])
    assert len(rows) == len(picks)
    return rows, rv
rows, _ = do_import(os.path.join(sys.argv[1], "sample_leads.csv"), "sample_leads.csv", "CSV list", expect_min=5)
assert all(x["owner_id"] for x in rows)
rows, rv = do_import(os.path.join(IMP, "list.pdf"), "list.pdf", "PDF text", allot="none", expect_min=3)
assert b"repeated in this file" in rv.data or b"repeated" in rv.data
assert not any(x["owner_id"] for x in rows)
do_import(os.path.join(IMP, "table.pdf"), "table.pdf", "PDF table", expect_min=3)
do_import(os.path.join(IMP, "noheader.xlsx"), "noheader.xlsx", "XLSX", expect_min=2)
with app.app_context(): assert not crm.get_db().execute("SELECT 1 FROM leads WHERE phone='12345'").fetchone()
# re-upload csv -> all duplicates
raw = open(os.path.join(sys.argv[1], "sample_leads.csv"), "rb").read()
r = admin.post("/import", content_type="multipart/form-data", data=dict(csrf=atok, file=(io.BytesIO(raw), "a.csv")))
rv = admin.get(r.location); assert b'class="pick" checked' not in rv.data
# remap: mark first row as data
tok = r.location.rsplit("/", 1)[1]
r3 = admin.post(r.location, data=dict(csrf=atok, action="remap", col0="name", col1="phone"))
assert r3.status_code == 302
# bad file + member cannot import
r = admin.post("/import", content_type="multipart/form-data", data=dict(csrf=atok, file=(io.BytesIO(b"\x00\x01junk"), "x.docx")))
assert r.status_code in (200, 302)
assert pooja.get("/import").status_code in (302, 403)
check(admin, "/import", "admin"); check(admin, "/leads?batch=PDF+text", "admin")
check(admin, "/leads?batch=PDF+text&view=unassigned", "admin")
assert b"Ramesh Patel" in admin.get("/leads?batch=PDF+text").data
# ---------------- SOP editing ----------------
check(admin, "/sop/manage", "admin"); check(admin, "/sop/section/company", "admin")
assert pooja.get("/sop/manage").status_code == 403
r = admin.post("/sop/section/company", data=dict(csrf=atok, action="preview", title="Know Divyanubhuti", minutes="8",
               goal="g", in_training="on", body="## Test heading\nZebra preview line\n- point one\nYou: hello"))
assert b"Zebra preview line" in r.data and b"not saved yet" in r.data
assert b"Zebra preview line" not in admin.get("/sop").data
r = admin.post("/sop/section/company", data=dict(csrf=atok, action="save", title="Know Divyanubhuti (new)", minutes="9",
               goal="g", in_training="on", body="## Test heading\nZebra saved line\n- point one\nYou: hello\nDo: a\nDon't: b\n| x | y |\n| 1 | 2 |\n> tip"))
assert r.status_code == 302
page = pooja.get("/sop").data
assert b"Zebra saved line" in page and b"Know Divyanubhuti (new)" in page
# add a custom training section
r = admin.post("/sop/manage", data=dict(csrf=atok, action="add", title="WhatsApp follow-ups", in_training="on"))
assert r.status_code == 302 and "/sop/section/custom-" in r.location
ckey = r.location.rsplit("/", 1)[1]
admin.post(f"/sop/section/{ckey}", data=dict(csrf=atok, action="save", title="WhatsApp follow-ups", minutes="3",
           goal="", in_training="on", body="Send the brochure on WhatsApp after the call."))
# upload: pdf to general, required video to the custom section, link, bad type
pdf = open(os.path.join(IMP, "table.pdf"), "rb").read()
r = admin.post("/sop/files/add", content_type="multipart/form-data",
               data=dict(csrf=atok, section_key="_general", title="Brochure", file=(io.BytesIO(pdf), "brochure.pdf")))
assert r.status_code == 302, r.status_code
fake_mp4 = b"\x00\x00\x00\x18ftypmp42" + b"0" * 5000
r = admin.post("/sop/files/add", content_type="multipart/form-data",
               data=dict(csrf=atok, section_key=ckey, title="Demo call video", required="on", file=(io.BytesIO(fake_mp4), "call.mp4")))
assert r.status_code == 302
admin.post("/sop/files/add", data=dict(csrf=atok, section_key=ckey, title="", url="https://youtu.be/dQw4w9WgXcQ"))
r = admin.post("/sop/files/add", content_type="multipart/form-data",
               data=dict(csrf=atok, section_key=ckey, title="x", file=(io.BytesIO(b"<script>alert(1)</script>"), "x.html")))
admin.post("/sop/files/add", data=dict(csrf=atok, section_key=ckey, url="javascript:alert(1)"))
with app.app_context():
    fl = crm.get_db().execute("SELECT * FROM sop_files ORDER BY id").fetchall()
print("sop files:", [(f["title"], f["kind"], f["section_key"][:7], f["required"]) for f in fl])
assert [f["kind"] for f in fl] == ["pdf", "video", "link"], [f["kind"] for f in fl]
pdf_id, vid_id, link_id = fl[0]["id"], fl[1]["id"], fl[2]["id"]
r = pooja.get(f"/sop/files/{pdf_id}"); assert r.status_code == 200 and r.mimetype == "application/pdf" and r.data == pdf
r = pooja.get(f"/sop/files/{vid_id}", headers={"Range": "bytes=0-99"}); assert r.status_code == 206 and len(r.data) == 100
assert b"youtube-nocookie.com/embed/dQw4w9WgXcQ" in pooja.get("/sop").data
assert b"Brochure" in pooja.get("/sop").data
# required gate for a trainee (newbie is untrained stage1)
assert nb.get(f"/training/{ckey}").status_code == 200
assert nb.get(f"/sop/files/{vid_id}").status_code == 200      # untrained users can watch
r = nb.post(f"/training/{ckey}", data=dict(csrf=nbt))
with app.app_context():
    uid = crm.get_db().execute("SELECT id FROM users WHERE username='newbie'").fetchone()[0]
    done = crm.get_db().execute("SELECT 1 FROM training_progress WHERE user_id=? AND module_key=?", (uid, ckey)).fetchone()
assert not done, "required video should block"
r = nb.post(f"/sop/files/{vid_id}/seen", headers={"X-CSRF": nbt, "X-Requested-With": "fetch"}); assert r.json["ok"]
r = nb.post(f"/training/{ckey}", data=dict(csrf=nbt)); assert r.status_code == 302
with app.app_context():
    assert crm.get_db().execute("SELECT 1 FROM training_progress WHERE user_id=? AND module_key=?", (uid, ckey)).fetchone()
assert b"1/" in admin.get(f"/sop/section/{ckey}").data   # seen counter
# file actions
admin.post(f"/sop/files/{link_id}/edit", data=dict(csrf=atok, action="up"))
admin.post(f"/sop/files/{link_id}/edit", data=dict(csrf=atok, action="save", title="Renamed video", note="n"))
admin.post(f"/sop/files/{vid_id}/edit", data=dict(csrf=atok, action="required"))
# section actions
admin.post("/sop/manage", data=dict(csrf=atok, action="up", key=ckey))
admin.post("/sop/manage", data=dict(csrf=atok, action="hide", key="objections"))
assert b'id="objections"' not in pooja.get("/sop").data
assert nb.get("/training/objections").status_code == 404
admin.post("/sop/manage", data=dict(csrf=atok, action="hide", key="objections"))
admin.post("/sop/manage", data=dict(csrf=atok, action="delete", key="company"))   # builtin: refused
admin.post("/sop/section/company", data=dict(csrf=atok, action="reset"))
assert b"Know Divyanubhuti" in pooja.get("/sop").data and b"Zebra saved line" not in pooja.get("/sop").data
check(admin, "/team", "admin"); check(nb, "/training", "newbie"); check(admin, "/sop/manage", "admin")
vpath = os.path.join(crm.SOP_DIR, fl[1]["stored"]); assert os.path.exists(vpath)
admin.post("/sop/manage", data=dict(csrf=atok, action="delete", key=ckey))
assert not os.path.exists(vpath)
with app.app_context():
    assert crm.get_db().execute("SELECT COUNT(*) FROM sop_files").fetchone()[0] == 1
print("SOP ok")
# ---------------- replace the entire SOP ----------------
def secs():
    with app.app_context():
        return [(r["key"], r["title"], r["in_training"], r["builtin"]) for r in
                crm.get_db().execute("SELECT * FROM sop_sections ORDER BY position, rowid")]
def file_section(fid):
    with app.app_context():
        return crm.get_db().execute("SELECT section_key FROM sop_files WHERE id=?", (fid,)).fetchone()[0]
check(admin, "/sop/replace", "admin"); assert pooja.get("/sop/replace").status_code == 403
r = admin.get("/sop/export.docx"); assert r.status_code == 200 and r.data[:2] == b"PK"
docx_bytes = r.data
r = admin.get("/sop/export.txt"); assert b"# Know Divyanubhuti" in r.data and b"Training: yes" in r.data
r = admin.post("/sop/files/add", content_type="multipart/form-data",
               data=dict(csrf=atok, section_key="script", title="Script PDF", file=(io.BytesIO(pdf), "s.pdf")))
with app.app_context():
    sfid = crm.get_db().execute("SELECT id FROM sop_files WHERE section_key='script'").fetchone()[0]
before = secs()
r = admin.post("/sop/replace", content_type="multipart/form-data",
               data=dict(csrf=atok, action="upload", mode="preview", file=(io.BytesIO(docx_bytes), "sop.docx")))
assert r.status_code == 200 and b"Nothing changed yet" in r.data and b"updates existing" in r.data, r.data[-500:]
assert b"keeps 1 file" in r.data
assert secs() == before
# one click replace from the Word file -> same sections, same keys
r = admin.post("/sop/replace", content_type="multipart/form-data",
               data=dict(csrf=atok, action="upload", mode="now", file=(io.BytesIO(docx_bytes), "sop.docx")))
assert r.status_code == 302
assert [x[:3] for x in secs()] == [x[:3] for x in before], (secs(), before)
# one click replace from a different PDF
r = admin.post("/sop/replace", content_type="multipart/form-data",
               data=dict(csrf=atok, action="upload", mode="now", file=(io.BytesIO(open(os.path.join(IMP, "sop.pdf"), "rb").read()), "new.pdf")))
assert r.status_code == 302
print("after pdf:", secs())
assert [x[1] for x in secs()] == ["Greeting the lead", "Handling price questions"]
assert file_section(sfid) == "_general"
assert b"Never promise earnings" in pooja.get("/sop").data
assert nb.get("/training").status_code == 200
# undo = restore the newest backup
with app.app_context():
    vid = crm.get_db().execute("SELECT id FROM sop_versions ORDER BY id DESC LIMIT 1").fetchone()[0]
r = admin.post("/sop/replace", data=dict(csrf=atok, action="restore", vid=vid)); assert r.status_code == 302
assert [x[:3] for x in secs()] == [x[:3] for x in before]
assert file_section(sfid) == "script"
# one big text box
txt = "# Alpha section\nGoal: learn alpha\n- one\n## Sub\nYou: hi\n\n# Beta\nTraining: no\n> tip here\n"
r = admin.post("/sop/replace", data=dict(csrf=atok, action="preview", text=txt))
assert b"Alpha section" in r.data and b"new section" in r.data and b"will be removed" in r.data
r = admin.post("/sop/replace", data=dict(csrf=atok, action="replace", text=txt)); assert r.status_code == 302
assert [(x[1], x[2]) for x in secs()] == [("Alpha section", 1), ("Beta", 0)]
assert b"tip here" in pooja.get("/sop").data
r = admin.post("/sop/replace", data=dict(csrf=atok, action="replace", text="   ")); assert [(x[1]) for x in secs()][0] == "Alpha section"
r = admin.post("/sop/replace", content_type="multipart/form-data",
               data=dict(csrf=atok, action="upload", mode="now", file=(io.BytesIO(b"xx"), "old.doc")))
assert r.status_code == 302 and [(x[1]) for x in secs()][0] == "Alpha section"
# reset all to original
r = admin.post("/sop/replace", data=dict(csrf=atok, action="reset_all")); assert r.status_code == 302
assert [x[0] for x in secs()] == __import__("training").MODULE_KEYS and all(x[3] for x in secs())
check(admin, "/sop/replace", "admin"); check(admin, "/sop/manage", "admin"); check(pooja, "/sop", "pooja")
check(nb, "/training", "newbie")
print("REPLACE ok")
# ---------------- Category 3: field meetings ----------------
admin.post("/team", data=dict(csrf=atok, full_name="Ravi Field", username="ravi", password="Field#Visit2027", role="stage3"))
ravi, rtok = client_for("ravi", "Field#Visit2027")
assert "/field" in ravi.get("/").location
for p in ["/leads", "/pipeline", "/partners", "/leads/new"]:
    assert "/field" in (ravi.get(p).location or ""), p
check(ravi, "/field", "ravi"); check(ravi, "/sop", "ravi"); check(ravi, "/api/alerts", "ravi")
with app.app_context():
    db = crm.get_db()
    ravi_id = db.execute("SELECT id FROM users WHERE username='ravi'").fetchone()[0]
    neha_id = db.execute("SELECT id FROM users WHERE username='neha'").fetchone()[0]
    nlead = db.execute("SELECT id FROM leads WHERE stage2_owner_id=? AND phase='stage2' LIMIT 1", (neha_id,)).fetchone()[0]
    other = db.execute("SELECT id FROM leads WHERE id<>? LIMIT 1", (nlead,)).fetchone()[0]
assert ravi.get(f"/leads/{nlead}").status_code == 403          # nothing booked yet
neha.get(f"/leads/{nlead}"); ntok2 = ntok
with neha.session_transaction() as _s: ntok2 = _s["csrf"]
assert b"Book a field meeting" in neha.get(f"/leads/{nlead}").data
r = neha.post(f"/leads/{nlead}/field-meeting", data=dict(csrf=ntok2, field_user_id=ravi_id, kind="Site visit",
              date=crm.add_days(1), time="11:30", place="Somnath temple gate", brief="Check the 10x8 space"))
assert r.status_code == 302
r = neha.post(f"/leads/{nlead}/field-meeting", data=dict(csrf=ntok2, field_user_id=ravi_id, date="2020-01-01", time="10:00"))
with app.app_context():
    ms = crm.get_db().execute("SELECT * FROM field_meetings WHERE lead_id=?", (nlead,)).fetchall()
assert len(ms) == 1, "past dates refused"
mid = ms[0]["id"]
page = ravi.get("/field").data
assert b"Somnath temple gate" in page
assert ravi.get(f"/leads/{nlead}").status_code == 200        # can view the booked lead
assert ravi.get(f"/leads/{other}").status_code in (403, 302)
assert ravi.post(f"/leads/{nlead}/call", data=dict(csrf=rtok, result="Busy")).status_code in (302, 403)
with app.app_context():
    assert crm.get_db().execute("SELECT COUNT(*) FROM calls WHERE lead_id=? AND user_id=?", (nlead, ravi_id)).fetchone()[0] == 0
check(ravi, f"/field/{mid}", "ravi")
r = ravi.post(f"/field/{mid}", data=dict(csrf=rtok, action="checkin", lat="21.0", lng="70.4", acc="12"),
              headers={"X-Requested-With": "fetch"}); assert r.json["ok"]
r = ravi.post(f"/field/{mid}", data=dict(csrf=rtok, action="outcome", status="met", note=""))
with app.app_context():
    assert crm.get_db().execute("SELECT status FROM field_meetings WHERE id=?", (mid,)).fetchone()[0] == "scheduled"
png = b"\x89PNG\r\n\x1a\n" + b"0" * 100
r = ravi.post(f"/field/{mid}", content_type="multipart/form-data", data=dict(csrf=rtok, action="outcome", status="met",
              interest="Premium", next_step="Ready to sign / pay", note="Space ok, funds ready", photo=(io.BytesIO(png), "site.png")))
assert r.status_code == 302
with app.app_context():
    db = crm.get_db()
    m = db.execute("SELECT * FROM field_meetings WHERE id=?", (mid,)).fetchone()
    lead = db.execute("SELECT * FROM leads WHERE id=?", (nlead,)).fetchone()
assert m["status"] == "met" and m["checkin_lat"] == 21.0 and m["photo"]
assert lead["temperature"] == "Premium" and "Field meeting result" in lead["next_action_note"]
assert ravi.get(f"/field/{mid}/photo").status_code == 200
assert b"Space ok, funds ready" in neha.get(f"/leads/{nlead}").data
# reschedule path + cancel by booker + other field person blocked
neha.post(f"/leads/{nlead}/field-meeting", data=dict(csrf=ntok2, field_user_id=ravi_id, kind="Physical meeting", date=crm.add_days(2), time="15:00"))
with app.app_context():
    mid2 = crm.get_db().execute("SELECT MAX(id) FROM field_meetings").fetchone()[0]
ravi.post(f"/field/{mid2}", data=dict(csrf=rtok, action="outcome", status="rescheduled", new_date=crm.add_days(3), new_time="10:00"))
with app.app_context():
    mid3 = crm.get_db().execute("SELECT MAX(id) FROM field_meetings").fetchone()[0]
    assert mid3 > mid2 and crm.get_db().execute("SELECT status FROM field_meetings WHERE id=?", (mid3,)).fetchone()[0] == "scheduled"
admin.post("/team", data=dict(csrf=atok, full_name="Other Field", username="field2", password="Field#Second77", role="stage3"))
f2, f2t = client_for("field2", "Field#Second77")
assert f2.get(f"/field/{mid3}").status_code == 403 and f2.get(f"/leads/{nlead}").status_code == 403
neha.post(f"/field/{mid3}", data=dict(csrf=ntok2, action="cancel", reason="Client travelling"))
with app.app_context():
    assert crm.get_db().execute("SELECT status FROM field_meetings WHERE id=?", (mid3,)).fetchone()[0] == "cancelled"
check(admin, "/field", "admin"); check(admin, f"/field/{mid}", "admin"); check(admin, f"/team/{ravi_id}", "admin")
print("FIELD ok")
# remove a caller who left and hand over all their work (leads, follow-ups, sheet allotment); calls stay credited
with app.app_context():
    d = crm.get_db()
    ids = {r_["username"]: r_["id"] for r_ in d.execute("SELECT id, username FROM users")}
    rahul_id, sneha_id, neha_id, vikram_id = ids["rahul"], ids["sneha"], ids["neha"], ids["vikram"]
    r_open = d.execute("SELECT COUNT(*) FROM leads WHERE stage1_owner_id=? AND phase='stage1'", (rahul_id,)).fetchone()[0]
    r_calls = d.execute("SELECT COUNT(*) FROM calls WHERE user_id=?", (rahul_id,)).fetchone()[0]
    s_before = d.execute("SELECT COUNT(*) FROM leads WHERE stage1_owner_id=? AND phase='stage1'", (sneha_id,)).fetchone()[0]
    one_lead = d.execute("SELECT id FROM leads WHERE stage1_owner_id=? AND phase='stage1' LIMIT 1", (rahul_id,)).fetchone()[0]
    d.execute("UPDATE leads SET next_action_at='2000-01-01 10:00' WHERE id=?", (one_lead,))
    d.execute("UPDATE sheet_sources SET allot=? WHERE name='Website'", (str(rahul_id),)); d.commit()
assert r_open > 0, "demo data: rahul should have leads"
r = admin.get(f"/team/{rahul_id}"); assert b"Hand over &amp; remove" in r.data and b"due or overdue" in r.data, r.data[-3000:]
r = admin.post(f"/team/{rahul_id}", data=dict(csrf=atok, action="remove", reason="Resigned"))      # no one chosen
with app.app_context():
    assert crm.get_db().execute("SELECT removed_at FROM users WHERE id=?", (rahul_id,)).fetchone()[0] is None
assert admin.post(f"/team/{rahul_id}", data=dict(csrf=atok, action="remove", to_user=str(neha_id))).status_code == 302   # other category
with app.app_context():
    assert crm.get_db().execute("SELECT removed_at FROM users WHERE id=?", (rahul_id,)).fetchone()[0] is None
r = admin.post(f"/team/{rahul_id}", data=dict(csrf=atok, action="remove", to_user=str(sneha_id), reason="Resigned"))
assert r.status_code == 302 and r.headers["Location"].endswith("/team")
with app.app_context():
    d = crm.get_db()
    u_ = d.execute("SELECT active, removed_at, removed_reason FROM users WHERE id=?", (rahul_id,)).fetchone()
    assert u_["active"] == 0 and u_["removed_at"] and u_["removed_reason"] == "Resigned", dict(u_)
    assert d.execute("SELECT COUNT(*) FROM leads WHERE stage1_owner_id=? AND phase='stage1'", (rahul_id,)).fetchone()[0] == 0
    assert d.execute("SELECT COUNT(*) FROM leads WHERE stage1_owner_id=? AND phase='stage1'", (sneha_id,)).fetchone()[0] == s_before + r_open
    assert d.execute("SELECT stage1_owner_id, next_action_at FROM leads WHERE id=?", (one_lead,)).fetchone()[:] == (sneha_id, "2000-01-01 10:00")
    assert d.execute("SELECT COUNT(*) FROM activities WHERE lead_id=? AND text LIKE 'Handed over from Rahul Mehta to Sneha Patel%'", (one_lead,)).fetchone()[0] == 1
    assert d.execute("SELECT COUNT(*) FROM calls WHERE user_id=?", (rahul_id,)).fetchone()[0] == r_calls        # calls stay his
    assert d.execute("SELECT allot FROM sheet_sources WHERE name='Website'").fetchone()[0] == str(sneha_id)
c = app.test_client(); c.get("/login")
with c.session_transaction() as s_: t_ = s_["csrf"]
assert c.post("/login", data=dict(username="rahul", password="demo123", csrf=t_)).status_code != 302    # can't sign in
r = admin.get("/team"); assert f'/team/{rahul_id}"'.encode() not in r.data and b"who left the team" in r.data
r = admin.get("/team?removed=1"); assert f'/team/{rahul_id}"'.encode() in r.data and b"Left " in r.data
if r_calls:
    r = admin.get("/reports?start=2000-01-01"); assert b"Rahul Mehta" in r.data and b"left the team" in r.data
r = admin.get(f"/team/{rahul_id}"); assert b"Bring back" in r.data
r = admin.get(f"/team/{sneha_id}"); assert r.status_code == 200 and f'<option value="{rahul_id}"'.encode() not in r.data   # removed people can't receive work
admin.post(f"/team/{rahul_id}", data=dict(csrf=atok, action="restore"))
with app.app_context():
    assert crm.get_db().execute("SELECT active, removed_at FROM users WHERE id=?", (rahul_id,)).fetchone()[:] == (1, None)
# hand over only (stays on the team): a closer's open leads move, converted ones stay credited
with app.app_context():
    d = crm.get_db()
    n_open = d.execute("SELECT COUNT(*) FROM leads WHERE stage2_owner_id=? AND phase IN ('transfer','stage2','lost')", (neha_id,)).fetchone()[0]
    n_won = d.execute("SELECT COUNT(*) FROM leads WHERE stage2_owner_id=? AND phase='won'", (neha_id,)).fetchone()[0]
    n_meet = d.execute("SELECT COUNT(*) FROM field_meetings WHERE field_user_id=? AND status='scheduled'", (neha_id,)).fetchone()[0]
admin.post(f"/team/{neha_id}", data=dict(csrf=atok, action="move", to_user=str(vikram_id)))
with app.app_context():
    d = crm.get_db()
    assert d.execute("SELECT COUNT(*) FROM leads WHERE stage2_owner_id=? AND phase IN ('transfer','stage2','lost')", (neha_id,)).fetchone()[0] == 0
    assert d.execute("SELECT COUNT(*) FROM leads WHERE stage2_owner_id=? AND phase='won'", (neha_id,)).fetchone()[0] == n_won
    assert d.execute("SELECT active, removed_at FROM users WHERE id=?", (neha_id,)).fetchone()[:] == (1, None)
print("HANDOVER ok", r_open, r_calls, n_open, n_won)
# wrong password lockout
c = app.test_client(); c.get("/login")
with c.session_transaction() as s: t = s["csrf"]
for i in range(6):
    r = c.post("/login", data=dict(username="admin", password="nope", csrf=t))
assert b"Too many" in r.data
r = check(admin, "/", "admin")
print("ERRORS:", errors or "none")
