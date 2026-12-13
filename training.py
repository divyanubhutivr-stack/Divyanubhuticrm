"""
Training & SOP content for the Divyanubhuti sales team.

New First Impression (Category 1) members must finish every module and pass
the quiz before their leads unlock.

The MODULES below are only the ORIGINAL text. On first start they are copied
into the database, and from then on Admin edits the SOP inside the CRM
(Calling SOP -> Edit SOP): text, sections, PDFs, videos and links.
"Reset to original" on a section brings back the text from this file.

Each module has:
  key, title, minutes, goal,
  blocks: list of (kind, title, content)
      kind "points"  -> content is a list of bullet strings
      kind "script"  -> content is a list of (speaker, line) pairs
      kind "dodont"  -> content is (list_of_do, list_of_dont)
      kind "table"   -> content is (header_list, rows_list)
      kind "note"    -> content is a string
"""

PASS_PERCENT = 80

MODULES = [
    {
        "key": "company",
        "title": "Know Divyanubhuti",
        "minutes": 8,
        "goal": "Explain in 30 seconds what we do and why a franchise is a good business.",
        "blocks": [
            ("points", "Who we are", [
                "Divyanubhuti is a spiritual & heritage visualization company — “Visualizing the Unseen. Experiencing the Unknown.”",
                "We turn research on temples, scriptures and ancient history into immersive AR / VR / 360° experiences.",
                "Ready-to-run experiences: Underwater Dwarka, Kailash Mansarovar, Ram Setu, Vishwaroop Darshan, ancient temples & lost heritage.",
                "We also make custom 3D films of a city's own legend or temple story.",
                "Centres already run in Rajasthan (Jaisalmer flagship cluster, Udaipur, Nathdwara), Gujarat (Dwarka, Junagadh, Sasan Gir, Ahmedabad), Maharashtra (Shirdi), Karnataka (Bengaluru Snow Park), Chhattisgarh and more.",
            ]),
            ("table", "The two franchise models (what we are selling)", (
                ["", "Model 01", "Model 02"],
                [["Investment", "₹3 Lakh", "₹5 Lakh"],
                 ["Meta VR headsets", "4", "7"],
                 ["360° rotating chairs", "4", "7"],
                 ["Included in both", "2 years free VR service · ready-to-run projects · full Franchise Kit · recurring income", "Same"]],
            )),
            ("points", "What the partner needs", [
                "A prime location with high visibility and steady tourist / visitor footfall.",
                "Easy access for visitors.",
                "Minimum space of 10 × 8 sq. ft.",
                "One strong communicator & salesperson to run the centre.",
                "Permission to open the centre at that location.",
            ]),
            ("points", "Best locations", [
                "Temples · Forts · Ropeways · Museums · Aquariums · Snow parks · Adventure parks · Gaming zones · Hotels & restaurants · busy tourist spots.",
            ]),
            ("points", "Franchise kit — what we provide", [
                "Hardware: VR headsets, 360° chairs, CCTV camera, lens-cleaning liquid.",
                "Branding & staff: brand logo, staff T-shirts, ID cards, flex designs, menu card.",
                "Technology & support: our app with auto-updates and dashboard, content support, staff training, customer support.",
            ]),
            ("note", "Your 30-second pitch", "“Divyanubhuti brings temples and heritage to life in VR — people sit on a 360° chair and experience Underwater Dwarka or Kailash Mansarovar. We give you everything: headsets, chairs, content, branding and training. With a good location and ₹3–5 Lakh you can run your own centre with daily ticket income.”"),
        ],
    },
    {
        "key": "call_basics",
        "title": "Before & during every call",
        "minutes": 6,
        "goal": "Sound confident, polite and prepared on every call.",
        "blocks": [
            ("points", "Before you dial (30 seconds)", [
                "Open the lead in the CRM. Read the name, city, source and every earlier note.",
                "Look at the call count. If this is attempt 3+, keep it short and friendly.",
                "Be in a quiet place. Keep water nearby. Smile — it can be heard on the phone.",
                "Press ▶ Start call in the CRM so the timer, recording and transcript start.",
            ]),
            ("dodont", "Call etiquette", (
                ["Greet with your name and Divyanubhuti in the first 5 seconds.",
                 "Ask “Is this a good time to talk for 2 minutes?”",
                 "Speak in the caller's language — Hindi, Gujarati or English.",
                 "Listen more than you speak. Write notes while they talk.",
                 "Use their name 2–3 times in the call.",
                 "Repeat key facts back (“So you have a space near the temple, right?”).",
                 "Always end with a clear next step and time."],
                ["Don't read the script like a robot.",
                 "Don't promise earnings, profits or guaranteed footfall.",
                 "Don't argue or push if they say no.",
                 "Don't call before 9:30 AM or after 8:00 PM.",
                 "Don't eat, chew or type loudly on the call.",
                 "Don't share personal numbers — use the official number.",
                 "Don't leave the call without logging it in the CRM."],
            )),
            ("note", "Recording consent", "Every call is recorded for quality and training. Say this line near the start of the call: “Yeh call quality ke liye record ho rahi hai” / “This call is recorded for quality purposes.” If the person objects, press Stop in the CRM and continue without recording."),
            ("points", "Calling hours & attempts", [
                "Best hours: 10:30 AM – 1:00 PM and 4:00 PM – 7:30 PM.",
                "Busy → the CRM retries in 1 hour. No answer → 2 hours. Switched off → 3 hours.",
                "After 6 misses in a row the CRM moves the retry to the next morning at 11 AM.",
                "After 3 misses, also send a short WhatsApp: “Namaste, this is ___ from Divyanubhuti about the VR experience centre. When can I call you?”",
            ]),
        ],
    },
    {
        "key": "script",
        "title": "The first-call script",
        "minutes": 10,
        "goal": "Open well, build interest and get permission to ask qualifying questions.",
        "blocks": [
            ("script", "Opening (first 30 seconds)", [
                ("You", "Namaste {Name} ji, main {Your name} bol rahi/raha hoon Divyanubhuti se. Kya abhi 2 minute baat ho sakti hai?"),
                ("Lead", "Haan, boliye."),
                ("You", "Dhanyavaad! Yeh call quality ke liye record ho rahi hai. Aapne humare VR experience centre ke baare mein {source — Instagram / website / referral} par interest dikhaya tha."),
                ("You", "Divyanubhuti mandir aur heritage ki kahaniyon ko VR mein dikhata hai — jaise Underwater Dwarka, Kailash Mansarovar, Ram Setu. Log 360° chair par baith kar yeh anubhav karte hain."),
            ]),
            ("script", "Build interest (1 minute)", [
                ("You", "Humare centres Jaisalmer, Udaipur, Dwarka, Shirdi jaisi jagahon par chal rahe hain, aur visitors ko yeh bahut pasand aata hai."),
                ("You", "Hum franchise dete hain — headsets, chairs, content, branding aur training sab humari taraf se. Aapko bas achhi location aur ek energetic insaan chahiye jo centre chalaye."),
                ("You", "Kya aap khud ka centre kholne ka soch rahe hain, ya sirf jaankari le rahe hain?"),
            ]),
            ("script", "Move to questions", [
                ("You", "Badhiya! Main aapko sahi model batane ke liye 4–5 chhote sawaal poochhungi/poochhunga, theek hai?"),
            ]),
            ("points", "English version (if they prefer English)", [
                "“Namaste {Name}, this is {Your name} from Divyanubhuti. Do you have two minutes?”",
                "“This call is recorded for quality. You had shown interest in our VR experience centre.”",
                "“We bring temple and heritage stories to life in VR — Underwater Dwarka, Kailash Mansarovar, Ram Setu. Visitors sit on a 360° chair and experience it.”",
                "“We give franchise partners everything — headsets, chairs, content, branding and training. Are you planning to open a centre yourself?”",
            ]),
        ],
    },
    {
        "key": "qualify",
        "title": "Qualify the lead (what to fill in the CRM)",
        "minutes": 8,
        "goal": "Collect the 6 facts that decide whether a lead goes to the Closing Team.",
        "blocks": [
            ("table", "The 6 questions — ask naturally, fill in after the call", (
                ["#", "Ask", "Fill in CRM"],
                [["1", "“Aap kis sheher / area mein centre kholna chahte hain?”", "City"],
                 ["2", "“Kya aapke paas location hai? Kis type ki — mandir, fort, mall, hotel…?”", "📍 Has location · Location type"],
                 ["3", "“Wahan rozana kitne log aate hain?” (footfall)", "Notes"],
                 ["4", "“Aapne kitna budget socha hai — 1–2, 2–3, 3–4, 4–5 ya 5 Lakh se zyada?”", "Budget"],
                 ["5", "“Kya funds ready hain ya arrange karne hain?”", "💰 Funds ready"],
                 ["6", "“Kya aapke paas pehle se VR setup ya koi station / shop hai?”", "🥽 Has VR · 🏪 Has station"]],
            )),
            ("table", "Choose the temperature", (
                ["Temperature", "Use when"],
                [["Cold", "Just curious, no location, no budget, no timeline."],
                 ["Normal", "Interested but missing location or budget; decision is months away."],
                 ["Hot", "Has location OR budget, wants to start in 1–3 months."],
                 ["Very Important", "Has location AND funds, wants a meeting this week."],
                 ["Premium", "Strong location (temple / fort / big tourist spot), budget 5 Lakh+, multiple centres or decision-maker of a big venue."]],
            )),
            ("points", "Budget → model", [
                "1–2 Lakh: below Model 01. Note it, keep warm, offer EMI/partner options only if management allows.",
                "2–3 Lakh / 3–4 Lakh: fits Model 01 (₹3 Lakh).",
                "4–5 Lakh / 5 Lakh+: fits Model 02 (₹5 Lakh) or multiple units.",
            ]),
        ],
    },
    {
        "key": "objections",
        "title": "Handling objections",
        "minutes": 8,
        "goal": "Answer the common doubts calmly and honestly.",
        "blocks": [
            ("table", "Common objections", (
                ["They say", "You answer"],
                [["“Bahut mehenga hai.”", "“Samajh sakti/sakta hoon. Isiliye do model hain — ₹3 Lakh wala 4 seats ke saath shuru hota hai. Isme 2 saal ki free VR service aur poora kit included hai.”"],
                 ["“Kitna kamaenge?”", "“Kamaai location aur footfall par depend karti hai. Main aapki details closing team ko deti/deta hoon — woh aapki location ke hisaab se sahi picture denge.” (Never promise numbers.)"],
                 ["“Location nahi hai.”", "“Koi baat nahi — mandir, fort, ropeway, mall, hotel jaisi jagah achhi rehti hai. Kya aapke area mein aisi koi jagah hai jahan permission mil sakti hai?” → mark Has location = No, set a follow-up."],
                 ["“Sochna padega / family se baat karni hai.”", "“Bilkul. Kya main aapko kal ya parson call karun? Kaunsa time theek rahega?” → set exact date & time."],
                 ["“Abhi time nahi hai.”", "“Koi baat nahi. Kab call karun — aaj shaam ya kal subah?” → mark Call back later with the time."],
                 ["“Pehle dekhna hai.”", "“Bahut achha! Humara closing team aapke saath Google Meet ya nearest centre ka visit plan karega.” → good sign, consider transfer."],
                 ["“Interest nahi hai.”", "“Koi baat nahi, aapka samay dene ke liye dhanyavaad.” → mark Not interested. Don't push."]],
            )),
            ("note", "Golden rule", "Acknowledge → Answer briefly → Ask a question. Never argue, never over-promise, never criticise competitors."),
        ],
    },
    {
        "key": "closing_call",
        "title": "Ending the call, logging & transfer",
        "minutes": 6,
        "goal": "Every call ends with a next step, and every call is logged within 1 minute.",
        "blocks": [
            ("script", "Closing the call", [
                ("You", "Toh {Name} ji, maine note kar liya — {city}, {location}, budget {budget}."),
                ("You", "Agla step: humari closing team aapke saath {Google Meet / visit} karegi. Kya {day} ko {time} theek rahega?"),
                ("You", "Main aapko WhatsApp par humari details bhej rahi/raha hoon. Dhanyavaad, aapka din shubh ho!"),
            ]),
            ("points", "Log it in the CRM right away", [
                "Press ■ Stop. Choose the call result (Connected / Busy / No answer / …).",
                "Fill temperature, budget and the 4 yes/no facts, plus a short summary in your own words.",
                "Set the next step: type (Call / Google Meet / Physical meeting / Site visit / WhatsApp) with date and time — the CRM will alert you when it is due.",
                "Never leave a connected lead without a next step, unless it is closed.",
            ]),
            ("table", "When to transfer to the Closing Team", (
                ["Transfer when…", "Don't transfer when…"],
                [["Temperature is Hot, Very Important or Premium", "Temperature is Cold"],
                 ["They have a location or a clear plan for one", "No location and no idea where"],
                 ["Budget is 2–3 Lakh or more (or funds are ready)", "Budget unknown — ask first"],
                 ["They agreed to a meeting / visit / Google Meet", "They only want a brochure"]],
            )),
            ("note", "Handover note", "When you transfer, write 2–3 lines for the closer: what they want, location, budget, best time to call, any worries they mentioned. A good handover note is the most important part of your job."),
        ],
    },
    {
        "key": "crm",
        "title": "Using the CRM every day",
        "minutes": 5,
        "goal": "Start the day from My Day, finish the queue, keep every lead updated.",
        "blocks": [
            ("points", "Daily routine", [
                "9:45 AM — Log in. Open My Day: check overdue and due-now leads first.",
                "Work the Call queue from top to bottom: overdue → due now → new leads (Premium and Hot first).",
                "When an alert pops up (🔔), call that person at that time — they are expecting you.",
                "Busy / No answer? Use the one-tap buttons — the CRM schedules the retry for you.",
                "6:30 PM — Check that no connected lead is left without a next step.",
            ]),
            ("points", "Targets for a First Impression caller", [
                "60+ dial attempts per day · 20+ connected calls.",
                "Every new lead called within 24 hours of allotment.",
                "Every connected call logged with a summary and a next step.",
                "3–5 qualified transfers per week.",
            ]),
            ("points", "Data & privacy", [
                "Lead data belongs to Divyanubhuti. Don't copy, export or share numbers outside the CRM.",
                "Don't save lead numbers in personal WhatsApp groups.",
                "Your login is personal. Never share your password.",
            ]),
        ],
    },
]

QUIZ = [
    ("How much is Franchise Model 01, and what does it include?",
     ["₹3 Lakh – 4 VR headsets + 4 chairs", "₹5 Lakh – 4 VR headsets + 4 chairs", "₹3 Lakh – 7 VR headsets + 7 chairs", "₹1 Lakh – 2 VR headsets"],
     0, "Model 01 is ₹3 Lakh with 4 Meta VR headsets and 4 rotating chairs. Model 02 is ₹5 Lakh with 7 + 7."),
    ("What is the minimum space a partner needs?",
     ["10 × 8 sq. ft.", "50 × 50 sq. ft.", "A full shop of 500 sq. ft.", "No space needed"],
     0, "The franchise needs a minimum space of 10 × 8 sq. ft."),
    ("What should you say near the start of every call?",
     ["That the call is recorded for quality", "The partner's expected monthly profit", "The price of Model 02", "Nothing – just start asking questions"],
     0, "Always tell the person the call is recorded for quality purposes."),
    ("The lead asks “Kitna kamaenge?” (How much will I earn?). What do you do?",
     ["Explain it depends on location and footfall, and the closing team will discuss it — never promise numbers",
      "Promise ₹1 Lakh per month", "Say it is guaranteed profit", "Hang up"],
     0, "Never promise earnings. Earnings depend on location and footfall."),
    ("The call is busy. What happens in the CRM when you tap Busy?",
     ["It schedules an automatic retry in about 1 hour", "The lead is deleted", "The lead is transferred", "Nothing"],
     0, "Busy → retry in 1 hour, No answer → 2 hours, Switched off → 3 hours."),
    ("A lead has a temple-side location, ₹5 Lakh+ ready and wants to start soon. Which temperature?",
     ["Premium", "Cold", "Normal", "Wrong number"],
     0, "Strong location + 5 Lakh+ + quick decision = Premium."),
    ("When should you transfer a lead to the Closing Team?",
     ["When they are Hot or better, have a location or plan, a workable budget and agree to a meeting",
      "After the very first hello", "Only when they say no", "Never – Category 1 closes the deal"],
     0, "Transfer qualified leads: Hot+, location/plan, budget, and a meeting agreed."),
    ("Which of these is a good location for a centre?",
     ["A busy temple, fort or ropeway", "A closed warehouse", "A private bedroom", "A place with no visitors"],
     0, "Temples, forts, ropeways, museums, aquariums, snow parks, hotels – high footfall places."),
    ("After a connected call, what must you always set (unless the lead is closed)?",
     ["A next step with date and time", "Nothing", "A new password", "The lead's payment"],
     0, "Every connected lead needs a next step so the CRM can alert you."),
    ("What is included in both franchise models?",
     ["2 years free VR service, ready-to-run projects and the franchise kit", "A free shop", "Guaranteed customers", "Nothing extra"],
     0, "Both models include 2 years free VR service, ready-to-run projects and the full kit."),
]

MODULE_KEYS = [m["key"] for m in MODULES]
MODULE_BY_KEY = {m["key"]: m for m in MODULES}


# --------------------------------------------------------------------------
# Simple text format used by the SOP editor
# --------------------------------------------------------------------------
SPEAKERS = ("You", "Lead", "Closer", "Caller", "Partner", "Customer", "Client", "Aap")
FORMAT_HELP = [
    ("## Heading", "starts a new part with a heading"),
    ("- text", "bullet point"),
    ("You: text  /  Lead: text", "call script line (also Closer:, Caller:, Partner:, Customer:)"),
    ("Do: text  /  Don't: text", "Do and Don't lists side by side"),
    ("| A | B | C |", "table row — the first row is the table heading"),
    ("> text", "highlighted tip box"),
    ("plain text", "normal paragraph (leave an empty line between paragraphs)"),
]
_SPEAKER_RE = __import__("re").compile(r"^(%s)\s*:\s*(.+)$" % "|".join(SPEAKERS), __import__("re").I)
_DO_RE = __import__("re").compile(r"^(do|don'?t|dont|don’t)\s*:\s*(.+)$", __import__("re").I)


def blocks_to_text(blocks):
    """Built-in block lists -> editable text."""
    out = []
    for kind, title, content in blocks:
        if title:
            out.append(f"## {title}")
        if kind == "points":
            out += [f"- {p}" for p in content]
        elif kind == "script":
            out += [f"{who}: {line}" for who, line in content]
        elif kind == "dodont":
            out += [f"Do: {p}" for p in content[0]] + [f"Don't: {p}" for p in content[1]]
        elif kind == "table":
            out += ["| " + " | ".join(row) + " |" for row in [content[0]] + list(content[1])]
        elif kind == "note":
            out.append(f"> {content}")
        else:
            out.append(str(content))
        out.append("")
    return "\n".join(out).strip() + "\n"


def _table_cells(line):
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [c.strip() for c in line.split("|")]


def text_to_blocks(text):
    """Editable text -> (kind, title, content) blocks for the templates."""
    blocks, heading, used = [], "", True
    run = None  # [kind, content]

    def flush():
        nonlocal run, used
        if not run:
            return
        kind, content = run
        if kind == "table":
            content = (content[0], content[1:])
        elif kind == "dodont":
            content = (content[0], content[1])
        elif kind in ("note", "para"):
            content = " ".join(content)
        blocks.append((kind, "" if used else heading, content))
        used, run = True, None

    def add(kind, item):
        nonlocal run
        if run and run[0] != kind:
            flush()
        if not run:
            run = [kind, ([], []) if kind == "dodont" else []]
        if kind == "dodont":
            run[1][item[0]].append(item[1])
        else:
            run[1].append(item)

    for raw in (text or "").replace("\r", "").split("\n"):
        line = raw.strip()
        if not line:
            if run and run[0] in ("para", "note"):
                flush()
            continue
        if line.startswith("#"):
            flush()
            if not used:   # heading with nothing under it
                blocks.append(("para", heading, ""))
            heading, used = line.lstrip("#").strip(), False
            continue
        m_do = _DO_RE.match(line)
        m_sp = _SPEAKER_RE.match(line)
        if line[:2] in ("- ", "* ", "• "):
            add("points", line[2:].strip())
        elif m_do:
            add("dodont", (0 if m_do.group(1).lower() == "do" else 1, m_do.group(2).strip()))
        elif m_sp:
            who = next(s for s in SPEAKERS if s.lower() == m_sp.group(1).lower())
            add("script", (who, m_sp.group(2).strip()))
        elif line.startswith("|"):
            cells = _table_cells(line)
            if all(set(c) <= set("-: ") for c in cells):   # |---|---| separator
                continue
            add("table", cells)
        elif line.startswith(">"):
            add("note", line.lstrip("> ").strip())
        else:
            add("para", line)
    flush()
    if not used:
        blocks.append(("para", heading, ""))
    return blocks
