# Deploying Kash with Docker

One Kash instance = one household: one PostgreSQL database, and one login per person
in it (the owner invites the others from Settings → People). Each household that wants
its own data runs its own instance.

The image `ghcr.io/fahmula/kash:latest` is the newest release (merging the release PR
tags one, e.g. `v1.2.0`, and CI publishes it). Settings shows which version an instance
runs. Two ways to run it:
- **Unraid** (below): two containers added from templates in Unraid's Docker tab.
- **Docker Compose** (further down): for other servers and for development.

## Unraid

### 1. One-time: a network for the two containers
Open **Terminal** in Unraid and run:
```bash
docker network create kash
```
The containers then find each other by name, and Postgres doesn't need a port on your LAN.
(Alternative without the terminal: leave both on `bridge`, publish port 5432 on the
Postgres container and use your server's IP as *Postgres host*.)

### 2. Add the templates
Once, in the Unraid terminal, download both into the flash drive's template folder:
```bash
cd /boot/config/plugins/dockerMan/templates-user
curl -fsSL -O https://raw.githubusercontent.com/Fahmula/kash/main/unraid/my-kash.xml \
           -O https://raw.githubusercontent.com/Fahmula/kash/main/unraid/my-kash-postgres.xml
```
Without the terminal: on GitHub, open `unraid/my-kash.xml` and `unraid/my-kash-postgres.xml`,
**Download raw file**, and copy both to `\\tower\flash\config\plugins\dockerMan\templates-user\`
from another computer.
Only once: when you click **Apply** later, Unraid saves your settings (passwords and keys
included) in these same files, so downloading them again would blank those settings.

### 3. Postgres container
**Docker → Add Container → Template: kash-postgres**. Set a password (generate one, below),
keep *Database storage* at `/mnt/user/appdata/kash-postgres`, **Apply**.

### 4. Kash container
**Docker → Add Container → Template: kash**. Fill in:
- *Postgres password*: the same as in step 3 (user and database default to `kash` in both).
- *Secret key* and *Data encryption key*: two different random values.
- *Setup token*: recommended if the server can be reached from the internet.

Generate random values in the Unraid terminal:
```bash
openssl rand -base64 36
```
**Keep a copy of the Data encryption key**: without it the saved bank connection can't be read.

**Apply**, then open the WebUI and create your account. The Kash container has no path
mappings: all data is in the Postgres folder.

### Updates, logs, backup
- Update: Docker tab → **Check for Updates** → update `kash` (the database is migrated automatically).
- Logs: click the container → **Logs** ("Next bank sync at …" shows the schedule).
- Sync schedule: **Settings → Bank sync** in Kash (on/off, how often, time zone).
- Backup: back up `/mnt/user/appdata/kash-postgres` (with Postgres stopped, e.g. the Appdata Backup plugin),
  or `docker exec kash-postgres pg_dump -U kash kash > /mnt/user/backups/kash.sql`.
- Stay on `postgres:16`: a new major version needs a dump and restore.

### Bank sync says "Temporary failure in name resolution"
The container couldn't look up SimpleFIN's address (DNS). Kash retries a few times and
the scheduled sync keeps trying, but if it happens often, fix DNS for the container:
1. Check while it's failing:
   `docker exec kash python -c "import socket; print(socket.gethostbyname('beta-bridge.simplefin.org'))"`
   and `docker exec kash cat /etc/resolv.conf`.
2. Common Unraid cause: the server's DNS (Settings → Network Settings) points at a
   Pi-hole/AdGuard container on `br0`, which containers on other networks often can't reach.
   Use your router or a public resolver there, or give the `kash` container its own:
   edit the container → **Advanced View** → *Extra Parameters*: `--dns=1.1.1.1 --dns=9.9.9.9`
   (or your router's IP), then **Apply**.

### Bank sync says "timed out waiting for SimpleFIN to answer"
Kash reached SimpleFIN, but it didn't answer within 2 minutes (it can be slow, most of
all on the hour). Kash tries once more after 30 seconds and the next scheduled sync
catches up; nothing is lost. Not a DNS problem.

`beta-bridge.simplefin.org` in the connection name is normal: it's the address in the Access
URL that SimpleFIN issued for your setup token (`bridge.simplefin.org` is their website).

---

## Docker Compose

## 1. Requirements
- Docker with the Compose plugin (`docker compose version`).
- A SimpleFIN Bridge setup token if you want bank sync.

## 2. Configure
```bash
git clone https://github.com/Fahmula/kash.git
cd kash
cp .env.example .env
```
Edit `.env` and set the three required values. Generate each one with:
```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

| Setting | Why |
|---|---|
| `SECRET_KEY` (required) | Signs login sessions. Kash refuses to start in production with a missing or example value. |
| `DATA_ENCRYPTION_KEY` (required) | Encrypts the stored SimpleFIN access. **Back it up; never change it**, or the bank connection must be set up again. |
| `POSTGRES_PASSWORD` (required) | Password of the database created on first start. |
| `SETUP_TOKEN` | Strongly recommended if the instance is reachable from the internet: the first-run "create your account" page asks for it, so nobody else can claim the instance first. |
| `SECURE_COOKIES` | `true` when you serve Kash over HTTPS. |
| `FORWARDED_ALLOW_IPS` | The reverse proxy's IP when you use one (so the real client IP is used for the failed-login and wrong-token limits). |
| `SYNC_SCHEDULE_HOURS`, `SYNC_TIMEZONE` | Starting defaults for automatic bank sync: every 4 hours at 0, 4, 8, 12, 16, 20 America/New_York (6 syncs/day, under SimpleFIN's 24/day). Change it later in **Settings → Bank sync**, which then takes precedence. |
| `KASH_PORT` | Host port (default 8000). |
| `KASH_DB_PATH` | Folder for the database files (bind mount), e.g. `/srv/kash/postgres`. Default: the `kash_pgdata` Docker volume. |

## 3. Start
```bash
docker compose up -d            # pulls ghcr.io/fahmula/kash:latest
docker compose logs -f app      # "Next bank sync at …" confirms the schedule
```
Use `docker compose up -d --build` instead to build the image from your checkout.
Open `http://<server>:8000`. The first visit shows **Create your account**
(enter the `SETUP_TOKEN` if you set one). Then connect your bank under
**Accounts → Bank Sync**.

The database is only reachable from the app container (no published port).
Data lives in the `kash_pgdata` Docker volume, or in `KASH_DB_PATH` if set.
(Switching an existing install from the volume to a folder starts an empty database:
restore a `pg_dump` into it.)

## 4. Update
```bash
docker compose pull && docker compose up -d
```
A new image is published for every release: `ghcr.io/fahmula/kash:latest`, plus
`:1.2.0`, `:1.2` and `:1` to pin a version or roll back (`CHANGELOG.md` and the GitHub
Releases page list what changed in each).
Database changes are applied automatically on start-up (Alembic migrations); back up first if you like (see below).

## 5. Back up
```bash
docker compose exec db pg_dump -U kash_user kash_db > kash-$(date +%F).sql
```
Keep the `.env` file (especially `DATA_ENCRYPTION_KEY` and `SECRET_KEY`) with the backup.

## Notes
- Run a single app container / uvicorn worker: the scheduled sync runs inside it.
- Forgot your password (or the login email)? See **Reset the password** below.
- To reach Kash from outside your network, put it behind HTTPS (e.g. Caddy, Nginx Proxy
  Manager or a Cloudflare Tunnel), then set `SECURE_COOKIES=true` and `FORWARDED_ALLOW_IPS`.
- **Connected apps** (Settings → Connected apps, `docs/API.md`) call `<Kash address>/api/v1`
  with a token. Give them the HTTPS address, or, when the app runs on the same host, Kash's
  address on a private Docker network (e.g. `http://kash:8000`). A proxy that only lets
  logged-in browsers through must let `/api/` through too: the API checks its own tokens.
- **Icon on an existing Unraid container:** the template now has an icon, but containers
  added before keep theirs. Docker → click `kash` → **Edit** → switch on **Advanced View** →
  *Icon URL*: `https://raw.githubusercontent.com/Fahmula/kash/main/src/kash/web/static/icons/icon-512.png`
  → **Apply**. (Containers set up with the older `Fahmula/kash-assets` icon URL keep working.)

## Install on your phone (app)
Kash can be installed like an app: its own icon, full screen, no browser bar.
- **iPhone (Safari):** open Kash → Share → **Add to Home Screen**. Works over plain
  `http://` on your home network too.
- **Android (Chrome) and desktop Chrome/Edge:** open Kash → menu → **Install app** (or
  **Add to Home screen**). Chrome only offers a real install over **HTTPS**; on plain
  `http://192.168.x.x` it adds a shortcut that opens in the browser. Put Kash behind HTTPS
  (above) to get the full app.
- Text too small or too big? **Settings → Display → Text size** (applies on every device).

### Notifications
Turn them on per device in **Settings → Notifications**. They need:
- **HTTPS.** Over plain `http://` the page says so; the iPhone install above works there, but
  notifications don't.
- **iPhone and iPad:** iOS 16.4 or later, opened from the Home Screen icon, not Safari.
- **Outbound HTTPS** from the server to the push services (`web.push.apple.com`,
  `fcm.googleapis.com`, `updates.push.services.mozilla.com`). Kash sends them encrypted bytes
  they can't read.

Daily alerts follow the time zone under **Settings → Bank sync**. There's nothing to configure: Kash makes its keys the first time Settings opens and stores
them encrypted in the database. If you change `SECRET_KEY` or `DATA_ENCRYPTION_KEY` it can't
read them anymore, and Settings offers a reset; each device then turns notifications on again.

## Reset the password
There is no reset e-mail; reset it on the server instead. Every logged-in device is logged out.

- **Unraid:** Docker tab → click the `kash` container → **Console**, then run
  `python -m kash.reset_password`
- **Compose:** `docker compose exec app python -m kash.reset_password`

It prints the login email and asks for the new password twice. Add `--email you@example.com`
to change the login email too. If you were locked out after too many attempts, wait
15 minutes or restart the container.

