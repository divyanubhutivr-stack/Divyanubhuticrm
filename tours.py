"""
Guided tours: arrows + notes that walk every new login through each screen.

A tour starts by itself the first time a person opens a screen; after "Finish" or "Skip" it
doesn't come back (remembered per login, on every device). The ▶ Page tour button in the top bar
replays it, and /help lists every tour for the person's role.

Step = (target, title, text)
  target: CSS selector(s); the first *visible* match gets the spotlight and the arrow.
          Several selectors separated by commas cover desktop sidebar + phone bottom bar.
          None = a centred card (welcome / wrap-up). Steps whose target isn't on the page are skipped.
"""
from flask import jsonify, render_template, request, url_for

core = None

ALL_SALES = ("admin", "bd_admin", "stage1", "stage2", "stage3")
OPS = ("staff", "franchise", "supervisor", "central", "ops_admin")
EVERYONE = ALL_SALES + OPS
OPS_ALL = OPS + ("admin",)


def nav(href):
    """Sidebar link or the phone's bottom-bar link with this address."""
    return f'.side-nav a[href="{href}"], .bottom-nav a[href="{href}"]'


BELL = ("#bell", "🔔 Alerts", "Everything that needs you shows here: follow-ups due, approvals, new tickets and messages. "
        "It also pops up and plays a sound. Tap “Turn on pop-up alerts” inside to get phone/desktop notifications.")
HELP = ("#tour-help", "▶ Page tour: always here", "Tap this any time to see this guide again for the screen you are on. "
        "Every guide for your role is listed under “Guides” next to your name.")
MENU = (".bottom-nav [data-nav-toggle]", "☰ Menu", "On a phone, the bar at the bottom has your main screens. "
        "Tap Menu for every other screen, your guides and Log out.")

# key -> dict(endpoints, roles, title, steps)
TOURS = {
    # ------------------------------------------------------------------ Sales: Admin
    "admin_hub": dict(
        endpoints=("admin_hub",), roles=("admin",), title="Admin: your three areas",
        steps=[
            (None, "Welcome, Admin 🙏",
             "The CRM has three separate areas: Business development, Operations and Admin. "
             "Each team only logs in to, and sees, its own area. You can see all three."),
            ("[data-tour=ws-switch]", "Switch area", "Jump between Business development, Operations and Admin. "
                                                    "The menu below only shows the links for the area you are in."),
            ("[data-tour=ws-bd]", "Business development", "Calls and leads: Category 1 First Impression, Category 2 Closing and "
                                                          "Category 3 Field meetings, plus tenders and opportunities."),
            ("[data-tour=ws-ops]", "Operations", "Stations, franchise owners, staff, payments and tickets."),
            ("[data-tour=ws-admin]", "Admin", "Logins for every team, security log, backups and settings."),
            BELL, HELP, MENU,
        ]),
    "admin_home": dict(
        endpoints=("home",), roles=("admin", "bd_admin"), title="Admin: Calls dashboard",
        steps=[
            (None, "Business development: calls dashboard 🙏",
             "This 1-minute guide shows you where everything is. Use Next / Back, or the arrow keys. "
             "You can skip it and watch it again any time with the ▶ Page tour button at the top."),
            (".kpis", "Today at a glance", "Leads, calls, transfers, conversions and money: the numbers update live as your team works."),
            ('.page-head .btn.primary', "Allot leads", "New or imported leads wait here until you give them to a First Impression caller."),
            ("[data-tour=funnel]", "Sales funnel", "See how many leads are at each step, from first call to centre live."),
            ("[data-tour=team-today]", "Team today", "Every caller's calls, talk time and leads today. Click a name to manage their login."),
            (nav("/leads"), "All leads", "Search, filter, allot and open any lead."),
            (nav("/transfers"), "Transfers", "Qualified leads handed over by callers. Assign each one to a closer; the number shows how many are waiting."),
            (nav("/team"), "Team & logins", "Create logins for callers, closers and field staff, reset passwords, and see training progress."),
            (nav("/import"), "Import leads", "Upload an Excel, CSV or PDF list; the CRM reads names and phones and lets you allot the whole list."),
            (nav("/sop"), "Calling SOP & training", "The script and rules your callers learn. You can edit it and add videos or PDFs."),
            (nav("/ops/"), "Operations", "Stations, franchise owners, staff, billing, devices and tickets live here: a separate workspace you also control."),
            (nav("/ops/opportunities"), "Business opportunities", "Tenders, immersive domes, immersive rooms and special requests, with every meeting: with whom, when and how it went."),
            ('.top-actions .btn.primary', "Add one lead", "For a single walk-in or referral."),
            BELL, HELP, MENU,
            (None, "You're ready ✨", "Next step: create your team's logins in Team & logins, then import or add leads."),
        ]),
    "leads": dict(
        endpoints=("leads",), roles=ALL_SALES, title="Leads list",
        steps=[
            (".tabs", "Views", "Switch between your call queue, follow-ups, retries and finished leads."),
            (".filters", "Search & filter", "Find a lead by name, phone or city, or filter by temperature, owner or imported list."),
            ("#bulk-bar", "Allot many at once", "Tick leads (or Select all), choose a caller and press Allot."),
            (".leads-tbl", "Every lead in one row", "📞 shows how many times the lead was called. Click a name to open the lead and call."),
        ]),
    "lead_detail": dict(
        endpoints=("lead_detail",), roles=("admin", "bd_admin", "stage1", "stage2"), title="Calling a lead",
        steps=[
            (None, "This is a lead's page", "Everything about one prospect: who they are, every call, and what happens next."),
            (".call-counter", "Times called", "How many times this lead has been called, and missed calls in a row."),
            (".lh-actions", "Dial or WhatsApp", "Dial opens your phone's dialler; WhatsApp opens a chat with this number."),
            ("[data-call-start]", "▶ Start call", "Starts the timer, records the call and writes a live transcript. Press ■ Stop when done; "
                                              "then fill in what happened."),
            ("#speech-lang", "Transcript language", "Pick Hindi, English, Gujarati or Marathi for the live transcript."),
            (".quick", "Quick results", "Didn't connect? One tap saves Busy / No answer / Switched off and schedules the retry automatically."),
            (".next-banner", "Next step", "The next call or meeting, with a countdown. You get an alert when it's due."),
            (".handover", "Handover note", "What the First Impression caller learned before transferring this lead."),
            ("#field", "Field meetings", "Book an in-person meeting or site visit; the field team gets it with your brief."),
            ("[data-tour=history]", "Conversation history", "Every call with its recording, transcript and notes, newest first."),
        ]),
    "pipeline": dict(
        endpoints=("pipeline",), roles=("admin", "bd_admin", "stage1", "stage2"), title="Pipeline",
        steps=[(".board", "Pipeline board", "Every open lead by stage, left to right. Click a card to open it.")]),
    "partners": dict(
        endpoints=("partners",), roles=("admin", "bd_admin", "stage1", "stage2"), title="Partners & payments",
        steps=[(".kpis", "Money in", "Collected vs pending for converted franchise partners."),
               (".tabs", "Payment status", "Fully paid, partly paid, pending and overdue partners.")]),
    "transfers": dict(
        endpoints=("transfers",), roles=("admin", "bd_admin"), title="Transfers",
        steps=[(None, "Transfers inbox", "Leads that callers qualified and handed over. Read the handover note, choose a closer and press Assign."),
               ("main form .btn.primary", "Assign", "The closer sees the lead in their queue immediately.")]),
    "team": dict(
        endpoints=("team",), roles=("admin", "bd_admin"), title="Team & logins",
        steps=[(".member-grid", "Your team", "Each card shows calls and training progress. Click to change details, reset a password or switch a login off."),
               (".g-team .sticky", "Add a team member", "Choose a login ID and password, pick the category, and share the password privately. "
                                                     "First Impression callers must finish training before their leads unlock.")]),
    "import": dict(
        endpoints=("import_leads",), roles=("admin", "bd_admin"), title="Import leads",
        steps=[("#drop", "Drop your file here", "Excel, CSV or PDF. You'll see the whole list before anything is saved."),
               ("[data-tour=lists]", "Imported lists", "Each list keeps its name, so you can track how many are allotted and called.")]),
    "sop_manage": dict(
        endpoints=("sop_manage",), roles=("admin", "bd_admin"), title="Edit the SOP",
        steps=[(".sec-row", "Sections", "Edit, reorder, hide or attach videos/PDFs to each section. Ticked sections are part of the compulsory training."),
               ("#general", "Company documents", "Brochure, pitch deck, intro video: shown at the top of the SOP."),
               ('.page-head .btn.primary', "Change the entire SOP", "Upload a new Word / PDF SOP in one go. A backup is kept, so you can undo.")]),
    "reports": dict(
        endpoints=("reports",), roles=("admin", "bd_admin"), title="Reports",
        steps=[(".filters", "Pick the dates", "Any range: today, this week, this month or custom."),
               (".kpis", "Results", "Calls, connects, transfers and conversions for that period, with the team table below.")]),

    # ------------------------------------------------------------------ Sales: callers / closers
    "member_home": dict(
        endpoints=("home",), roles=("stage1", "stage2"), title="My Day",
        steps=[
            (None, "Welcome! This is your day 🙏", "This quick guide shows how to work your leads. Use Next, or the arrow keys."),
            (".progress-card", "Your leads", "How many leads you have, how many are done, in progress, or not called yet."),
            ('.page-head .btn.primary', "Start calling", "Opens your queue, with the most urgent lead first."),
            ("[data-tour=call-now]", "🔔 Call now", "Follow-ups and retries that are due. Call these first."),
            ("[data-tour=new-leads]", "✨ New leads", "Leads never called yet."),
            (nav("/leads?view=queue"), "Call queue", "All your leads in order of what to do next."),
            (nav("/pipeline"), "Pipeline", "Your open leads by stage."),
            (nav("/sop"), "Calling SOP", "The script, the 6 questions and how to handle objections. Open it during calls."),
            BELL, HELP, MENU,
            (None, "Tip", "After every call, record what happened; the CRM sets the next follow-up and reminds you on time."),
        ]),
    "training": dict(
        endpoints=("training",), roles=("stage1",), title="Training",
        steps=[
            (None, "Welcome to the team! 🎓", "Before your leads unlock, finish this short training. It teaches you exactly how to talk to "
                                            "franchise prospects. It takes about 45 minutes."),
            (".module-list", "Your modules", "Do them in order. Each one has a script, examples, and sometimes a video you must watch."),
            (".module.next", "Start here", "Your next module is highlighted. Read it fully, then press “I understood this”."),
            (".module.quiz", "The quiz", "10 questions at the end. Score 80% to pass; you can retry."),
            (None, "After you pass", "Your leads unlock and the CRM shows your call queue. The SOP stays available any time."),
        ]),
    "training_module": dict(
        endpoints=("training_module",), roles=("stage1",), title="A training module",
        steps=[(".module-steps", "Progress", "Where you are in the training."),
               ("#lesson-done", "Finish the module", "When you have read everything (and watched required videos), press this to go on.")]),

    # ------------------------------------------------------------------ Sales: field team
    "field_home": dict(
        endpoints=("field_home",), roles=("stage3", "bd_admin", "admin"), title="Field meetings",
        steps=[
            (None, "Your meetings 🤝", "Closers and the Admin book in-person meetings and site visits for you. They all appear here."),
            (".kpis", "At a glance", "Today's meetings, results still missing, and what's coming up."),
            (".fm-list", "A meeting", "Tap a meeting to see the address, the brief, and to check in and record the result."),
            BELL, HELP, MENU,
        ]),
    "field_meeting": dict(
        endpoints=("field_meeting",), roles=("stage3",), title="At a meeting",
        steps=[("#checkin", "📍 Check in", "When you reach the place, tap this; your GPS location and time are saved."),
               ("#outcome", "Record what happened", "Met, not met, rescheduled or cancelled, with notes and a photo. "
                                                   "It goes straight back to the closer's queue.")]),

    # ------------------------------------------------------------------ Operations
    "ops_staff_home": dict(
        endpoints=("ops.home",), roles=("staff",), title="My station",
        steps=[
            (None, "Welcome to Divya Anubhuti 🙏", "This short guide shows you your daily work in the app."),
            ("[data-tour=checkin]", "✋ Check in", "Tap this when you arrive. Tap Check out when you leave."),
            ("[data-tour=open-station]", "Open / close the station", "Open the station when you are ready for visitors; close it for the day at night. "
                                                                  "Your supervisor sees these times."),
            ("[data-tour=my-training]", "🎓 Training", "Short lessons: how to pitch, close and behave at the station. Finish all of them."),
            ("[data-tour=ticket]", "🛠 Something broken?", "Raise a ticket with a photo; the supervisor is alerted at once."),
            ("[data-tour=news]", "📢 Announcements", "Messages from Divya Anubhuti. Press “Got it” after reading."),
            BELL, HELP, MENU,
        ]),
    "ops_franchise_home": dict(
        endpoints=("ops.home",), roles=("franchise",), title="Franchise dashboard",
        steps=[
            (None, "Welcome, partner 🙏", "This guide shows how to run your stations with Divya Anubhuti in the app."),
            (".kpis", "Your money", "Today's sales, this month, pending dues to Divya Anubhuti and your net margin."),
            ("[data-tour=pay-info]", "Where to pay", "Pay your dues here, then press “I've paid” on the station page."),
            ("[data-tour=missing-sales]", "Sales not entered", "Days your station was open but no sales were saved. Please fill them in."),
            ("[data-tour=stations-today]", "Stations today", "Open / closed status of each station. Click one to enter sales, expenses, payments and closures."),
            (nav("/ops/people"), "My staff", "Add your staff and upload their Aadhaar + signed staff agreement; until then their login stays locked."),
            (nav("/ops/agreements"), "Agreements", "Download the standard staff agreement template."),
            (nav("/ops/tickets"), "Tickets", "Report device, staffing, lighting or content problems."),
            (nav("/ops/learn"), "Guides & training", "The franchise operational guide and your staff's sales training."),
            BELL, HELP, MENU,
            (None, "Daily routine", "Every evening: enter the day's sales. Pay dues as agreed and press “I've paid”; dues reduce once approved."),
        ]),
    "ops_lead_home": dict(
        endpoints=("ops.home",), roles=("supervisor", "central", "ops_admin", "admin"), title="Operations dashboard",
        steps=[
            (None, "Operations dashboard 📍", "Live view of your stations, money, staff, devices and tickets."),
            (".kpis", "Live numbers", "Stations open now, closed today, today's sales, Divya Anubhuti's share this month, and dues outstanding."),
            ("[data-tour=approvals]", "Payments to approve", "Franchise payments waiting for you. Dues reduce only after you approve (you can't approve your own entry)."),
            ("[data-tour=stations-today]", "Stations today", "Red / yellow rows need attention: not opened or closed."),
            ("[data-tour=staff-today]", "Staff today", "Present, on leave, absent and not marked."),
            ("[data-tour=tickets]", "Open tickets", "Problems raised by stations; urgent ones first."),
            ("[data-tour=by-state]", "By state", "Gross sales, share and dues for each state."),
            ("[data-tour=biz]", "Business opportunities", "Tenders, immersive domes and rooms, special requests: open ones, meetings this week and close deadlines."),
            ('.page-head .btn.primary', "Send a broadcast", "Payment reminders, SOP notices, launches: to a station, a state, a region or pan-India."),
            (nav("/ops/stations"), "Stations", "All stations; central team adds stations and does master edits here."),
            (nav("/ops/people"), "People", "Franchise owners, staff and supervisors: switch IN / OUT, verify documents."),
            (nav("/ops/inventory"), "Devices", "Stock ledger: warehouse, stations, repair."),
            (nav("/ops/reports"), "Reports", "By station, state, region and channel. Super Admin downloads the month-end Excel here."),
            BELL, HELP, MENU,
        ]),
    "ops_station": dict(
        endpoints=("ops.station",), roles=OPS_ALL, title="Station page",
        steps=[
            ("[data-tour=station-status]", "Status & opening", "Live status. Open the station in the morning and close it at night."),
            (".kpis", "This station's money", "Sales, Divya Anubhuti's share, expenses, net margin and pending dues."),
            ("#sales", "Daily sales", "Enter the total for the day; the share is calculated and added to dues automatically."),
            ("#dues", "Dues & payments", "After paying, use “I've paid”, with the UTR and a screenshot. It shows as approved once checked."),
            ("#expenses", "Expenses", "Salary, rent, electricity…, used for your net margin."),
            ("#staff", "Staff today", "Mark attendance; 2+ days off in a row are flagged."),
            ("#closure", "Closures", "If the station must close: choose the type, give the exact reason and the reopening date."),
            ("#devices", "Devices", "Headsets and chairs here; mark how many are not working."),
        ]),
    "ops_people": dict(
        endpoints=("ops.people",), roles=("franchise", "supervisor", "central", "ops_admin", "admin"), title="People",
        steps=[("main .tbl", "Everyone and their documents", "🔒 means a document is missing and that login is locked."),
               ("[data-tour=add-person]", "Add a person", "Choose the role, login ID and password. Staff need a station; supervisors need their states.")]),
    "ops_person": dict(
        endpoints=("ops.person",), roles=OPS_ALL, title="Profile & documents",
        steps=[("#docs", "Documents & KYC", "Upload Aadhaar (masked) and signed agreements. Supervisors verify or reject them.")]),
    "ops_payments": dict(
        endpoints=("ops.payments",), roles=("franchise", "supervisor", "central", "ops_admin", "admin"), title="Payments",
        steps=[(".tabs", "Status", "Waiting for approval, approved and rejected."),
               (".approve-form", "Approve or reject", "Check the money reached the account, then approve. To reject, write the reason."),
               ("[data-tour=dues-table]", "Pending dues", "What each station still owes Divya Anubhuti.")]),
    "ops_attendance": dict(
        endpoints=("ops.attendance",), roles=OPS_ALL, title="Attendance",
        steps=[(".att-strip", "Today's count", "Present, leave, absent and not marked."),
               ("[data-tour=att-staff]", "Mark attendance", "Choose a status for each person and press Save. Leave streaks show automatically."),
               ("[data-tour=att-stations]", "Opening & closing", "When each station opened and closed; late openings are marked.")]),
    "ops_tickets": dict(
        endpoints=("ops.tickets",), roles=OPS_ALL, title="Tickets",
        steps=[("#new", "Raise a ticket", "Choose the type, write a short title, add a photo. Tick Urgent if the station can't run."),
               (".tabs", "Track them", "Open, in progress, resolved. Supervisors update the status; you can close your own ticket.")]),
    "ops_broadcasts": dict(
        endpoints=("ops.broadcasts",), roles=OPS_ALL, title="Announcements",
        steps=[("#compose", "Send a broadcast", "Choose the kind and who gets it: one station, a state, a region or pan-India; owners, staff or both."),
               (".bc", "Messages", "Each message; press “Got it” to confirm you've read it. Senders see how many have read it.")]),
    "ops_inventory": dict(
        endpoints=("ops.inventory",), roles=("franchise", "supervisor", "central", "ops_admin", "admin"), title="Devices",
        steps=[("main .tbl", "Summary", "Total, warehouse, repair and at stations: working vs not working."),
               ("[data-stock-form]", "Record a movement", "New stock, dispatch to a station, returns, repair or scrap; the ledger updates every count.")]),
    "ops_agreements": dict(
        endpoints=("ops.agreements",), roles=("franchise", "supervisor", "central", "ops_admin", "admin"), title="Agreements & KYC",
        steps=[("[data-tour=templates]", "Templates", "Download the standard agreement, fill it, get it signed and upload it on the person's page."),
               ("[data-tour=repo]", "Repository", "Every uploaded agreement and ID, filterable by state; verify or reject here.")]),
    "ops_learn": dict(
        endpoints=("ops.learn",), roles=OPS_ALL, title="Guides & training",
        steps=[(".guide-list", "Lessons", "Open each one, read it, and press “Mark as done”. ✓ shows what you've finished.")]),
    "ops_reports": dict(
        endpoints=("ops.reports",), roles=("franchise", "supervisor", "central", "ops_admin", "admin"), title="Operations reports",
        steps=[(".kpis", "The month", "Gross revenue, Divya Anubhuti's share, payments approved and dues."),
               ('.page-head .btn.primary', "Month-end report", "One Excel file with sales, payments, expenses, attendance, closures, tickets and devices.")]),
    "ops_opps": dict(
        endpoints=("ops.opportunities",), roles=("central", "ops_admin", "bd_admin", "admin"), title="Business opportunities",
        steps=[
            (None, "Business opportunities 💼", "Tenders, immersive domes, immersive rooms and special requests: one place for the client, the value, every meeting and the next step."),
            ("[data-tour=opp-add]", "Add an opportunity", "Choose the type and give it a title. Client, contact, value, deadline and tender number can be added now or later."),
            ("[data-tour=opp-kpis]", "At a glance", "Open opportunities and their value, won deals, meetings in the next 7 days and deadlines in the next 14 days."),
            ("[data-tour=opp-types]", "By type", "Tap a type to see only tenders, domes, rooms or special requests. Tap again to see everything."),
            ("[data-tour=opp-list]", "The list", "Stage, value, deadline (red when passed), the next meeting or step, and how many meetings were held. Open one for its full story."),
            ("[data-tour=opp-upcoming]", "Coming up", "Your next planned meetings. On the day they also appear in the 🔔 bell, with a pop-up an hour before."),
            ("[data-tour=opp-meetings]", "All meetings", "Every meeting across all opportunities: coming up, ones still to write up, and done."),
        ]),
    "ops_opp": dict(
        endpoints=("ops.opportunity",), roles=("central", "ops_admin", "bd_admin", "admin"), title="An opportunity",
        steps=[
            ("[data-tour=opp-stage]", "Stage", "New → Contacted → Meeting → Proposal / bid → Negotiation → Won. Mark Lost with the reason, or put it On hold."),
            ("[data-tour=opp-meet-btn]", "Plan or log a meeting", "Plan one ahead (date, time, with whom, agenda), or log one that happened: how it went, the result and the next step."),
            ("[data-tour=opp-meetings-list]", "Meeting history", "Every meeting: when, with whom, who went from our side, what was discussed and agreed. Past planned meetings turn red until written up."),
            ("[data-tour=opp-next]", "Next step", "Always keep one next step with a date, so nothing is forgotten."),
            ("[data-tour=opp-files]", "Documents", "Tender papers, proposals, quotations, drawings, the PO: all kept with the opportunity."),
            ("#activity", "Notes & history", "Add quick notes (a call, an email). Stage changes, meetings and uploads are recorded here automatically."),
        ]),
    "ops_opp_meetings": dict(
        endpoints=("ops.opp_meetings",), roles=("central", "ops_admin", "bd_admin", "admin"), title="Business meetings",
        steps=[("[data-tour=opp-meet-tabs]", "Meetings", "Coming up, To update (past meetings with nothing written yet) and Done, with how each one went."),
               ("main .tbl", "Write it up", "Press “Write how it went” after each meeting: what was discussed, the result and the next step.")]),
    "ops_locked": dict(
        endpoints=("ops.locked",), roles=OPS, title="Unlock your login",
        steps=[(".check-list", "What's needed", "Upload each document on this list. ✓ means it's done."),
               (".lock-card form", "Upload", "Choose the document, pick the file (a clear photo or PDF) and press Upload.")]),
}


def tour_for(endpoint, role):
    for key, t in TOURS.items():
        if endpoint in t["endpoints"] and role in t["roles"]:
            return key, t
    return None, None


def _steps(t):
    return [dict(t=s[0], title=s[1], text=s[2]) for s in t["steps"]]


def register(app_module):
    global core
    core = app_module
    app = core.app
    with app.app_context():
        db = core.get_db()
        db.execute("""CREATE TABLE IF NOT EXISTS tour_done (
                        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        tour_key TEXT NOT NULL, done_at TEXT NOT NULL, PRIMARY KEY (user_id, tour_key))""")
        db.commit()

    @app.context_processor
    def _tour_ctx():
        def tour_state():
            u = core.current_user()
            if not u:
                return None
            key, t = tour_for(request.endpoint or "", u["role"])
            if not key:
                return None
            done = core.get_db().execute("SELECT 1 FROM tour_done WHERE user_id=? AND tour_key=?",
                                         (u["id"], key)).fetchone()
            return dict(key=key, auto=not done and request.method == "GET")
        return dict(tour_state=tour_state)

    @app.route("/api/tour/<key>")
    @core.login_required
    def api_tour(key):
        t = TOURS.get(key)
        if not t or core.current_user()["role"] not in t["roles"]:
            return jsonify(ok=False), 404
        return jsonify(ok=True, key=key, title=t["title"], steps=_steps(t))

    @app.route("/api/tour/<key>/done", methods=["POST"])
    @core.login_required
    def api_tour_done(key):
        if key in TOURS:
            db = core.get_db()
            db.execute("INSERT OR IGNORE INTO tour_done (user_id, tour_key, done_at) VALUES (?,?,?)",
                       (core.current_user()["id"], key, core.now_str()))
            db.commit()
        return jsonify(ok=True)

    @app.route("/help", methods=["GET", "POST"])
    @core.login_required
    def help_tours():
        u = core.current_user()
        db = core.get_db()
        if request.method == "POST":           # "show all guides again"
            db.execute("DELETE FROM tour_done WHERE user_id=?", (u["id"],))
            db.commit()
            from flask import flash, redirect
            flash("All guides will show again as you open each screen.", "ok")
            return redirect(url_for("help_tours"))
        done = {r[0] for r in db.execute("SELECT tour_key FROM tour_done WHERE user_id=?", (u["id"],))}
        items = []
        for key, t in TOURS.items():
            if u["role"] not in t["roles"]:
                continue
            url = _tour_url(t["endpoints"][0], u)
            items.append(dict(key=key, title=t["title"], n=len(t["steps"]), done=key in done, url=url,
                              first=t["steps"][0][2]))
        return render_template("help.html", items=items)


# screens that need an id: open the first one this person can see
def _tour_url(endpoint, u):
    db = core.get_db()
    try:
        if endpoint in ("lead_detail",):
            row = db.execute("SELECT id FROM leads WHERE stage1_owner_id=? OR stage2_owner_id=? OR ? IN ('admin','bd_admin') ORDER BY id LIMIT 1",
                             (u["id"], u["id"], u["role"])).fetchone()
            return url_for(endpoint, lead_id=row[0]) + "?tour=1" if row else None
        if endpoint == "field_meeting":
            row = db.execute("SELECT id FROM field_meetings WHERE field_user_id=? ORDER BY id DESC LIMIT 1", (u["id"],)).fetchone()
            return url_for(endpoint, mid=row[0]) + "?tour=1" if row else None
        if endpoint == "training_module":
            return None
        if endpoint == "ops.station":
            import operations
            sts = operations.stations()
            return url_for(endpoint, sid=sts[0]["id"]) + "?tour=1" if sts else None
        if endpoint == "ops.person":
            return url_for(endpoint, uid=u["id"]) + "?tour=1" if u["role"] in OPS else None
        if endpoint == "ops.locked":
            return None
        if endpoint == "ops.opportunity":
            row = db.execute("SELECT id FROM opp_items ORDER BY updated_at DESC LIMIT 1").fetchone()
            return url_for(endpoint, oid=row[0]) + "?tour=1" if row else None
        return url_for(endpoint) + "?tour=1"
    except Exception:
        return None
