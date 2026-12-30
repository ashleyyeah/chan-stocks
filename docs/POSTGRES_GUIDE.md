# PostgreSQL Guide — a hands-on tour for this codebase

This guide teaches PostgreSQL **through the Chan-Stocks schema**, not in the
abstract. Everything here assumes the Docker Compose stack from `docker-compose.yml`
is running (`docker compose up -d`) and you are working against the `chan_stocks`
database it provisions.

---

## 1. Why PostgreSQL (and not just SQLite) for multi-user?

The single-user version of this app ran on SQLite files under `data/`. That is
perfectly fine for one person — but the moment a handful of people log in, edit
watchlists, generate reports, and receive scheduled emails, SQLite's limits bite:

| Need | SQLite behavior | PostgreSQL behavior |
|---|---|---|
| **Concurrent writes** (several users saving settings at once) | One writer at a time; `database is locked` errors under contention | Real MVCC: many writers concurrently, each in its own transaction |
| **Crash safety of user data** (sessions, invites, reports) | Depends on journal mode & fsync timing | Full ACID with WAL + fsync guarantees |
| **Querying inside JSON** (e.g. "which watchlists contain SPY?") | String/JSON blob, no indexing | `JSONB` with containment operators `@>`, `?`, and GIN indexes |
| **Time zones** (scheduling emails at 07:00 *user-local*) | Naive timestamps | `TIMESTAMPTZ` stores absolute instants; conversions are the DB's job |
| **Referential integrity** (delete a user → remove their sessions) | FK enforcement off by default | `FOREIGN KEY ... ON DELETE CASCADE` enforced always |
| **Per-user uniqueness** (same chartlist name twice for one user) | Manual checks in app code | Composite `UNIQUE(user_id, name)` constraint at the DB level |
| **Networked access** (API + cron + psql from elsewhere) | Filesystem-level only | Client/server protocol; any host can connect with credentials |

The schema stays portable: `migrations/versions/0001_initial_multi_tenant.py` uses
`sa.JSON().with_variant(postgresql.JSONB(), "postgresql")`, so the same models run
on SQLite locally (`DATABASE_URL=sqlite:///data/chan_app.db`) and JSONB on Postgres
in production. UUID primary keys are `String(36)` rather than a native UUID type,
which keeps both dialects happy.

**What deliberately stays shared:** the OHLCV market-data cache
(`data/market_data.db`, SQLite) is *not* per-user and *not* migrated into Postgres.
Every user watches the same underlying price bars; duplicating yfinance/Alpaca
downloads per user would waste quota and disk. The compose file mounts a named
volume `market_data:/app/data` so this cache survives container rebuilds while
Postgres holds all per-user state.

---

## 2. The seven tables (and why `ohlcv_bars` isn't one of them)

All defined in `migrations/versions/0001_initial_multi_tenant.py`:

```
                       ┌──────────────┐
                       │    users     │  email (UNIQUE), password_hash,
                       │              │  google_sub (UNIQUE), role
                       └──────┬───────┘
        ┌──────────┬──────────┼───────────┬──────────────┬───────────────┐
        │ CASCADE  │ CASCADE  │  CASCADE  │   CASCADE    │   CASCADE     │ (SET NULL)
   ┌────▼─────┐ ┌──▼────────┐ │      ┌────▼───────┐ ┌────▼──────────┐ ┌─▼──────────────┐
   │ sessions │ │user_settings│ │      │user_      │ │email_         │ │ invite_codes   │
   │ token_   │ │strategy,  │ │      │chartlists  │ │subscriptions   │ │ code (PK),     │
   │ hash,    │ │thresholds,│ │      │ JSONB      │ │ recipient,     │ │ max_uses,      │
   │ expires_ │ │theme,     │ │      │ symbols[], │ │ schedule_time, │ │ uses_count,    │
   │ at       │ │indicators │ │      │ UNIQUE     │ │ unsubscribe_   │ │ expires_at     │
   │          │ │(JSONB)    │ │      │ (user_id,  │ │ token          │ │                │
   └──────────┘ └───────────┘ │      │  name)     │ └────────────────┘ └────────────────┘
                              │      └─────┬──────┘
                        ┌─────▼────────┐   │ (soft link by chartlist_name string,
                        │ user_reports │   │  not an FK — reports outlive renames)
                        │ markdown,    │   │
                        │ html, payload│◄──┘
                        │ (JSONB),     │
                        │ report_date  │
                        └──────────────┘
```

| # | Table | Purpose | Key design point |
|---|---|---|---|
| 1 | `users` | One row per login (password or Google). The **first** registered user gets `role = 'admin'`. | `UNIQUE` indexes on `email` and `google_sub`; Argon2id `password_hash` is nullable (Google-only accounts) |
| 2 | `sessions` | HttpOnly cookie sessions; only a SHA-256 **hash** of the token is stored, so a DB leak doesn't reveal live sessions | `ON DELETE CASCADE` — deleting a user kills their sessions instantly; `token_hash` UNIQUE for O(1) lookup |
| 3 | `invite_codes` | Admin-minted codes controlling who may register | `ON DELETE SET NULL` — invites survive the creator's account deletion |
| 4 | `user_settings` | Per-user strategy mode, position-size caps, indicator periods, theme | PK **is** the `user_id` (1:1); `indicator_settings` is JSONB so new indicator knobs need no migration |
| 5 | `user_chartlists` | Named symbol watchlists per user | Composite `UNIQUE(user_id, name)` — "Core ETF" can exist once per user but twice across users; `symbols` is a JSONB array queried with `@>` |
| 6 | `user_reports` | Saved morning-report history (markdown + HTML + full JSON payload) | `payload` JSONB lets the UI re-render an old report without recomputing indicators |
| 7 | `email_subscriptions` | Who gets scheduled morning emails, when, and in which LLM mode | UNIQUE `unsubscribe_token` powers 1-click unsubscribe links; `last_sent_at` makes cron runs idempotent |

**Why `ohlcv_bars` (the market-data cache) stays shared SQLite:** bars are
public market data keyed only by `(symbol, timeframe, timestamp)` — there is no
`user_id` dimension. Keeping it in one SQLite file under the `market_data` volume
means one yfinance fetch serves every user, and the analytics pipeline reads it
exactly as it did pre-multi-tenant. If you ever need Postgres for bars too, that's
a natural future migration (it would benefit most from PostgreSQL's bulk COPY and
partitioning).

---

## 3. How Alembic migrations work here

`alembic.ini` intentionally contains **no credentials**: `migrations/env.py`
reads `DATABASE_URL` from the environment (or `.env`) at runtime, so the same
migration files work against SQLite in dev and Postgres in prod.

```bash
# Apply all pending migrations (the API container does this on every boot):
uv run alembic upgrade head

# Where am I?
uv run alembic current          # e.g. 0001_initial_multi_tenant (head)
uv run alembic history

# Roll back exactly one revision:
uv run alembic downgrade -1

# After changing models, generate a new migration from the diff:
uv run alembic revision --autogenerate -m "add report tags column"
# ALWAYS read the generated file before applying — autogenerate misses
# drops/renames and anything done in raw SQL. Then:
uv run alembic upgrade head
```

Inside Docker (production Postgres):

```bash
docker compose exec api uv run alembic current
docker compose exec api uv run alembic upgrade head
```

Because `DATABASE_URL` drives everything, you can also point Alembic at your
local SQLite copy for rehearsal:

```bash
DATABASE_URL=sqlite:///data/chan_app.db uv run alembic upgrade head
```

---

## 4. `psql` cheat sheet

Open a shell inside the database container:

```bash
docker compose exec postgres psql -U chan -d chan_stocks
```

(`-U chan -d chan_stocks` match the `POSTGRES_USER` / `POSTGRES_DB` defaults in
`.env`; adjust if you changed them.)

### Meta-commands

```text
\dt                     -- list all tables (you should see 7 + alembic_version)
\d users                -- describe one table: columns, types, defaults
\d+ user_chartlists     -- verbose: also shows indexes & constraints
\di                     -- list all indexes
\du                     -- list roles
\l                     -- list databases
\q                      -- quit
```

### Inspecting the schema

```sql
-- What does a chartlist row actually look like?
SELECT id, user_id, name, symbols, updated_at FROM user_chartlists LIMIT 5;

-- All tables with row counts (fast approximations):
SELECT relname, n_live_tup FROM pg_stat_user_tables ORDER BY n_live_tup DESC;
```

### Querying JSONB columns

```sql
-- Which watchlists contain SPY?  (@> = "contains")
SELECT name, symbols
FROM user_chartlists
WHERE symbols @> '["SPY"]'::jsonb;

-- Does the indicator settings blob enable a given key? (? = "key exists")
SELECT user_id FROM user_settings
WHERE indicator_settings ? 'rsi_14';

-- Pull one field out of JSONB:
SELECT name, symbols->>0 AS first_symbol FROM user_chartlists;

-- Unnest a JSONB array into rows (one row per symbol per list):
SELECT name, jsonb_array_elements_text(symbols) AS symbol FROM user_chartlists;
```

### Users, sessions, invites

```sql
-- Who is registered, and their role?
SELECT email, display_name, role, is_active, created_at FROM users ORDER BY created_at;

-- Active (non-expired) sessions right now:
SELECT u.email, s.user_agent, s.expires_at
FROM sessions s JOIN users u ON u.id = s.user_id
WHERE s.expires_at > now();

-- Expired sessions you can clean up:
DELETE FROM sessions WHERE expires_at < now();

-- Invite codes: how many uses remain, and when do they expire?
SELECT code, max_uses, uses_count,
       (max_uses - uses_count) AS remaining,
       expires_at
FROM invite_codes ORDER BY created_at DESC;
```

### Performance introspection

```sql
-- How does the planner execute this query? (runs it, shows real timings)
EXPLAIN (ANALYZE, BUFFERS)
SELECT * FROM user_chartlists WHERE symbols @> '["SPY"]'::jsonb;

-- Slowest statements since the last server restart:
-- (requires pg_stat_statements in shared_preload_libraries; skip if unavailable)
SELECT query, calls, mean_exec_ms FROM (
  SELECT query, calls,
         (total_exec_time / calls)::numeric(12,2) AS mean_exec_ms
  FROM pg_stat_statements ORDER BY total_exec_time DESC LIMIT 10
) t;

-- Table & index sizes:
SELECT pg_size_pretty(pg_database_size('chan_stocks')) AS db_size;
```

If `EXPLAIN ANALYZE` shows a **Seq Scan** on `user_chartlists` for a JSONB
`@>` filter and that query becomes hot, add a GIN index in a new Alembic
migration: `op.create_index(..., ["symbols"], postgresql_using="gin")`.

---

## 5. Backups & restores

### Backup (`pg_dump`)

```bash
# Plain SQL dump (portable, human-readable):
docker compose exec -T postgres pg_dump -U chan -d chan_stocks > backup_$(date +%F).sql

# Compressed custom format (fast, selective restore with pg_restore):
docker compose exec -T postgres pg_dump -U chan -d chan_stocks -Fc > backup_$(date +%F).dump
```

Dump the shared OHLCV SQLite cache too — it's cheap insurance against re-downloading years of bars:

```bash
docker compose exec -T api cat /app/data/market_data.db > market_data_$(date +%F).db
```

### Restore

```bash
# Into the running container (recreates schema & data):
docker compose exec -T postgres psql -U chan -d chan_stocks < backup_2026-01-15.sql

# Or from a custom-format dump:
docker compose exec -T postgres pg_restore -U chan -d chan_stocks --clean --if-exists backup_2026-01-15.dump
```

### Into a fresh database / new machine

```bash
docker compose exec postgres psql -U chan -c "CREATE DATABASE chan_stocks_backup;"
docker compose exec -T postgres pg_dump -U chan -d chan_stocks | \
  docker compose exec -T postgres psql -U chan -d chan_stocks_backup
```

### Scheduled nightly backup (host cron)

```cron
30 3 * * * cd /opt/chan-stocks && docker compose exec -T postgres pg_dump -U chan -d chan_stocks | gzip > /var/backups/chan_$(date +\%F).sql.gz
```

> **Never** commit dumps to git — they contain password hashes, session hashes,
> and email addresses. Store them off-box (rsync/S3/rclone).

---

## 6. One-minute mental model recap

- **`users` is the root**; everything else hangs off it with `ON DELETE CASCADE`.
- **Secrets are stored hashed** (`password_hash`, `token_hash`) — a DB leak is annoying, not catastrophic.
- **JSONB columns** (`symbols`, `indicator_settings`, `payload`) are escape hatches that keep fast-moving UI features out of the migration queue; query them with `@>`, `?`, `->>`.
- **Alembic owns the schema**; never hand-`CREATE TABLE` in production — write a migration so every environment converges.
- **The market-data cache stays shared SQLite** — per-user state goes to Postgres, public price bars stay in one file.