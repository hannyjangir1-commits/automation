# Venturelume

> **Light the path from idea to startup.**

Venturelume is a Python-first, chat-first startup mentor for technical students who want to turn an idea or course project into a startup without prior business knowledge.

## Architecture & Tech Stack

- **Backend:** Python 3.12+, FastAPI, Jinja2 templates, HTMX (locally vendored), minimal CSP-safe JS, accessible dark-first CSS with light toggle
- **Database & Migrations:** SQLAlchemy 2 (async), Alembic, `asyncpg` (Supabase PostgreSQL + `pgvector`), `aiosqlite` (local development/tests), RLS-ready schema
- **Security:** Argon2id password hashing (`argon2-cffi`), Authlib/PKCE Google OAuth (`state` + `nonce` + `S256`), server-side rotatable/revocable sessions, double-submit signed CSRF tokens, `nh3` Markdown/XSS sanitization, strict CSP & security headers, SSRF-hardened `httpx` research client, sliding-window rate limits, request size limits, log secret redaction
- **AI & Research:** Google Gemini free tier primary (`gemini-2.5-flash`), pluggable free-tier fallbacks (Hugging Face / DeepSeek), structured Pydantic v2 JSON outputs, prompt-injection delimiters, untrusted external source labeling, hidden-by-default research links
- **Email:** Transactional-only abstraction (`ConsoleEmailProvider`, `SMTPEmailProvider`, `SupabaseAuthEmailProvider`) for verification, password reset, and login security alerts
- **UI craft:** The project-local `.agents/skills/unslop` skill audits and refines the interface using an adapted workflow from [heydamir/unslop](https://github.com/heydamir/unslop), retained under its CC BY 4.0 license with author attribution.

## Local Setup

1. Create and activate a virtual environment:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -e ".[dev]"
   ```
2. Copy `.env.example` to `.env` and fill in your secrets (`GEMINI_API_KEY`, `SESSION_SECRET_KEY`, `CSRF_SECRET_KEY`, etc.). Never commit `.env`.
3. Run database migrations:
   ```powershell
   alembic upgrade head
   ```
4. Start the local server:
   ```powershell
   uvicorn app.main:app --reload
   ```
5. Open `http://127.0.0.1:8000`.

## Running Tests & Quality Checks

```powershell
pytest
ruff check app tests alembic
mypy app
bandit -r app -c pyproject.toml
pip-audit
```

## Free Deployment Plan (Render + Cloudflare + Supabase)

This v1 architecture is designed to run on **$0/month free tiers** with zero paid dependencies:

### 1. Supabase (PostgreSQL + pgvector + Optional Auth Email)
1. Use project `https://wnicnuoxbykanfkbmbhv.supabase.co`.
2. In Supabase SQL Editor, verify `vector` extension is enabled (`CREATE EXTENSION IF NOT EXISTS vector;`) — Alembic migration `0001_initial_schema.py` runs this automatically on PostgreSQL and enables Row-Level Security (RLS) policies on all user-owned tables.
3. Copy the Supabase Postgres connection string (`postgresql+asyncpg://postgres:<DB_PASSWORD>@db.wnicnuoxbykanfkbmbhv.supabase.co:5432/postgres?ssl=require`) into `DATABASE_URL` on Render.
4. Run `alembic upgrade head` against the Supabase database from CI or a one-off deploy command.

### 2. Render (Free Web Service)
1. Create a new **Web Service** connected to this repository (free tier).
2. **Build Command:** `pip install .`
3. **Start Command:** `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT`
4. **Health Check Path:** `/healthz`
5. Configure environment variables in Render Dashboard:
   - `APP_ENV=production`
   - `APP_BASE_URL=https://your-domain.example`
   - `COOKIE_SECURE=true`
   - `ALLOWED_ORIGINS=https://your-domain.example`
   - `SESSION_SECRET_KEY` and `CSRF_SECRET_KEY` (32+ random bytes)
   - `DATABASE_URL` (Supabase PostgreSQL URL with `postgresql+asyncpg://`)
   - `SUPABASE_URL=https://wnicnuoxbykanfkbmbhv.supabase.co`
   - `SUPABASE_ANON_KEY` (optional for `supabase_auth` email delivery)
   - `GEMINI_API_KEY` (Google AI Studio free tier)
   - `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, `GOOGLE_OAUTH_REDIRECT_URI=https://your-domain.example/auth/google/callback`
   - `EMAIL_PROVIDER=supabase_auth` or `smtp` (with free SMTP relay credentials)

### 3. Cloudflare (Free DNS, TLS, WAF & Rate Limiting)
1. Point your domain DNS `CNAME` to the Render service hostname with Cloudflare proxy enabled (orange cloud).
2. Set **SSL/TLS mode** to **Full (strict)**.
3. Enable **Always Use HTTPS**, **Automatic HTTPS Rewrites**, and Cloudflare's free **Bot Fight Mode** + basic WAF rate-limiting rules on `/auth/*` and `/chat/*`.
4. Note: Render free tier spins down after 15 minutes of inactivity; Cloudflare's `/healthz` ping or cold-start page handles wakeups gracefully.
