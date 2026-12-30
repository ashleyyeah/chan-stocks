# Deployment Guide — Chan-Stocks on a Small VPS

This guide takes you from a bare Linux VPS (~$5–10/mo: Hetzner CX22,
DigitalOcean Droplet, etc.) to a production deployment with HTTPS, Google
sign-in, morning-report emails, and optional $0 local LLM synthesis.

**What you get:**

- **Caddy** on `:80/:443` — automatic Let's Encrypt HTTPS (no certbot, no renewal cron)
- **Next.js** frontend served as a standalone Node server (same origin as the API)
- **FastAPI** backend behind the proxy, migrations auto-applied on boot
- **PostgreSQL 16** for all multi-user state (see `docs/POSTGRES_GUIDE.md`)
- A one-shot **cron-profile service** that emails weekday morning reports

---

## 0. Prerequisites

1. A VPS with Ubuntu 22.04/24.04 (or Debian 12) and root/sudo access.
2. A domain you control (e.g. `chan.example.com` — a subdomain is fine).
3. **DNS:** create an `A` record for your domain pointing at the VPS public IP
   (and an `AAAA`/IPv6 record if the VPS has one — Caddy needs the domain to
   resolve *to this machine* before it can issue a certificate). Check with:
   ```bash
   dig +short chan.example.com
   ```
4. Docker + Compose plugin on the VPS:
   ```bash
   curl -fsSL https://get.docker.com | sh
   docker compose version   # should print v2.x
   ```

---

## 1. Get the code onto the VPS

```bash
ssh root@<vps-ip>
mkdir -p /opt/chan-stocks && cd /opt/chan-stocks
git clone <your-repo-url> .        # or rsync/scp the tree in
```

---

## 2. Configure `.env`

```bash
cp .env.example .env
nano .env
```

Set at minimum:

```ini
# --- Database (compose fills POSTGRES_* into the postgres container) ---
POSTGRES_DB=chan_stocks
POSTGRES_USER=chan
POSTGRES_PASSWORD=<generate: openssl rand -base64 24>

# --- App domain & HTTPS ---
APP_DOMAIN=chan.example.com
FRONTEND_BASE_URL=https://chan.example.com
GOOGLE_REDIRECT_URI=https://chan.example.com/api/auth/google/callback

# --- Security (required in production) ---
AUTH_REQUIRED=true
SESSION_COOKIE_SECURE=true
SESSION_TTL_DAYS=30
```

> **Note:** `docker-compose.yml` overrides `DATABASE_URL`, `AUTH_REQUIRED`, and
> `SESSION_COOKIE_SECURE` for the `api`/`scheduler` services regardless of what
> `.env` says, so local-dev sqlite URLs in `.env` can't leak into production.

Notes on the rest of `.env`:

- Leave `DATA_PROVIDER=auto` unless you have Alpaca keys for hourly/live bars.
- LLM keys (`OPENAI_API_KEY`, etc.) are optional — with none configured, reports
  fall back to the deterministic `template` provider. See §6 for the $0 hybrid trick.
- `.env` must never be committed to git (it's in `.gitignore` and `.dockerignore`).

---

## 3. (Optional) Google OAuth — "Sign in with Google"

Skip this if you're fine with email+password + invite codes; you can add it later.

1. Go to [Google Cloud Console](https://console.cloud.google.com/) → create (or pick) a project.
2. **APIs & Services → OAuth consent screen:**
   - User type: **External** (or Internal if on Google Workspace).
   - Fill app name, support email; add your domain under *Authorized domains*.
   - Scopes: at least `openid`, `email`, `profile`.
   - If the app is in "Testing" status, add every intended user under *Test users*.
     Publish the app when your group is final.
3. **APIs & Services → Credentials → Create Credentials → OAuth client ID:**
   - Application type: **Web application**.
   - **Authorized redirect URI:** `https://<your-domain>/api/auth/google/callback`
     (must match `GOOGLE_REDIRECT_URI` in `.env` exactly — scheme, host, path).
4. Copy the **Client ID** and **Client secret** into `.env`:
   ```ini
   GOOGLE_CLIENT_ID=xxxxx.apps.googleusercontent.com
   GOOGLE_CLIENT_SECRET=***
   ```
5. Restart the stack (`docker compose up -d`). The login page will show a
   "Sign in with Google" button automatically when both values are set.

---

## 4. First run & bootstrap

```bash
cd /opt/chan-stocks
docker compose up -d --build
docker compose ps            # wait until api is (healthy) and everything is Up
docker compose logs -f api   # watch "alembic upgrade head" run, then uvicorn start
```

What happens on first boot:

1. `postgres` initializes an empty `chan_stocks` database in the `pg_data` volume.
2. `api` waits for Postgres to be healthy, runs `alembic upgrade head`
   (creates the 7 tables), then serves uvicorn with 2 workers.
3. `web` builds/starts its standalone Node server; `caddy` requests a TLS
   certificate for `APP_DOMAIN` on first request (may take ~10–30 s; watch
   `docker compose logs caddy`).

**Bootstrap your accounts:**

1. Visit `https://<your-domain>` — you'll be redirected to `/login`.
2. **Register the first account.** The very first user is automatically granted
   the **admin** role. (The UI offers this because `/api/auth/me` reports
   `is_first_user: true`.)
3. Log in, go to **`/account`**, and create **invite codes** for your group
   (set uses/expiry). Share a code + the register link with each person; they
   register with the invite code and become `member`s.

Smoke test from the shell:

```bash
curl -s https://<your-domain>/api/health
```

---

## 5. Email Morning Reports (SMTP + weekday cron)

### 5a. Pick an email sender and set SMTP vars in `.env`

Any of these work; Resend is the easiest free tier (3k emails/mo):

**Resend** (recommended):
```ini
SMTP_HOST=smtp.resend.com
SMTP_PORT=587
SMTP_USER=resend
SMTP_PASSWORD=<your Resend API key, starts with re_...>
SMTP_FROM=reports@yourdomain.com     # must be a verified sender/domain in Resend
SMTP_TO=                              # optional default recipient; users set their own on /account
```

**Postmark:**
```ini
SMTP_HOST=smtp.postmarkapp.com
SMTP_PORT=587  # (or 2525 for TLS)
SMTP_USER=<postmark server token>
SMTP_PASSWORD=
SMTP_FROM=reports@yourdomain.com
```

**Gmail with an App Password** (personal use; enable 2FA first, then create an
App Password under Google Account → Security):
```ini
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=you@gmail.com
SMTP_PASSWORD=<16-char app password>
SMTP_FROM=you@gmail.com
```

Restart after changing: `docker compose up -d`.

### 5b. Users subscribe

Each user opens **`/account` → Email Subscriptions**, picks a chartlist,
recipient email, LLM mode (`template` or `auto`), and schedule time. Subscriptions
persist in the `email_subscriptions` table; every report includes a 1-click
unsubscribe link.

### 5c. Schedule the weekday send

The stack ships a **one-shot cron-profile service** that runs
`chan-stocks send-scheduled-reports`: it renders each enabled subscription with
its owner's saved settings/watchlist, saves it to report history, emails it, and
updates `last_sent_at`. It is *not* started by `docker compose up` (no daemon, no
wasted memory) — trigger it from the host's crontab instead:

```bash
crontab -e
```

Add (11:30 UTC = 07:30 US Eastern during EDT / 06:30 EST; adjust to your market):

```cron
30 11 * * 1-5 cd /opt/chan-stocks && docker compose --profile cron run --rm scheduler >> /opt/chan-stocks/reports/cron.log 2>&1
```

Manual test (also useful for a dry run before the first cron fire):

```bash
docker compose --profile cron run --rm scheduler
```

> **Alternative:** if you prefer a long-running scheduler container
> (e.g. supercronic with `30 11 * * 1-5` inside the image), you can add one, but
> the profile + host-cron split above keeps the always-on footprint to exactly
> four containers and makes the send logic auditable in one command.

---

## 6. Hybrid $0 LLM: VPS + your home GPU over Tailscale

Morning Reports can be synthesized by an LLM instead of the `template` engine.
Instead of paying for an API, run `llama-server` on a home machine with a GPU
and let the VPS reach it privately over [Tailscale](https://tailscale.com):

1. **Home machine:** install Tailscale, then serve a model:
   ```bash
   llama-server -m /models/your-model.gguf --host 0.0.0.0 --port 8080
   tailscale ip -4        # note the 100.x.y.z address
   ```
2. **VPS:** install Tailscale and `tailscale up` with the same tailnet. Verify:
   ```bash
   curl http://100.x.y.z:8080/v1/models
   ```
3. **`.env` on the VPS:**
   ```ini
   LLM_PROVIDER=auto
   OPENAI_BASE_URL=http://100.x.y.z:8080/v1
   OPENAI_MODEL=<model name llama-server reports>
   ```
4. `docker compose up -d` to apply.

**Behavior when your home machine is off:** the provider chain degrades
gracefully — with `LLM_PROVIDER=auto`, if the OpenAI-compatible endpoint is
unreachable, report generation falls back to `template` (deterministic synthesis)
rather than failing. So scheduled emails keep going even when the GPU box is
asleep; you just get template-quality prose until it's back.

---

## 7. Operations quick reference

```bash
# Update to a new release:
cd /opt/chan-stocks && git pull
docker compose up -d --build          # rebuilds api & web, recreates changed services

# Logs:
docker compose logs -f api web caddy

# Restart one service:
docker compose restart web

# Database backup / restore / psql:  see docs/POSTGRES_GUIDE.md §5

# Full teardown (KEEPS volumes — data survives):
docker compose down

# Full wipe (DESTROYS Postgres data + cached bars):
docker compose down -v
```

### Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| Caddy logs `unable to obtain certificate` | DNS not pointing at the VPS yet, or IPv6 broken. Check `dig +short <domain>`; wait for TTL; ensure ports 80/443 are open in the VPS firewall. |
| `api` restart-looping | `docker compose logs api` — usually a bad `POSTGRES_PASSWORD` (contains `@` or `/`? URL-encode it) or Postgres not healthy yet. |
| Login works but API calls 401 after reload | `SESSION_COOKIE_SECURE=true` requires HTTPS — make sure you're on the `https://` origin, not `http://`. |
| Google login redirects back with error | Redirect URI in Google Console must **exactly** equal `GOOGLE_REDIRECT_URI` (including trailing path). |
| Scheduled email not arriving | Check `reports/cron.log`; test with `docker compose --profile cron run --rm scheduler`; verify SMTP vars and that the user's subscription is enabled. |