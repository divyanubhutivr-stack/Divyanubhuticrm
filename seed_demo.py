"""
Fill the CRM with DEMO data so you can try every screen.

    python seed_demo.py

Only runs on an empty CRM (no leads yet). Demo logins (password demo123):
    pooja, rahul        - First Impression (trained)
    sneha               - First Impression (new, must do training)
    neha, vikram        - Closing Team
  Operations:
    kavita              - Central Team (pan-India)
    arjun               - Supervisor (Maharashtra, Goa)
    meera               - Supervisor (Rajasthan, Uttar Pradesh, Delhi)
    suresh, anita       - Franchise owners
    rohit, amit         - Station staff
    kiran               - Station staff with documents missing (shows the hard-lock)

To start fresh afterwards: stop the app and delete the  data  folder.
Never run this on your real, live CRM.
"""
import json
import random
import os
import sys
from datetime import timedelta

from werkzeug.security import generate_password_hash

import app as crm

random.seed(7)

FIRST = ["Sunita", "Rakesh", "Meena", "Arjun", "Kavita", "Mahesh", "Priya", "Deepak", "Anita", "Suresh",
         "Ritu", "Vijay", "Pooja", "Manish", "Neelam", "Ashok", "Geeta", "Rohit", "Sapna", "Kishore",
         "Lata", "Harish", "Nisha", "Bharat", "Usha", "Gopal", "Rekha", "Dinesh", "Jyoti", "Naresh",
         "Komal", "Sanjay", "Pallavi", "Hemant", "Divya", "Mukesh", "Seema", "Ajay", "Kiran", "Raju"]
LAST = ["Sharma", "Verma", "Patel", "Mehta", "Joshi", "Gupta", "Rathore", "Shah", "Agarwal", "Chauhan",
        "Desai", "Solanki", "Bhatt", "Purohit", "Jain", "Trivedi"]
PLACES = [("Jaipur", "Rajasthan"), ("Udaipur", "Rajasthan"), ("Jaisalmer", "Rajasthan"), ("Nathdwara", "Rajasthan"),
          ("Pushkar", "Rajasthan"), ("Dwarka", "Gujarat"), ("Ahmedabad", "Gujarat"), ("Junagadh", "Gujarat"),
          ("Somnath", "Gujarat"), ("Shirdi", "Maharashtra"), ("Nashik", "Maharashtra"), ("Ujjain", "Madhya Pradesh"),
          ("Varanasi", "Uttar Pradesh"), ("Ayodhya", "Uttar Pradesh"), ("Haridwar", "Uttarakhand"), ("Shimla", "Himachal Pradesh")]
SUMMARIES = [
    "Interested. Has a space near the temple gate, about 12x10 ft. Wants to know about footfall in similar places.",
    "Asked for brochure on WhatsApp. Will discuss with brother and decide.",
    "Runs a café at the ropeway base. Very keen, wants Model 02 if numbers make sense.",
    "Budget around 3 lakh, funds ready. Needs location permission from the trust.",
    "Already has VR headsets from another vendor, wants our content and chairs.",
    "Asked about the 2-year free service and what happens after. Explained the kit.",
    "Wants a Google Meet with the closing team this week.",
    "Said call back after Diwali, busy with the shop now.",
]


def main():
    if os.environ.get("CRM_HTTPS") == "1" and "--i-know-this-is-live" not in sys.argv:
        sys.exit("This looks like a live server (CRM_HTTPS=1). Demo data is for trying the CRM out only.")
    with crm.app.app_context():
        db = crm.get_db()
        if db.execute("SELECT COUNT(*) FROM leads").fetchone()[0] and "--force" not in sys.argv:
            print("The CRM already has leads - demo data NOT added.")
            return
        ts = crm.now_str()
        users = {}
        for username, name, role, trained in [("pooja", "Pooja Sharma", "stage1", True),
                                              ("rahul", "Rahul Mehta", "stage1", True),
                                              ("sneha", "Sneha Patel", "stage1", False),
                                              ("neha", "Neha Joshi", "stage2", True),
                                              ("vikram", "Vikram Singh", "stage2", True)]:
            row = db.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()
            if row:
                users[username] = row["id"]
                continue
            cur = db.execute("""INSERT INTO users (username, full_name, password_hash, role, training_done_at,
                                training_score, created_at) VALUES (?,?,?,?,?,?,?)""",
                             (username, name, generate_password_hash("demo123"), role,
                              ts if trained and role == "stage1" else None, 90 if trained and role == "stage1" else None, ts))
            users[username] = cur.lastrowid
        admin_id = db.execute("SELECT id FROM users WHERE role='admin' ORDER BY id LIMIT 1").fetchone()[0]
        callers = [users["pooja"], users["rahul"]]
        closers = [users["neha"], users["vikram"]]
        now = crm.now()

        def at(days=0, hours=0, minutes=0):
            return crm.fmt(now + timedelta(days=days, hours=hours, minutes=minutes))

        def add_call(lead_id, user_id, phase, result, when, dur=0, summary="", temp=None, budget=None,
                     before="New", after="Follow-up", attempt=1, transcript=None):
            db.execute("""INSERT INTO calls (lead_id, user_id, phase, result, attempt_no, started_at, duration_sec,
                          temperature, budget, summary, status_before, status_after, transcript, created_at)
                          VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (lead_id, user_id, phase, result, attempt, when, dur, temp, budget, summary, before, after,
                        json.dumps(transcript, ensure_ascii=False) if transcript else None, when))

        def act(lead_id, user_id, kind, text, when):
            db.execute("INSERT INTO activities (lead_id, user_id, kind, text, created_at) VALUES (?,?,?,?,?)",
                       (lead_id, user_id, kind, text, when))

        names = random.sample([f"{f} {l}" for f in FIRST for l in LAST], 46)
        plan = (["new"] * 9 + ["unassigned"] * 6 + ["trying"] * 6 + ["follow"] * 8 + ["transfer"] * 3 +
                ["stage2"] * 7 + ["won"] * 5 + ["lost"] * 2)
        for i, (name, kind) in enumerate(zip(names, plan)):
            city, state = random.choice(PLACES)
            temp = random.choice(crm.TEMPERATURES)
            budget = random.choice(crm.BUDGETS)
            loc = random.choice(crm.LOCATION_TYPES[:10])
            owner1 = None if kind == "unassigned" else callers[i % 2]
            created = at(days=-random.randint(3, 20), hours=-random.randint(0, 8))
            phone = f"9{random.randint(100000000, 999999999)}"
            cur = db.execute(
                """INSERT INTO leads (name, phone, city, state, source, location_type, stage1_owner_id, allotted_at,
                   created_by, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (name, phone, city, state, random.choice(crm.SOURCES), loc if kind != "new" else None, owner1,
                 created if owner1 else None, admin_id, created, created))
            lid = cur.lastrowid
            act(lid, admin_id, "created", "Imported" + (" and allotted" if owner1 else ""), created)
            upd = {}
            if kind == "trying":
                n = random.randint(1, 4)
                for k in range(n):
                    add_call(lid, owner1, "stage1", random.choice(["Busy", "No answer", "Switched off"]),
                             at(days=-(n - k), hours=-2), before="Trying to reach", after="Trying to reach", attempt=k + 1)
                upd = dict(status="Trying to reach", call_count=n, retry_count=n, last_result="No answer",
                           last_call_at=at(days=-1), next_action_at=at(minutes=random.choice([-40, -5, 50, 150])),
                           next_action_type="Call", next_action_note=f"Auto-retry after 'No answer' (miss #{n})")
            elif kind in ("follow", "transfer", "stage2", "won", "lost"):
                n = random.randint(2, 4)
                for k in range(n - 1):
                    add_call(lid, owner1, "stage1", random.choice(["Busy", "No answer"]), at(days=-8 + k), dur=0,
                             before="New", after="Trying to reach", attempt=k + 1)
                summary = random.choice(SUMMARIES)
                add_call(lid, owner1, "stage1", "Connected", at(days=-random.randint(1, 5), hours=-1),
                         dur=random.randint(150, 600), summary=summary, temp=temp, budget=budget,
                         before="Trying to reach", after="Interested", attempt=n,
                         transcript=[{"t": 3, "text": "नमस्ते, मैं दिव्यानुभूति से बोल रही हूँ, क्या अभी दो मिनट बात हो सकती है?"},
                                     {"t": 11, "text": "हाँ बोलिए"},
                                     {"t": 16, "text": "यह कॉल क्वालिटी के लिए रिकॉर्ड हो रही है। आपने VR सेंटर में रुचि दिखाई थी"},
                                     {"t": 31, "text": "हाँ, मेरे पास मंदिर के पास एक दुकान है"}])
                upd = dict(status="Interested" if kind != "follow" else random.choice(["Follow-up", "Interested"]),
                           call_count=n, retry_count=0, last_result="Connected", last_call_at=at(days=-1),
                           temperature=temp, budget=budget, location_type=loc,
                           has_location=random.choice([1, 1, 0]), funds_ready=random.choice([1, 0, None]),
                           has_vr=random.choice([0, 0, 1]), has_station=random.choice([0, 1, None]))
                if kind == "follow":
                    upd.update(next_action_at=at(days=random.choice([0, 0, 1, 2]), hours=random.choice([-3, 1, 3])),
                               next_action_type=random.choice(["Call", "Call", "WhatsApp follow-up"]))
            if kind in ("transfer", "stage2", "won"):
                note = "Has a location near the temple, budget ~" + budget + ". Wants a Google Meet. Best time after 4 PM."
                when = at(days=-random.randint(1, 4))
                upd.update(phase="transfer", status="Awaiting closer", transferred_at=when, transferred_by=owner1,
                           transfer_note=note, next_action_at=at(days=1, hours=2), next_action_type="Google Meet")
                act(lid, owner1, "transfer", "Transferred to Closing Team – " + note, when)
            if kind in ("stage2", "won"):
                closer = random.choice(closers)
                status = random.choice(["Meeting scheduled", "Meeting done", "Site visit", "Proposal sent", "Negotiation"])
                add_call(lid, closer, "stage2", "Connected", at(days=-1, hours=-3), dur=random.randint(300, 1200),
                         summary="Google Meet done. Shared the Model 01 / 02 comparison and centre photos from Jaisalmer.",
                         temp=temp, budget=budget, before="Received", after=status, attempt=upd["call_count"] + 1)
                upd.update(phase="stage2", status=status, stage2_owner_id=closer, call_count=upd["call_count"] + 1,
                           next_action_at=at(days=random.choice([0, 1, 3]), hours=random.choice([-1, 2, 4])),
                           next_action_type=random.choice(["Google Meet", "Site visit", "Physical meeting", "Call"]))
                act(lid, admin_id, "assign2", "Assigned to closer", at(days=-2))
            if kind == "won":
                model, price = random.choice(list(crm.FRANCHISE_MODELS.items())[:2])
                conv = at(days=-random.randint(2, 15))
                upd.update(phase="won", status="Converted", converted_at=conv, deal_model=model, deal_value=price,
                           payment_due_on=crm.add_days(random.choice([-3, 5, 12])), next_action_at=None,
                           next_action_type=None,
                           checklist=json.dumps(random.sample([k for k, _ in crm.SETUP_CHECKLIST], random.randint(2, 9))))
                act(lid, upd["stage2_owner_id"], "won", f"Converted 🎉 {model}", conv)
                paid_parts = random.choice([[price], [price // 2], [100000], [50000, 100000], []])
                for p in paid_parts:
                    db.execute("""INSERT INTO payments (lead_id, amount, paid_on, mode, reference, note, recorded_by, created_at)
                                  VALUES (?,?,?,?,?,?,?,?)""",
                               (lid, p, conv[:10], random.choice(crm.PAYMENT_MODES[:3]), f"UTR{random.randint(10000, 99999)}",
                                "Instalment", upd["stage2_owner_id"], conv))
            if kind == "lost":
                upd.update(phase="lost", status="Not interested", lost_reason="Not interested: no budget this year",
                           next_action_at=None, next_action_type=None)
            if upd:
                sets = ", ".join(f"{k}=:{k}" for k in upd)
                db.execute(f"UPDATE leads SET {sets} WHERE id=:id", dict(upd, id=lid))
        # a few calls made today, for the dashboards (on each member's own active leads)
        for k in range(16):
            uid = random.choice(callers + closers)
            col, ph = ("stage1_owner_id", "stage1") if uid in callers else ("stage2_owner_id", "stage2")
            row = db.execute(f"SELECT id, status FROM leads WHERE {col}=? AND phase=? ORDER BY RANDOM() LIMIT 1",
                             (uid, ph)).fetchone()
            if not row:
                continue
            result = random.choice(["Connected", "Busy", "No answer", "Connected", "Call back later"])
            when = at(minutes=-random.randint(5, 60 * max(1, min(now.hour, 8))))
            add_call(row["id"], uid, ph, result, when,
                     dur=random.randint(60, 420) if result in crm.REACHED else 0,
                     summary="Discussed location and budget." if result == "Connected" else "",
                     before=row["status"], after=row["status"], attempt=None)
            db.execute("UPDATE leads SET last_call_at=?, last_result=? WHERE id=?", (when, result, row["id"]))
        # keep "times called" and call numbers consistent with the history
        for (lid,) in db.execute("SELECT id FROM leads").fetchall():
            rows = db.execute("SELECT id FROM calls WHERE lead_id=? AND result<>'Note' ORDER BY created_at, id",
                              (lid,)).fetchall()
            for n, r in enumerate(rows, start=1):
                db.execute("UPDATE calls SET attempt_no=? WHERE id=?", (n, r["id"]))
            db.execute("UPDATE leads SET call_count=? WHERE id=?", (len(rows), lid))
        db.commit()
        print("Demo data added. Logins (password demo123): pooja, rahul, sneha (needs training), neha, vikram")
    seed_ops_demo()
    seed_opps_demo()
    seed_field_user()


PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"


def seed_ops_demo():
    """Demo stations, franchise owners, staff, sales, payments, tickets... for the Operations workspace."""
    import operations as O
    rnd = random.Random(11)
    with crm.app.app_context():
        db = crm.get_db()
        if db.execute("SELECT COUNT(*) FROM ops_stations").fetchone()[0]:
            print("Operations already has stations - ops demo data NOT added.")
            return
        ts = crm.now_str()
        pw = generate_password_hash("demo123")
        people = {}
        for username, name, role, zone in [("kavita", "Kavita Rao", "central", None),
                                           ("arjun", "Arjun Kulkarni", "supervisor", "Maharashtra,Goa"),
                                           ("meera", "Meera Saxena", "supervisor", "Rajasthan,Uttar Pradesh,Delhi"),
                                           ("suresh", "Suresh Patil", "franchise", None),
                                           ("anita", "Anita Rathore", "franchise", None),
                                           ("deepak", "Deepak Mishra", "franchise", None)]:
            row = db.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()
            people[username] = row["id"] if row else db.execute(
                """INSERT INTO users (username, full_name, password_hash, role, zone, phone, created_at)
                   VALUES (?,?,?,?,?,?,?)""", (username, name, pw, role, zone, f"98{rnd.randint(10000000, 99999999)}", ts)).lastrowid
        stations = {}
        for code, name, channel, city, state, owner, share in [
                ("MH-PUN-01", "Pune Phoenix Mall", "franchise", "Pune", "Maharashtra", "suresh", 20),
                ("MH-NSK-01", "Nashik Kalaram Mandir", "franchise", "Nashik", "Maharashtra", "suresh", 20),
                ("MH-MUM-D1", "Mumbai Siddhivinayak Centre", "direct", "Mumbai", "Maharashtra", None, 100),
                ("RJ-JAI-01", "Jaipur World Trade Park", "franchise", "Jaipur", "Rajasthan", "anita", 20),
                ("UP-LKO-01", "Lucknow Phoenix Palassio", "franchise", "Lucknow", "Uttar Pradesh", "deepak", 22),
                ("DL-B2B-01", "Delhi Corporate (B2B)", "b2b", "New Delhi", "Delhi", None, 30)]:
            stations[code] = db.execute(
                """INSERT INTO ops_stations (code, name, channel, city, state, region, owner_id, share_pct, open_time,
                   close_time, opened_on, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (code, name, channel, city, state, O.STATES[state], people.get(owner), share, "10:00", "21:00",
                 crm.add_days(-120), ts)).lastrowid
        for username, name, code in [("rohit", "Rohit Jadhav", "MH-PUN-01"), ("pinky", "Pinky Shinde", "MH-PUN-01"),
                                     ("sagar", "Sagar More", "MH-NSK-01"), ("amit", "Amit Meena", "RJ-JAI-01"),
                                     ("kiran", "Kiran Yadav", "UP-LKO-01"), ("tanya", "Tanya Kapoor", "MH-MUM-D1")]:
            people[username] = db.execute(
                """INSERT INTO users (username, full_name, password_hash, role, station_id, phone, created_at)
                   VALUES (?,?,?,?,?,?,?)""", (username, name, pw, "staff", stations[code],
                                               f"97{rnd.randint(10000000, 99999999)}", ts)).lastrowid
        os.makedirs(os.path.join(crm.DATA_DIR, "ops_docs"), exist_ok=True)

        def doc(user, kind, status="verified"):
            stored = f"u{people[user]}-{kind}-demo.pdf"
            with open(os.path.join(crm.DATA_DIR, "ops_docs", stored), "wb") as f:
                f.write(PDF)
            db.execute("""INSERT INTO ops_documents (user_id, doc_type, stored, original, size, status, uploaded_by,
                          uploaded_at, reviewed_by, reviewed_at) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                       (people[user], kind, stored, f"{kind}.pdf", len(PDF), status, people[user], ts,
                        people["kavita"] if status == "verified" else None, ts if status == "verified" else None))
        for owner in ("suresh", "anita", "deepak"):
            doc(owner, "franchise_agreement")
        for st in ("rohit", "pinky", "sagar", "amit", "tanya"):
            doc(st, "aadhaar", "uploaded" if st == "sagar" else "verified")
            doc(st, "staff_agreement")
        doc("kiran", "aadhaar", "uploaded")          # agreement missing -> login locked
        staff_of = {}
        for u in ("rohit", "pinky", "sagar", "amit", "kiran", "tanya"):
            sid = db.execute("SELECT station_id FROM users WHERE id=?", (people[u],)).fetchone()[0]
            staff_of.setdefault(sid, []).append(people[u])
        # 20 days of operations
        for back in range(20, -1, -1):
            day = crm.add_days(-back)
            for code, sid in stations.items():
                if code == "UP-LKO-01" and back in (3, 4):
                    continue                          # closure days (below)
                if back == 0 and code in ("MH-NSK-01", "DL-B2B-01"):
                    continue                          # not opened yet today
                opened = f"{day} 10:{rnd.randint(0, 25):02d}:00"
                closed = None if back == 0 else f"{day} 21:{rnd.randint(0, 20):02d}:00"
                db.execute("INSERT INTO ops_station_days (station_id, day, opened_at, closed_at) VALUES (?,?,?,?)",
                           (sid, day, opened, closed))
                for uid in staff_of.get(sid, []):
                    status = rnd.choices(["present", "present", "present", "present", "half_day", "leave"], k=1)[0]
                    if uid == people.get("pinky") and back <= 2:
                        status = "leave"
                    db.execute("""INSERT OR IGNORE INTO ops_attendance (station_id, user_id, day, status, check_in, check_out)
                                  VALUES (?,?,?,?,?,?)""", (sid, uid, day, status,
                                                            opened if status in ("present", "half_day") else None,
                                                            closed if status == "present" else None))
                if back == 0 or (back == 1 and code == "MH-NSK-01"):
                    continue                          # today's sales not entered yet
                share = db.execute("SELECT share_pct FROM ops_stations WHERE id=?", (sid,)).fetchone()[0]
                gross = rnd.randint(18, 60) * 250
                db.execute("""INSERT INTO ops_sales (station_id, day, gross, customers, share_pct, share_amount, entered_at)
                              VALUES (?,?,?,?,?,?,?)""", (sid, day, gross, gross // 250, share,
                                                          round(gross * share / 100, 2), ts))
            if back % 3 == 0 and back:
                for code in ("MH-PUN-01", "RJ-JAI-01", "UP-LKO-01"):
                    sid = stations[code]
                    owed = O.money_by_station([sid])[sid]["dues"]
                    if owed > 0:
                        db.execute("""INSERT INTO ops_payments (station_id, amount, paid_on, mode, reference, status,
                                      submitted_by, submitted_at, reviewed_by, reviewed_at)
                                      VALUES (?,?,?,?,?,?,?,?,?,?)""",
                                   (sid, round(owed * 0.8), day, "UPI", f"UTR{rnd.randint(100000000, 999999999)}",
                                    "approved", db.execute("SELECT owner_id FROM ops_stations WHERE id=?", (sid,)).fetchone()[0],
                                    f"{day} 20:00:00", people["arjun"] if code.startswith("MH") else people["meera"],
                                    f"{day} 21:00:00"))
        db.execute("""INSERT INTO ops_payments (station_id, amount, paid_on, mode, reference, status, submitted_by, submitted_at)
                      VALUES (?,?,?,?,?,?,?,?)""", (stations["MH-PUN-01"], 4500, crm.add_days(-1), "UPI", "UTR558812734",
                                                    "pending", people["suresh"], ts))
        db.execute("""INSERT INTO ops_payments (station_id, amount, paid_on, mode, reference, status, submitted_by, submitted_at)
                      VALUES (?,?,?,?,?,?,?,?)""", (stations["RJ-JAI-01"], 3000, crm.today_str(), "Bank transfer / NEFT",
                                                    "NEFT0099231", "pending", people["anita"], ts))
        for code in stations:
            sid = stations[code]
            for cat, amt in (("Staff salary", 24000), ("Rent", 18000), ("Electricity / utilities", 3200)):
                if code in ("MH-MUM-D1", "DL-B2B-01") and cat == "Rent":
                    continue
                db.execute("INSERT INTO ops_expenses (station_id, day, category, amount, entered_at) VALUES (?,?,?,?,?)",
                           (sid, crm.now().strftime("%Y-%m-01"), cat, amt, ts))
        db.execute("""INSERT INTO ops_closures (station_id, kind, start_day, end_day, reason, will_reopen, reopen_day,
                      created_by, created_at, ended_at) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                   (stations["UP-LKO-01"], "scheduled", crm.add_days(-4), crm.add_days(-3), "Mall maintenance shutdown",
                    1, crm.add_days(-2), people["deepak"], ts, ts))
        db.execute("""INSERT INTO ops_closures (station_id, kind, start_day, end_day, reason, will_reopen, reopen_day,
                      created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                   (stations["DL-B2B-01"], "today", crm.today_str(), crm.today_str(), "Client office holiday", 1,
                    crm.add_days(1), people["meera"], ts))
        # devices
        items = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM ops_items")}

        def move(item, qty, frm, to, kind):
            db.execute("INSERT INTO ops_stock_moves (item_id, qty, from_loc, to_loc, kind, by_user, at) VALUES (?,?,?,?,?,?,?)",
                       (items[item], qty, frm, to, kind, people["kavita"], ts))
        move("VR headset", 60, "supplier", "warehouse", "purchase")
        move("360° rotating chair", 40, "supplier", "warehouse", "purchase")
        move("Controller", 60, "supplier", "warehouse", "purchase")
        move("Charging dock", 20, "supplier", "warehouse", "purchase")
        for code, sid in stations.items():
            n = 6 if code in ("MH-PUN-01", "MH-MUM-D1") else 4
            move("VR headset", n, "warehouse", f"st:{sid}", "dispatch")
            move("360° rotating chair", n, "warehouse", f"st:{sid}", "dispatch")
            move("Controller", n, "warehouse", f"st:{sid}", "dispatch")
            move("Charging dock", 2, "warehouse", f"st:{sid}", "dispatch")
        move("VR headset", 2, "warehouse", "repair", "to_repair")
        db.execute("INSERT INTO ops_station_faulty (station_id, item_id, faulty, updated_at) VALUES (?,?,?,?)",
                   (stations["MH-PUN-01"], items["VR headset"], 1, ts))
        db.execute("INSERT INTO ops_station_faulty (station_id, item_id, faulty, updated_at) VALUES (?,?,?,?)",
                   (stations["RJ-JAI-01"], items["360° rotating chair"], 1, ts))
        # tickets
        t1 = db.execute("""INSERT INTO ops_tickets (station_id, category, title, description, priority, status, raised_by,
                           raised_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                        (stations["MH-PUN-01"], "Hardware / device", "Headset 4 not charging",
                         "The charging light does not come on even with a new cable.", "urgent", "open", people["rohit"],
                         crm.now_str(), ts)).lastrowid
        t2 = db.execute("""INSERT INTO ops_tickets (station_id, category, title, description, priority, status, raised_by,
                           raised_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                        (stations["RJ-JAI-01"], "Content issue / new content", "Need Khatu Shyam Ji darshan",
                         "Many visitors ask for Khatu Shyam Ji. Please add it.", "normal", "in_progress", people["anita"],
                         crm.add_days(-2) + " 13:10:00", ts)).lastrowid
        db.execute("INSERT INTO ops_ticket_updates (ticket_id, user_id, text, status, at) VALUES (?,?,?,?,?)",
                   (t2, people["kavita"], "Content team is shooting it next week.", "in_progress", ts))
        db.execute("""INSERT INTO ops_tickets (station_id, category, title, priority, status, raised_by, raised_at,
                      updated_at, resolved_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                   (stations["MH-NSK-01"], "Infrastructure / lighting", "Tube light flickering near seat 2", "normal",
                    "resolved", people["suresh"], crm.add_days(-6) + " 11:00:00", ts, crm.add_days(-5) + " 16:00:00"))
        _ = t1
        # broadcasts
        for title, body, kind, scope, value, aud, by in [
                ("New: Kedarnath Dham 8K experience", "The new Kedarnath content is live on all headsets after today's update.",
                 "launch", "all", None, "all", "kavita"),
                ("Please clear dues by Saturday", "Maharashtra partners: please clear pending dues by Saturday and upload the UTR.",
                 "payment", "state", "Maharashtra", "franchise", "arjun"),
                ("Grooming check this week", "Supervisors will visit stations this week. Uniform and ID card are compulsory.",
                 "sop", "region", "North", "staff", "kavita")]:
            db.execute("""INSERT INTO ops_broadcasts (title, body, kind, scope, scope_value, audience, created_by, created_at)
                          VALUES (?,?,?,?,?,?,?,?)""", (title, body, kind, scope, value, aud, people[by], ts))
        db.execute("INSERT OR REPLACE INTO ops_settings (key, value) VALUES ('upi_id', 'divyaanubhuti@okaxis')")
        db.execute("INSERT OR REPLACE INTO ops_settings (key, value) VALUES ('payment_note', 'Mention your station code in the UPI note.')")
        db.commit()
        print("Operations demo added. Logins (password demo123): kavita (central), arjun / meera (supervisors), "
              "suresh / anita / deepak (franchise owners), rohit / amit (staff), kiran (staff, documents missing)")


def seed_opps_demo():
    """Demo business opportunities (tenders, domes, rooms, special requests) with meetings."""
    with crm.app.app_context():
        db = crm.get_db()
        if db.execute("SELECT COUNT(*) FROM opp_items").fetchone()[0]:
            print("Business opportunities already exist - demo opportunities NOT added.")
            return
        admin = db.execute("SELECT id FROM users WHERE role='admin' ORDER BY id LIMIT 1").fetchone()
        kav = db.execute("SELECT id FROM users WHERE username='kavita'").fetchone()
        a_id = admin["id"] if admin else None
        k_id = kav["id"] if kav else a_id
        ts = crm.now_str()

        def at(days, hm="11:00"):
            return crm.add_days(days) + " " + hm
        items = [
            ("tender", "Planetarium dome upgrade – Science City", "Gujarat Council of Science City", "Mr. R. Shah", "Project Director",
             "9825012345", "Ahmedabad", "Gujarat", 8500000, "proposal", "high", k_id, "Government portal (GeM / e-tender)",
             "GEM/2026/B/5512093", crm.add_days(5), 170000, "18 m dome, 120 seats, 8K fulldome projection", "Technical + financial bid. Need 3 similar works and turnover certificate."),
            ("dome", "Mobile immersive dome for Kumbh pavilion", "Prayag Heritage Trust", "Ms. A. Tiwari", "Trustee",
             "9415098765", "Prayagraj", "Uttar Pradesh", 3200000, "meeting", "high", a_id, "Referral",
             "", crm.add_days(25), None, "10 m inflatable dome, 40 seats, 6 shows/hour", "Wants Kedarnath + Kashi content in Hindi."),
            ("room", "Immersive room at temple museum", "Shri Mahakal Museum", "Mr. V. Joshi", "Curator",
             "9827011122", "Ujjain", "Madhya Pradesh", 1800000, "contacted", "normal", k_id, "Website / enquiry",
             "", None, None, "6 x 8 m room, 4-wall projection + floor", ""),
            ("special", "Corporate VR day for 400 employees", "Infosys Pune campus", "Ms. P. Rao", "HR Manager",
             "9890012233", "Pune", "Maharashtra", 450000, "negotiation", "normal", a_id, "Existing partner",
             "", crm.add_days(12), None, "20 headsets, 2 days, spiritual + wellness content", ""),
            ("tender", "Smart city experience centre", "Varanasi Smart City Ltd", "", "", "", "Varanasi", "Uttar Pradesh",
             12000000, "lost", "normal", k_id, "Government portal (GeM / e-tender)", "VSCL/2026/44", crm.add_days(-20),
             250000, "", ""),
        ]
        ids = []
        for it in items:
            cur = db.execute("""INSERT INTO opp_items (kind, title, organisation, contact_name, contact_role, contact_phone, city,
                                state, value, stage, priority, owner_id, source, reference_no, deadline, emd, specs, description,
                                lost_reason, created_by, created_at, updated_at, closed_at)
                                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                             (*it, "Lost to a lower bidder (L1 was 9% lower)" if it[9] == "lost" else None, a_id,
                              ts, ts, ts if it[9] == "lost" else None))
            ids.append(cur.lastrowid)
        meetings = [
            (ids[0], "done", at(-9, "15:00"), "In person", "Science City admin office", "Mr. R. Shah (Project Director), Mr. Desai (Engineer)",
             "Kavita, Admin", "Understand the scope", "They want 8K projection and local Gujarati content. Budget approved at ₹85 L. Liked our Kedarnath demo.",
             "positive", "Submit bid with 3 work orders", crm.add_days(4)),
            (ids[0], "planned", at(2, "12:30"), "Video call", "Google Meet", "Mr. Desai (Engineer)", "Kavita",
             "Clarify projector specs before submitting", None, None, None, None),
            (ids[1], "done", at(-3, "11:00"), "Site visit", "Kumbh Mela ground, Sector 4", "Ms. A. Tiwari (Trustee)", "Admin",
             "See the pavilion site", "Space is enough for a 10 m dome. They need power backup; asked for a quote with generator.",
             "neutral", "Send quotation with generator", crm.add_days(2)),
            (ids[1], "planned", at(0, "17:00"), "Phone call", "", "Ms. A. Tiwari", "Admin", "Discuss content list", None, None, None, None),
            (ids[3], "done", at(-6, "10:00"), "Presentation / demo", "Infosys Phase 2, Pune", "Ms. P. Rao (HR), 2 team leads",
             "Admin", "Demo of 3 experiences", "Everyone tried the headsets; they want a lower per-day price for 2 days.",
             "positive", "Revised quote at ₹4.2 L", crm.add_days(1)),
            (ids[2], "planned", at(-1, "16:00"), "In person", "Mahakal Museum, Ujjain", "Mr. V. Joshi (Curator)", "Kavita",
             "First meeting: show room concepts", None, None, None, None),
        ]
        for m in meetings:
            db.execute("""INSERT INTO opp_meetings (opp_id, status, meet_at, mode, place, with_whom, our_team, agenda, summary,
                          outcome, next_step, next_at, created_by, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (*m[:11], (m[11] + " 11:00") if m[11] else None, k_id, ts, ts))
        for oid, (step, d) in zip(ids, [("Submit bid with 3 work orders", 4), ("Send quotation with generator", 2),
                                        ("Share room concept PDF", 1), ("Revised quote at ₹4.2 L", 1)]):
            db.execute("UPDATE opp_items SET next_step=?, next_at=? WHERE id=?", (step, crm.add_days(d) + " 11:00", oid))
        for oid in ids:
            db.execute("INSERT INTO opp_events (opp_id, user_id, at, kind, text) VALUES (?,?,?,?,?)",
                       (oid, a_id, ts, "created", "Added (demo)"))
        db.commit()
        print("Business opportunities demo added: 5 opportunities with meetings (Admin and kavita can see them).")


def seed_field_demo():
    """Category 3 demo: a second field person and meetings in every state (today, overdue, coming up, done)."""
    with crm.app.app_context():
        db = crm.get_db()
        if db.execute("SELECT 1 FROM field_meetings").fetchone():
            print("Field meetings already exist - demo meetings NOT added.")
            return
        if not db.execute("SELECT 1 FROM users WHERE username='sameer'").fetchone():
            db.execute("""INSERT INTO users (username, full_name, password_hash, role, phone, created_at)
                          VALUES ('sameer', 'Sameer Khan', ?, 'stage3', '9876512341', ?)""",
                       (generate_password_hash("demo123"), crm.now_str()))
        field = [r[0] for r in db.execute("SELECT id FROM users WHERE role='stage3' AND active=1 ORDER BY id")]
        leads = db.execute("""SELECT id, name, city, state, stage2_owner_id FROM leads
                              WHERE phase IN ('stage2','won') ORDER BY id LIMIT 10""").fetchall()
        if len(leads) < 4:
            leads = db.execute("SELECT id, name, city, state, stage2_owner_id FROM leads ORDER BY id LIMIT 10").fetchall()
        boss = db.execute("SELECT id FROM users WHERE role='admin' ORDER BY id LIMIT 1").fetchone()[0]
        now = crm.now()
        at = lambda days, hh, mm=0: (now + timedelta(days=days)).replace(hour=hh, minute=mm, second=0).strftime("%Y-%m-%d %H:%M:%S")
        # (days from today, hour, kind, status, checked in, interest, next step, note)
        plan = [
            (0, 11, "Physical meeting", "scheduled", True, None, None, None),
            (0, 16, "Site visit", "scheduled", False, None, None, None),
            (-1, 15, "Physical meeting", "scheduled", False, None, None, None),          # result missing
            (1, 12, "Agreement signing", "scheduled", False, None, None, None),
            (2, 10, "Site visit", "scheduled", False, None, None, None),
            (4, 17, "Centre inspection", "scheduled", False, None, None, None),
            (-2, 11, "Physical meeting", "met", True, "High", "Ready to sign / pay",
             "Met with both partners at their shop. Liked the VR demo video, asked for the agreement copy."),
            (-3, 14, "Site visit", "met", True, "Medium", "Wants to see a live centre",
             "Saw the 600 sq ft space near the temple road. Good footfall; wants to visit the Pune centre first."),
            (-4, 18, "Physical meeting", "not_met", True, None, "Needs another meeting",
             "Client was travelling, spoke on phone. Asked to come again next week."),
            (-5, 12, "Physical meeting", "rescheduled", False, None, None, "Client asked to move to next Monday."),
        ]
        coords = [(19.9975, 73.7898), (18.5204, 73.8567), (21.1702, 72.8311), (23.0225, 72.5714), (26.9124, 75.7873)]
        n = 0
        for i, (d, hh, kind, status, ci, interest, nxt, note) in enumerate(plan):
            if i >= len(leads):
                break
            l = leads[i]
            fid = field[i % len(field)]
            when = at(d, hh)
            booked = l["stage2_owner_id"] or boss
            lat, lng = coords[i % len(coords)]
            done = status != "scheduled"
            db.execute("""INSERT INTO field_meetings (lead_id, field_user_id, scheduled_at, kind, place, brief, status,
                          outcome_note, interest, next_step, checkin_at, checkin_lat, checkin_lng, checkin_acc,
                          created_by, created_at, done_at, done_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (l["id"], fid, when, kind, ", ".join(x for x in (l["city"], l["state"]) if x) or "Client's office",
                        "Interested in a 2-headset VR darshan centre. Carry the brochure and the agreement draft.",
                        status, note, interest, nxt,
                        when if ci else None, lat if ci else None, lng if ci else None, 18 if ci else None,
                        booked, at(min(d, 0) - 2, 10), at(d, hh + 1) if done else None, fid if done else None))
            crm_text = f"{kind} booked for field team on {when[:16]}"
            db.execute("INSERT INTO activities (lead_id, user_id, kind, text, created_at) VALUES (?,?,?,?,?)",
                       (l["id"], booked, "meeting", crm_text, at(min(d, 0) - 2, 10)))
            n += 1
        db.commit()
        print(f"Category 3 demo: {n} field meetings for {len(field)} field people (sameer / demo123 added)")


def seed_field_user():
    """A Field Meetings (stage3) demo login, so every role can be tried."""
    with crm.app.app_context():
        db = crm.get_db()
        if not db.execute("SELECT 1 FROM users WHERE role='stage3'").fetchone():
            db.execute("""INSERT INTO users (username, full_name, password_hash, role, phone, created_at)
                          VALUES ('farhan', 'Farhan Shaikh', ?, 'stage3', '9876512340', ?)""",
                       (generate_password_hash("demo123"), crm.now_str()))
            db.commit()
            print("Field demo login added: farhan / demo123")
        for un, name, role in (("bdadmin", "Bhavna Desai", "bd_admin"), ("opsadmin", "Om Prakash Rao", "ops_admin")):
            if not db.execute("SELECT 1 FROM users WHERE role=?", (role,)).fetchone():
                db.execute("""INSERT INTO users (username, full_name, password_hash, role, created_at)
                              VALUES (?, ?, ?, ?, ?)""", (un, name, generate_password_hash("demo123"), role, crm.now_str()))
                db.commit()
                print(f"Area admin demo login added: {un} / demo123")


def refuse_on_live():
    if os.environ.get("CRM_HTTPS") == "1" and "--i-know-this-is-live" not in sys.argv:
        sys.exit("This looks like a live server (CRM_HTTPS=1). Demo data is for trying the CRM out only.")


if __name__ == "__main__":
    refuse_on_live()
    if "--field" in sys.argv:
        seed_field_user()
        seed_field_demo()
    elif "--opps" in sys.argv:
        seed_opps_demo()
        seed_field_user()
    elif "--ops" in sys.argv:
        seed_ops_demo()
        seed_opps_demo()
    else:
        main()
