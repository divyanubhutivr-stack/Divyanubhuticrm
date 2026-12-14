# Divyanubhuti – Franchise Sales CRM & Operations

One app with one login, in two parts:
- **Sales CRM:** every franchise lead, from the first call to a signed partner.
- **Operations:** running the stations afterwards (direct centres, franchise stations and B2B sites). This covers onboarding with KYC, attendance, automatic revenue-share billing, payment approvals, devices, tickets and broadcasts.

Built with **Python + Flask + SQLite**: no licence fees and no per-user charges. To put it online, see **[DEPLOY.md](DEPLOY.md)**.

## How the team works in it

**Three separate areas, three separate logins.** The front page shows only three choices: **Operations team**, **Business development** and **Admin**. Each person picks their team and then logs in with their own ID and password. A login only works through its own team; if someone picks the wrong one, the CRM says which team their login belongs to. Nobody sees another team's screens, except the Admin.

| Area | Who logs in here |
|---|---|
| 📞 **Business development** | Calls and leads: Category 1 First Impression, Category 2 Closing Team, Category 3 Field meetings |
| 📍 **Operations team** | Central team, Supervisors, Franchise owners, Station staff |
| 🛡️ **Admin** | The CRM Admin. Lands on the **Admin home** with a summary of all three areas. The switch at the top of the menu (Business dev. / Operations / Admin) changes area, and the menu shows only that area's links |

| Who | What they do |
|---|---|
| **Admin** | Creates every login (ID + password), imports leads, allots them to the First Impression team, assigns transfers to closers, and sees all dashboards, reports and payments |
| **First Impression** (Category 1) | Must **finish the training and pass the quiz first**. Then calls their allotted leads, qualifies them and transfers the good ones to the Closing Team |
| **Closing Team** (Category 2) | Works only the leads assigned to them (meetings, site visits, proposals, conversion, payments). Can *view* every other lead's status but can't change it |
| **Field Meetings** (Category 3) | Only does in-person meetings and site visits. Closers or the Admin book a meeting on a lead; the field person sees only their own meetings. They check in with GPS at the place, record the outcome (and a photo), and the result goes straight back to the closer's queue |

**Operations: 5 access levels**

| Level | Who | Sees and does |
|---|---|---|
| 1 | **Station staff** | Only their station. Check in / out, open and close the station, raise tickets, sales training. **Locked until Aadhaar (masked) and a signed staff agreement are uploaded** |
| 2 | **Franchise owner** | Only their own stations (1 to 10+). Adds staff and uploads their KYC, enters daily sales and expenses, sees dues and net margin, sends payments for approval, logs closures. **Locked until their signed agreement with Divyanubhuti is uploaded** |
| 3 | **Supervisor** | Only the states in their zone. Live station status, approves payments, verifies documents, handles tickets, sends broadcasts to their states |
| 4 | **Central team** | Pan-India. Master edit (stations, owners, staff IN / OUT), approvals, stock ledger, pan-India broadcasts and reports |
| 5 | **Super Admin** (the CRM Admin) | Everything in Sales and Operations, plus Operations settings and the month-end Excel report |

**Lead journey:** Admin allots → First call → Qualify (temperature, budget, location, funds, VR, station) → Follow-ups and automatic retries → Transfer with a handover note → Admin assigns a closer → Meeting / visit / proposal → **Converted** → Payments → Centre setup checklist → Centre live 🎉

## Newer tools

- **Signing in:** login ID in any letter case, or the mobile number saved on the login. Show/hide password, Caps Lock warning, "Keep me signed in" (untick on shared computers). Everyone can change their own password; admins can create a one-time **temporary password** (e.g. `Ganga-4821-Diya`) that must be replaced at the next sign-in.
- **Department links** (Super Admin): a private sign-in link per team; optional "links only" front page.
- **My tasks** (Super Admin): tasks, meetings, calls and reminders with bell alerts (30 min before tasks, 1 hour before meetings).
- **Google Sheets** (Business Dev. Admin / Super Admin): connect a sheet shared as "Anyone with the link: Viewer"; new rows become leads (optionally allotted automatically) or Super Admin tasks; auto-sync every 15 min to 24 h. Works with Google Forms.
- **Hiring** (Super Admin, Operations Admin, Central team, Business Dev. Admin): open a job, share its public apply link, move candidates through Applied → Screening → Interview → Offer → Hired, interview reminders, ready-made WhatsApp messages, and **Hire** creates the CRM login with a temporary password and a welcome message.
- **Storage** (admins): space used and left, and safe clean-up of old files.

## Main features

- **Call console** on every lead: **▶ Start call** starts a timer, records audio from the microphone and writes a **live transcript with timestamps** (Hindi, English, Gujarati, Marathi). **■ Stop** saves everything with the call.
- **Times called**: every lead shows how often it has been called and how many calls in a row were missed. Each call in the history is numbered (Call #1, #2…).
- **Call result form**: result (Connected / Busy / No answer / Switched off / Call back later / Not interested / Wrong number), temperature (Cold / Normal / Hot / Very Important / Premium), budget (1–2, 2–3, 3–4, 4–5, 5 Lakh+), *Has location / Funds ready / Has VR setup / Has station*, location type, summary, and next step.
- **Automatic retries**: Busy → retry in 1 hour, No answer → 2 hours, Switched off → 3 hours. After 6 misses in a row the retry moves to the next morning.
- **Alerts**: the 🔔 bell, a pop-up and a sound when a follow-up, meeting or retry is due, with Snooze 15 min. Turn on desktop pop-ups from the bell menu.
- **My Day** for each member: leads allotted, done / in progress / not called yet, due now, later today, meetings, and calls and talk time today.
- **Command Centre** for the admin: sales funnel, revenue collected vs pending, calls per day, temperature, budget, readiness, location types, team leaderboard, and action items.
- **Pipeline** board, **Transfers** inbox, **Partners & payments** (full / partial / pending, balance, due dates, overdue list, centre setup checklist), **Reports** for any date range, and CSV export of leads, calls and payments.
- **Training & SOP**: a 7-module calling course (company and franchise models, etiquette, Hindi/English script, the 6 qualifying questions, objection handling, closing and transfer, daily routine), a 10-question quiz with an 80% pass mark, and a printable one-page **Calling SOP**.
- **Admin edits the SOP inside the CRM** (Calling SOP → *Edit SOP & upload files*): change any section's text with a simple format (`## heading`, `- bullet`, `You:` / `Lead:` script lines, `Do:` / `Don't:`, tables, `> tip`) with a Preview button; add, reorder, hide or reset sections; choose which sections are part of the compulsory training. Attach **PDFs, videos (MP4/MOV/WEBM), audio, images, Word/PowerPoint/Excel, or YouTube / Google Drive links** (which play inside the CRM) to any section or to the top of the SOP. Mark an item **Required** and a trainee can't finish that module until they have watched the video to the end (skipping ahead doesn't count) or opened the file; Admin sees how many trainees have seen each item.
- **Change the entire SOP in one click** (Edit SOP → *Change the entire SOP*): upload a new SOP as **Word (.docx), PDF or text** — each Heading 1 (or biggest heading in a PDF) becomes a section — and press *Replace entire SOP now*, or preview it first. You can also download the current SOP as Word, edit it in Word and upload it back, or edit the whole SOP in one text box. Sections that keep their title keep their videos/PDFs and trainee progress; files from removed sections move to *Company documents*. A backup is saved before every replace, so any earlier version (or the original SOP) can be restored with one click.
- **Import leads (Admin → Import leads)**: upload an **Excel (.xlsx/.xls), CSV or PDF** file. The CRM finds the name, phone, city, email and other columns automatically (even with no column titles; in a PDF it reads tables, or any text line with a phone number). You see the whole list first, with ready / check / duplicate / no-phone marked, and can fix which column is which. Then name the list (e.g. "Ahmedabad Expo Dec") and allot it: share evenly, give all to one person, use a column in the file, or allot later. Each list can then be filtered on *All leads → List* and tracked on the Import page (how many are allotted and called). Scanned PDFs (photos of paper) can't be read.
- Duplicate phone numbers are blocked, and it works on phones and laptops (it can be installed on the home screen).
- **Field meetings:** book an in-person meeting from any lead (date, time, place, field person, brief). The field person gets a 🔔 reminder, checks in with GPS, records *met / not met / rescheduled / cancelled* with notes and a photo, and the lead's next step is set for the closer automatically.

**Help, guided tours and phones**
- **Guided tours with arrows:** the first time anyone opens a screen, a short tour dims the page, highlights each button or panel with a pulsing ring and a hand-drawn arrow, and explains it in one or two lines. Every role has its own tours: Admin, First Impression, Closing Team, Field, and all 4 Operations levels. Next / Back / Skip work by tap or arrow keys.
  - The **▶ Page tour** button at the top of every screen shows that screen's guide again, any time.
  - **guides** (under your name, or *Menu* on a phone) lists every guide for your role, with *Start this guide* and *Show all guides again*.
- **Made for phones:** a bottom bar with each role's main screens plus **☰ Menu** for the rest. Tables turn into easy-to-read cards, form fields are large enough to tap (and don't make iPhones zoom in), and at most 2 alert pop-ups show at a time. On a phone, tours point at the bottom bar or tell you to tap Menu.
  - Install it like an app: Android → ⋮ → *Add to Home screen*; iPhone → Share → *Add to Home Screen*. The steps are also on the Guides page.

**Operations**
- **Onboarding:** stations (franchise / direct / B2B, state, region, owner, revenue share %), with the mapping station → owner → staff.
  - KYC and agreement uploads, with **hard locks** until the documents are in. Supervisors verify or reject documents; a rejected document locks the login again.
  - The *Agreements & KYC* page holds downloadable standard templates and a central repository you can filter by state or pan-India.
- **Attendance:** station opening / closing times (late openings are flagged); staff check-in / out or marking by the owner (present / half day / leave / absent).
  - Consecutive leave days are counted and flagged.
  - Live counts of stations open, not opened, closed today, scheduled to close and permanently closed.
  - Closures need the exact reason, whether the station will reopen, and the expected date.
- **Finance:** daily sales entry per station automatically adds Divyanubhuti's share (e.g. 20%) to the station's dues. Owners press *I've paid* (UTR + screenshot), and dues go down only after a supervisor, central team member or Super Admin approves (maker-checker: nobody approves their own entry).
  - Expenses (salaries, rent, utilities…) feed a net-margin calculator.
  - Dashboards by station, state, region (North / South / East / West / Central), channel and pan-India, showing both gross revenue and Divyanubhuti's share.
- **Learning:** franchise operational guide (setup, daily routine, attendance rules, money, code of conduct) and staff sales training (pitch, closing and objections, grooming and on-site behaviour), with progress tracking. Central team edits the text and adds videos / PDFs.
- **Devices:** a central stock ledger (bought → warehouse → station → repair / scrap), station-wise deployed vs working devices, and staff marking broken units.
- **Tickets:** Hardware / device, Staffing / hiring, Infrastructure / lighting, Content issue / new content (with a photo). Supervisors and the central team get an instant pop-up and the 🔔 bell.
- **Broadcasts:** payment reminders, SOP compliance, launches and content alerts, sent pan-India, by region, state or single station, to owners and / or staff, with read receipts.
- **Month-end report (Super Admin):** one Excel file with summary, daily sales, payments, expenses, attendance, closures, tickets and devices.

**Business opportunities (Admin + Central team only)**
- **Types:** Tenders, Immersive dome, Immersive room, Special request (and Other).
- **Each opportunity records:**
  - client and contact
  - city / state
  - estimated value
  - deadline (tender submission / client date)
  - tender number and EMD
  - specs and scope
  - owner and source
  - stage: New → Contacted → Meeting done → Proposal / bid → Negotiation → Won / Lost (with reason) / On hold
- **Meetings:** plan them ahead (date, time, how, with whom, agenda), then write up how each one went: summary, positive / neutral / negative, next step. Past meetings with no write-up are flagged.
  - The 🔔 bell shows today's meetings, meetings to write up and deadlines within 3 days. A pop-up appears an hour before a meeting.
- **Documents:** tender papers, proposals, quotations, drawings, POs.
- **History:** notes plus an automatic log of every change.
- **Views:** a list with filters (type, stage, owner, search, sort by deadline / value), a *Business meetings* page (coming up / to update / done), a card on the Central dashboard, and an **Excel export** (opportunities + meetings).

---

## Part 1 – Run it on your laptop

1. Install **Python 3.10 or newer** from <https://www.python.org/downloads/>. On Windows, tick **"Add python.exe to PATH"**.
2. Open the `divya-crm` folder in VS Code, then open **Terminal → New Terminal** and run:

   **Windows**
   ```
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   python app.py
   ```
   **Mac**
   ```
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   python3 app.py
   ```
3. Open <http://localhost:5000>.

**First start:** the CRM asks for a one-time **setup code**. It is printed in the terminal and saved in `data/SETUP-CODE.txt`. Enter it and choose the Admin login and password.

**Want demo data to try it out?** Run `python seed_demo.py` once on an empty CRM. It creates about 46 sample leads, 6 demo stations and these logins (password `demo123`):
- **Sales:** `pooja`, `rahul` (callers), `sneha` (a new caller who must do the training), `neha` and `vikram` (closers).
- **Operations:** `kavita` (central team), `arjun` and `meera` (supervisors), `suresh`, `anita` and `deepak` (franchise owners), `rohit` and `amit` (station staff), `kiran` (staff with a missing document, which shows the lock).

To add only the Operations demo (with business opportunities): `python seed_demo.py --ops`.

**Demo mode (laptop only):** start with `CRM_DEMO=1` to try every role without passwords.
- Windows PowerShell: `$env:CRM_DEMO=1; python app.py`
- Mac / Git Bash: `CRM_DEMO=1 python app.py`

After you pick a team, the login page shows **Who are you?** with one button per role in that team (for example Central team, Supervisor, Franchise owner and Station staff under Operations). The forced *set your own password* page is skipped, and a yellow bar has **⇄ Switch role**. Demo mode never works on the website: `wsgi.py` turns it off, it is ignored over https, and `manage.py check` warns if it is set. To start fresh afterwards, stop the app and delete the `data` folder. **Never run it on the live CRM.**

**Tests:** `python tests/run_tests.py` runs the security, sales and operations tests on throw-away data.

---

## Part 2 – Put it online

See **[DEPLOY.md](DEPLOY.md)**. It covers PythonAnywhere (easiest) and your own server with Docker (automatic HTTPS), settings, backups and restore, server commands, and a launch checklist.

---

## About call recording & transcripts

- The browser records the **microphone of the device the CRM is open on**. It can't tap into the phone line itself. For both voices, either put the phone on **speaker next to the laptop**, or place the call from the laptop (for example with Windows **Phone Link**). On most Android phones, Chrome can't use the microphone during a normal phone call.
- The microphone only works on **https://** sites (like PythonAnywhere) or on `localhost`. It won't work if you open the app by a local network address such as `http://192.168…`.
- **Live transcripts** need **Chrome or Edge**. They use the browser's speech service, which sends the audio to Google for recognition. Hindi and English work well; Gujarati and Marathi may be less accurate.
- Tell every lead that the call is recorded. This is part of the SOP script.

## Customising

The lists at the top of `app.py` control the app: temperatures, budgets, location types, sources, statuses, retry times, franchise models and prices, payment modes, and the setup checklist.
Edit the SOP and training from inside the CRM (Admin → Calling SOP → Edit SOP). `training.py` only holds the original text (used by *Reset to original*) and the quiz. Uploaded SOP files are stored in `data/sop/`; uploads can be up to 500 MB (change with the `CRM_SOP_MAX_MB` setting). On a small hosting plan, put long videos on YouTube (Unlisted) or Google Drive and add them as links to save disk space. Colours are at the top of `static/style.css`.
Restart the app (on PythonAnywhere: **Reload**) after changes.

## Project files

```
divya-crm/
├── app.py              ← sales CRM: routes, database, logins, security
├── operations.py       ← Operations workspace (stations, KYC, attendance, billing, devices, tickets…)
├── ops_content.py      ← starter text of the franchise guide and staff training
├── tours.py            ← the guided tours (steps and arrows for every screen and role)
├── opportunities.py    ← business opportunities: tenders, immersive domes / rooms, special requests, meetings
├── training.py         ← original SOP text, the quiz, and the SOP text format
├── sop_io.py           ← Word / PDF / text import and export of the SOP
├── ops.py              ← backup helpers
├── manage.py           ← server commands (reset password, backup, check…)
├── wsgi.py, gunicorn.conf.py, Dockerfile, docker-compose.yml, Caddyfile  ← hosting
├── seed_demo.py        ← optional demo data
├── starter/            ← Staff-Agreement-Template.docx (DRAFT: have it checked by a lawyer, then upload it under Agreements & KYC)
├── tests/              ← automatic tests
├── templates/          ← the screens (templates/ops/ = Operations)
├── static/             ← style.css, app.js, fonts, icons
└── data/               ← created on first run: crm.db, uploads, backups, logs, secret.key
```

## Licence

MIT. You are free to use, change and share it.
