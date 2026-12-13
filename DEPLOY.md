# Putting the Divyanubhuti CRM online

This guide takes the CRM from your laptop to a real web address that the whole team (callers, closers, field team, franchise owners, station staff, supervisors) can open from their phones.

> **The site must use https://.** Browsers allow call recording, GPS check-in and phone pop-ups only on https sites. Both options below give you https automatically.

---

## Which hosting to choose

| Option | Good for | Cost | Effort |
|---|---|---|---|
| **A. PythonAnywhere** | Getting started quickly, no server to look after | Free plan to try it; a low-cost paid plan for real use | Easiest: everything happens in the browser |
| **B. Your own small server (VPS) with Docker** | Many stations, your own domain (e.g. `crm.divyaanubhuti.com`), more storage | A small monthly VPS fee | Needs someone who can use a terminal once |

**Recommendation:** start on **PythonAnywhere (paid "Hacker" plan or higher)**, or use a **small VPS (2 GB RAM, 40 GB disk or more)** once you have many stations and call recordings.
Use a paid plan for live use. The free plan sleeps unless you renew it every month, has only 512 MB of storage, and can't use your own domain.
Stay away from hosts with a *temporary disk* (for example Render's or Heroku's **free** tiers; Render's paid plan with a disk, below, is fine): the database and uploads are wiped on every restart.

The CRM stores **KYC documents (Aadhaar, agreements)**. Choose a reputable host, keep the server's login private, and ask staff to upload **masked Aadhaar** (only the last 4 digits visible); the upload screen says so.

---

## Quickest: Render.com from GitHub (no domain needed)

The repository already contains `render.yaml`, which sets everything up: the app, HTTPS, a **5 GB permanent disk** for the database and uploads, and a health check. Cost: Render's *Starter* plan plus the disk (about US$8 a month). **Don't use the free plan**: it has no permanent disk, so every restart would wipe the database.

1. Create an account at **render.com** and sign in with GitHub. Allow Render to read the `Divyanubhuticrm` repository.
2. In Render: **New → Blueprint** → choose the repository → **Apply**. Render reads `render.yaml` and builds the CRM (about 3 minutes).
3. When it shows **Live**, open the web address Render gives you (for example `https://divyanubhuti-crm.onrender.com`).
4. **Create the Super Admin.** The first visit asks for a one-time *setup code*. In Render, open the service → **Logs** and find the line `No Admin yet ... setup code: XXXX-XXXX-XXXX`. Enter that code, choose the Super Admin login ID and a strong password. (The code works only once.)
5. Log in as **Super Admin** and create the other logins: area admins, callers, central team, supervisors and franchise owners. Then work through the *Launch checklist* below.

Every push to the `main` branch on GitHub redeploys automatically; the data on the disk stays. To use your own domain later: Render → service → **Settings → Custom Domains**, then add the DNS record Render shows you.

> Backups: the CRM backs itself up to the disk every 24 hours. Also download a backup now and then (**Super Admin → Backups → Download**) so a copy exists away from the server.

---

## Option A: PythonAnywhere

1. Create an account at <https://www.pythonanywhere.com>. Your address will be `YOURUSERNAME.pythonanywhere.com` (paid plans can use your own domain).
2. On your laptop, run `python manage.py release` in the project folder. It makes `divya-crm.zip` next to the folder, with the program only: **no** `data` folder, demo database, secret key or `.venv`. In the PythonAnywhere **Files** tab, upload that zip.
3. **Consoles → Bash**:
   ```bash
   unzip divya-crm.zip
   cd divya-crm
   pip install --user -r requirements.txt
   python manage.py check
   ```
4. **Web** tab → **Add a new web app** → **Manual configuration** → the newest Python 3.x.
   - Open the **WSGI configuration file**, delete everything in it, and paste this (replace `YOURUSERNAME`):
     ```python
     import sys
     path = '/home/YOURUSERNAME/divya-crm'
     if path not in sys.path:
         sys.path.insert(0, path)
     from wsgi import application
     ```
   - **Static files**: URL `/static/` → directory `/home/YOURUSERNAME/divya-crm/static`
   - Turn **Force HTTPS** on.
   - Click **Reload**.
5. **First Admin:** open your address. The CRM asks for a **one-time setup code**. Find it in the **Files** tab at `divya-crm/data/SETUP-CODE.txt` (it is also printed in the *server log* on the Web tab). Enter it, then choose the Admin login ID and a strong password. The code file deletes itself afterwards, so nobody else can claim your CRM.
6. Create the team logins:
   - **Sales team:** *Team & logins*.
   - **Operations** (central team, supervisors, franchise owners, staff): *Operations → Franchise & staff*.
   - Add stations under *Operations → Stations*.

**Updating later:** upload the changed files, or run `python manage.py release` again and unzip it over the old folder (it never contains `data`), then click **Reload**. The database is upgraded automatically, and your data is kept.

---

## Option B: Own server with Docker + automatic HTTPS

You need an Ubuntu server (any provider) and a domain name.

1. At your domain provider, add an **A record**, e.g. `crm` → the server's IP address.
2. On the server:
   ```bash
   # install Docker (once)
   curl -fsSL https://get.docker.com | sh

   # put the project folder on the server (scp / git), then:
   cd divya-crm
   cp .env.example .env
   nano .env            # set CRM_DOMAIN=crm.yourdomain.com
   docker compose up -d --build
   ```
   Caddy gets and renews the HTTPS certificate by itself. Only ports 80 and 443 are open; the app is not reachable directly.
3. Get the one-time setup code and create the Admin:
   ```bash
   docker compose exec crm cat /data/SETUP-CODE.txt
   ```
   Open `https://crm.yourdomain.com` and enter the code.
4. Server commands always run inside the container:
   ```bash
   docker compose exec crm python manage.py check
   docker compose logs -f crm          # live log
   ```

**Updating later:** copy the new project files, then run `docker compose up -d --build`. Data lives in the `crm-data` volume and is kept.

---

## Settings (environment variables)

All settings are optional; the defaults are safe. On Docker, put them in `.env`. On PythonAnywhere, add `os.environ["NAME"] = "value"` lines to the WSGI file *before* the `from wsgi import application` line.

| Setting | Default | What it does |
|---|---|---|
| `CRM_DOMAIN` | – | Your domain (Docker / Caddy only) |
| `CRM_DATA_DIR` | `./data` (`/data` in Docker) | Where the database and all uploads live |
| `CRM_HTTPS` | `1` via `wsgi.py` | Secure cookies + HSTS. Leave on for any live site |
| `CRM_PROXY_COUNT` | `1` via `wsgi.py` | Number of proxies in front (Caddy / PythonAnywhere = 1) |
| `CRM_SESSION_DAYS` | `7` | How long a login stays signed in |
| `CRM_BACKUP_HOURS` | `24` | Automatic database backup interval (`0` = off) |
| `CRM_BACKUP_KEEP` | `30` | How many automatic backups to keep |
| `CRM_SOP_MAX_MB` | `500` | Biggest SOP / guide video upload |
| `CRM_AUDIT_DAYS` | `400` | How long the security log is kept |
| `CRM_TZ_OFFSET_MINUTES` | `330` | Time zone (India) |
| `CRM_INITIAL_ADMIN_PASSWORD` | – | Alternative to the setup code: creates `admin` with this password, which must be changed at first login |
| `WEB_WORKERS` | `2` | Web processes (Docker). Keep it at 2–3 because the database is SQLite |

---

## Backups and restore

- **Automatic:** the database is backed up every 24 hours into `data/backups/` (the last 30 are kept).
- **Admin → Security & backups:**
  - *Back up now*: saves a database backup.
  - *Download everything (zip)*: the database plus every uploaded file (call recordings, SOP files, KYC and agreements, payment proofs, photos).
  - **Download this zip at least once a week and keep it somewhere else** (Google Drive, an external disk). A backup kept on the same server doesn't help if the server is lost.
- From the server console:
  ```bash
  python manage.py backup          # database only
  python manage.py backup --full   # zip with everything
  ```

**Restore**
1. Stop the app:
   - PythonAnywhere: Web tab → **Disable**.
   - Docker: `docker compose stop crm`.
2. Replace `data/crm.db` with the backup file, renamed to `crm.db`. If restoring a full zip, also put its folders back into `data/`.
3. Start the app again.

---

## Useful server commands

```bash
python manage.py check                       # checks the setup is safe for going live
python manage.py release                     # (on your laptop) builds divya-crm.zip to upload
python manage.py create-admin                # add another Admin
python manage.py reset-password <login-id>   # forgotten password (also the Admin's)
python manage.py unlock                      # clear "too many wrong tries" blocks
python manage.py cleanup-recordings --days 365
```

---

## Launch checklist

- [ ] The site opens on **https://** and the browser shows the padlock
- [ ] Admin created with the setup code; the Admin password is strong and known only to the owner
- [ ] `python manage.py check` shows no warnings (and `CRM_DEMO` is **not** set: demo mode is for the laptop only)
- [ ] **Do not** run `seed_demo.py` on the live site, and don't copy your laptop's `data` folder (it holds demo data)
- [ ] Sales logins created; First Impression members have done the training
- [ ] Operations:
  - [ ] Stations added
  - [ ] Franchise owners and staff created
  - [ ] Standard staff agreement uploaded under *Agreements & KYC*. A draft is in `starter/Staff-Agreement-Template.docx`: fill in your details and have a lawyer check it first
- [ ] *Operations settings*: UPI ID and payment instructions filled in
- [ ] Ops guides reviewed and edited to match your real rules (*Guides & training → Edit*)
- [ ] Tested on a phone: log in, alerts bell, call recording (sales), check-in and station open/close (ops). The guided tour starts on each new screen; the **?** button replays it
- [ ] Each team member added the CRM to their phone's home screen (steps on the *guides* page)
- [ ] First full backup zip downloaded and stored off the server; a weekly reminder set to repeat it

## Security built in

- Passwords:
  - Stored only as hashes.
  - Must be 8+ characters, not a common password, and must not contain the login ID.
  - Changing one logs that person out on every device.
- After 5 wrong passwords a login is blocked for 15 minutes; one internet address gets 20 tries across all logins.
- Every form is protected against cross-site requests.
- A strict Content-Security-Policy is set, with no inline scripts.
- Secure, HttpOnly session cookies are used, plus HSTS.
- Pages are not cached and not indexed by search engines.
- Role-based access is checked on the server for every page and file:
  - Sales callers see only their own leads.
  - Franchise owners see only their own stations.
  - Supervisors see only their states.
  - Staff see only their station.
- KYC hard-lock: franchise owners and staff can't use the CRM until their agreement (and Aadhaar for staff) is uploaded. A rejected document locks them again.
- Maker-checker: nobody can approve a payment they entered themselves.
- Security log: logins, failed logins, exports, deletes, payment approvals, document views and stock moves are recorded under *Security & backups*.
- Uploaded files get random names, are type-checked, and are served only to people allowed to see them.
