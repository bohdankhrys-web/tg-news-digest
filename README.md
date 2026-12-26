# Telegram News Digest

A multi-user Telegram bot that collects posts from public channels into
PostgreSQL and creates a concise news digest only when a user requests one.
Rule-based ad filtering, semantic event grouping, source links, delivery memory,
and a deterministic fallback keep the on-demand workflow useful when the LLM
provider is unavailable.

## Architecture

- **Bot** — aiogram long polling for channel management, manual digest requests,
  and per-user statistics.
- **Collector** — a separate Telethon worker that incrementally stores public
  channel posts. It does not call the LLM.
- **Processor** — explainable ad filtering, validated OpenAI-compatible
  summarization, event grouping, token/cost accounting, and fallback formatting.
- **Database** — PostgreSQL with SQLAlchemy async repositories and Alembic
  migrations. Users share channel and post records; delivery history is per user.

## Tech stack

Python 3.12, aiogram 3, Telethon `StringSession`, PostgreSQL, SQLAlchemy async,
Alembic, Pydantic Settings, OpenAI-compatible API, pytest, and Ruff.

## Local setup

1. Copy `.env.example` to `.env`. Set `BOT_TOKEN`, `TG_API_ID`, `TG_API_HASH`,
   and a strong `POSTGRES_PASSWORD`. Configure `LLM_API_KEY`, `LLM_BASE_URL`,
   and `LLM_MODEL` to enable AI summaries; without them, the bot uses the
   deterministic fallback.
2. Generate a Telethon session with the separate test account:

   ```powershell
   .\.venv\Scripts\python.exe scripts\generate_session.py
   ```

   Or, after building the image, run
   `docker compose run --rm bot python scripts/generate_session.py`.
   Put the printed `TELETHON_STRING_SESSION` value in `.env`. Treat it like a
   password; never commit or share it. The helper uses in-memory `StringSession`
   and does not create a session file.
3. Start PostgreSQL and apply the schema:

   ```powershell
   docker compose up -d db
   docker compose build
   docker compose run --rm bot alembic upgrade head
   ```
4. Start the bot and shared collector:

   ```powershell
   docker compose up -d
   docker compose logs -f bot collector
   ```

The database port is published only on `127.0.0.1`. The bot and collector wait
for PostgreSQL's health check before starting.

For local Python development:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m src.main
```

## Bot commands

| Command | Action |
| --- | --- |
| `/start`, `/help` | Show usage and the manual digest button |
| `/add @channel` | Subscribe to a public Telegram channel |
| `/remove @channel` | Unsubscribe from a channel |
| `/channels` | List your subscribed channels |
| `/digest` | Build and deliver new posts from the configured freshness window |
| `/stats` | Show scanned posts, filtered ads, merged duplicates, tokens, and estimated cost for today and the last seven days |

Digests are pull-only: the bot never sends scheduled digests or breaking-news
notifications. Posts are marked delivered for a user only after all digest
messages have been sent successfully.

## Tests and lint

Unit tests mock database, Telegram, and LLM interactions; they do not make live
service calls.

```powershell
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\pytest.exe
```
