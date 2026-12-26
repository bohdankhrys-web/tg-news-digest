\# News Digest Bot — MVP Specification



\## 1. Goal

Multi-user Telegram bot that collects posts from public subscribed Telegram

channels into a shared PostgreSQL database, filters out ads, deduplicates

overlapping news by meaning, and sends a concise AI-summarized digest strictly

on manual button click.



\## 2. Tech Stack

\- Language/runtime: Python 3.11+ (async-first)

\- Bot framework: `aiogram` (long polling, no domain/SSL required)

\- Telegram ingestion: `Telethon` using `StringSession` (separate test account)

\- Database: PostgreSQL + `SQLAlchemy` (async) + `asyncpg` + `Alembic`

\- Settings/validation: `pydantic-settings`, Pydantic

\- LLM client: OpenAI-compatible SDK (`openai`) + `httpx` via a single

&#x20; interchangeable provider adapter configured through env vars

\- Infrastructure: `docker-compose.yml` with 3 services (`db`, `collector`, `bot`)

\- Quality \& CI: `pytest`, `pytest-asyncio`, `ruff`, GitHub Actions workflow



\## 3. Scope Boundaries

\### In Scope (MVP)

\- Multi-user channel management (add / remove / list subscribed public channels)

\- Shared background channel ingestion into PostgreSQL (`collector`)

\- Strictly on-demand digest generation via button click (pull-only)

\- Explicit notification when no new unread non-ad posts exist

\- Persistent read/delivery memory per user (no repeated posts)

\- Two-stage ad filtering (fast rule-based/regex filter first, then cheap LLM

&#x20; classification only for ambiguous posts, cached on `posts.is\_ad`)

\- Semantic deduplication of the same event across multiple channels

\- Concise anti-clickbait AI summarization (1–2 sentences per event) with

&#x20; source-confirmation count (`k/N sources`) and clickable original post links

\- Graceful fallback digest (plain grouped titles/first lines with links) if the

&#x20; LLM fails, times out, hits rate limits, or returns invalid JSON

\- `/stats` command showing counts (scanned, ads filtered, duplicates merged),

&#x20; tokens used, and estimated cost in USD (day / week summary)



\### Out of Scope (Do Not Build)

\- Scheduled or automatic push digests (strictly on-demand button only)

\- Breaking-news push alerts

\- Voice/podcast audio digests

\- Web admin panel or mobile frontend

\- Payments or subscriptions

\- OCR / vision processing for image-only posts

\- Cross-day RAG / story threading and archive search

\- Extra brokers/frameworks (no Redis, Celery, or RabbitMQ in MVP)



\## 4. Database Schema (PostgreSQL, UTC `TIMESTAMPTZ`)

All Telegram identifiers (`tg\_user\_id`, `tg\_channel\_id`, `tg\_message\_id`,

`last\_message\_id`) MUST use `BIGINT`.



1\. `users`

&#x20;  - `id` (PK)

&#x20;  - `tg\_user\_id` (`BIGINT UNIQUE NOT NULL`)

&#x20;  - `created\_at` (`TIMESTAMPTZ NOT NULL`)

2\. `channels`

&#x20;  - `id` (PK)

&#x20;  - `tg\_channel\_id` (`BIGINT UNIQUE NOT NULL`)

&#x20;  - `username` (`VARCHAR`, nullable)

&#x20;  - `title` (`VARCHAR NOT NULL`)

&#x20;  - `last\_message\_id` (`BIGINT`, nullable)

&#x20;  - `last\_fetched\_at` (`TIMESTAMPTZ`, nullable)

&#x20;  - `is\_active` (`BOOLEAN NOT NULL DEFAULT TRUE`)

&#x20;  - `error\_count` (`INT NOT NULL DEFAULT 0`)

3\. `user\_channels`

&#x20;  - `user\_id` (FK -> `users.id`)

&#x20;  - `channel\_id` (FK -> `channels.id`)

&#x20;  - Primary Key: `(user\_id, channel\_id)`

&#x20;  - `added\_at` (`TIMESTAMPTZ NOT NULL`)

4\. `posts`

&#x20;  - `id` (PK)

&#x20;  - `channel\_id` (FK -> `channels.id`)

&#x20;  - `tg\_message\_id` (`BIGINT NOT NULL`)

&#x20;  - Unique constraint: `(channel\_id, tg\_message\_id)`

&#x20;  - `text` (`TEXT NOT NULL`)

&#x20;  - `url` (`TEXT`, nullable)

&#x20;  - `published\_at` (`TIMESTAMPTZ NOT NULL`)

&#x20;  - `is\_ad` (`BOOLEAN`, nullable — `NULL` not classified yet)

&#x20;  - `ad\_reason` (`VARCHAR`, nullable)

5\. `digest\_runs`

&#x20;  - `id` (PK)

&#x20;  - `user\_id` (FK -> `users.id`)

&#x20;  - `status` (`VARCHAR NOT NULL`: `ok` | `empty` | `fallback` | `error`)

&#x20;  - `posts\_scanned` (`INT NOT NULL DEFAULT 0`)

&#x20;  - `ads\_filtered` (`INT NOT NULL DEFAULT 0`)

&#x20;  - `dups\_merged` (`INT NOT NULL DEFAULT 0`)

&#x20;  - `prompt\_tokens` (`INT NOT NULL DEFAULT 0`)

&#x20;  - `completion\_tokens` (`INT NOT NULL DEFAULT 0`)

&#x20;  - `cost\_usd` (`NUMERIC(12, 6) NOT NULL DEFAULT 0`)

&#x20;  - `created\_at` (`TIMESTAMPTZ NOT NULL`)

6\. `delivered\_posts`

&#x20;  - `user\_id` (FK -> `users.id`)

&#x20;  - `post\_id` (FK -> `posts.id`)

&#x20;  - `digest\_run\_id` (FK -> `digest\_runs.id`)

&#x20;  - Primary Key: `(user\_id, post\_id)`



\## 5. Folder Structure

\- `src/config.py` — Pydantic Settings reading `.env` lazily via cached

&#x20; `get\_settings()` (must not crash on import when `.env` is absent)

\- `src/db/` — SQLAlchemy async models, engine/session factory, repositories,

&#x20; and Alembic migrations

\- `src/collector/` — Telethon worker fetching new posts from active channels

&#x20; into `posts`, plus a standalone one-time script to generate `StringSession`

\- `src/processor/` — pure business logic pipeline:

&#x20; - `ad\_filter.py` — rule-based/regex ad detection (markers, invite links,

&#x20;   referral patterns, stop-phrases)

&#x20; - `llm\_client.py` — OpenAI-compatible async adapter with strict Pydantic JSON

&#x20;   validation, timeouts, retries, and token/cost accounting (model pricing map

&#x20;   with safe `0` default for unknown models)

&#x20; - `pipeline.py` — orchestrates ad filtering, semantic deduplication,

&#x20;   summarization, and source-count formatting (`k/N sources`)

&#x20; - `fallback.py` — deterministic grouped digest of titles/first lines with

&#x20;   links when the LLM path fails

\- `src/bot/` — `aiogram` handlers (`/start`, add/remove/list channels, button

&#x20; "Отримати дайджест", `/stats`), keyboards, per-user in-flight click lock, and

&#x20; message chunking respecting Telegram's 4096-character limit

\- `tests/` — mocked `pytest` unit tests (no live Telegram or LLM calls)



\## 6. Configuration Variables (`.env`)

\- `BOT\_TOKEN`

\- `TG\_API\_ID`, `TG\_API\_HASH`, `TG\_STRING\_SESSION`

\- `POSTGRES\_HOST`, `POSTGRES\_PORT`, `POSTGRES\_DB`, `POSTGRES\_USER`,

&#x20; `POSTGRES\_PASSWORD`, `DATABASE\_URL` (optional override or computed asyncpg URL)

\- `LLM\_API\_KEY`, `LLM\_BASE\_URL`, `LLM\_MODEL`

\- `DIGEST\_WINDOW\_HOURS` (default `24`)

\- `MAX\_POSTS\_PER\_DIGEST` (default `40`)

\- `FETCH\_INTERVAL\_SECONDS` (default `300`)

\- `LOG\_LEVEL` (default `INFO`)



\## 7. Key Data \& Reliability Rules

1\. \*\*Shared ingestion (zero LLM tokens in collector):\*\* each active channel is

&#x20;  fetched once per `FETCH\_INTERVAL\_SECONDS` regardless of subscriber count.

&#x20;  Ingestion is idempotent via `UNIQUE (channel\_id, tg\_message\_id)`.

2\. \*\*Telethon safety:\*\* handle `FloodWaitError` with explicit sleep/backoff,

&#x20;  pause between channels, increment `channels.error\_count` on repeated errors,

&#x20;  and auto-disable (`is\_active = false`) broken/inaccessible channels.

3\. \*\*Pull-only freshness window \& cap:\*\* on button click, select candidate posts

&#x20;  that satisfy ALL of:

&#x20;  - channel is in `user\_channels` for that user

&#x20;  - `published\_at >= now() - DIGEST\_WINDOW\_HOURS

