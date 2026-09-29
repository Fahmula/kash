# Deploying Kash with Docker

One Kash instance = one household: one login, one PostgreSQL database. Each person
who wants their own data runs their own instance.

> **Status (2026-09-29):** the Docker and PostgreSQL setup has not been run end to end
> yet (the development machine had no Docker). The app itself is tested on SQLite.
> Report anything that fails on first start.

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
| `FORWARDED_ALLOW_IPS` | The reverse proxy's IP when you use one (so the real client IP is used for the failed-login limit). |
| `SYNC_SCHEDULE_HOURS`, `SYNC_TIMEZONE` | Automatic bank sync. Default: every 4 hours at 0, 4, 8, 12, 16, 20 America/New_York (6 syncs/day, under SimpleFIN's 24/day). Empty = manual only. |
| `KASH_PORT` | Host port (default 8000). |

## 3. Start
```bash
docker compose up -d            # pulls ghcr.io/fahmula/kash:latest
docker compose logs -f app      # "Next bank sync at …" confirms the schedule
```
Use `docker compose up -d --build` instead to build the image from your checkout.
Open `http://<server>:8000`. The first visit shows **Create your account**
(enter the `SETUP_TOKEN` if you set one). Then connect your bank under
**Accounts → Bank connections**.

The database is only reachable from the app container (no published port).
Data lives in the `kash_pgdata` Docker volume.

## 4. Update
```bash
docker compose pull && docker compose up -d
```
A new image is published for every commit on `main` that passes the tests
(`ghcr.io/fahmula/kash:latest`, plus `:sha-<commit>` to pin or roll back).
Database changes are applied automatically on start-up (Alembic migrations); back up first if you like (see below).

## 5. Back up
```bash
docker compose exec db pg_dump -U kash_user kash_db > kash-$(date +%F).sql
```
Keep the `.env` file (especially `DATA_ENCRYPTION_KEY` and `SECRET_KEY`) with the backup.

## Notes
- Run a single app container / uvicorn worker: the scheduled sync runs inside it.
- Forgot your password? There is no reset e-mail. Ask for help; a command to reset it is on the to-do list.
- To reach Kash from outside your network, put it behind HTTPS (e.g. Caddy, Nginx Proxy
  Manager or a Cloudflare Tunnel), then set `SECURE_COOKIES=true` and `FORWARDED_ALLOW_IPS`.
