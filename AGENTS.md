\# Repository Rules

\- Always follow `SPEC.md` as the source of truth.

\- Implement strictly the single step requested in the prompt; do not build future modules early.

\- Keep diffs small and readable. Do not add Redis, Celery, RabbitMQ, or extra frameworks.

\- Do not run `git commit` or `git push`.

\- Never hardcode secrets or create real `.env` / `\*.session` files with credentials.

\- For business logic changes, add mocked `pytest` unit tests (no real Telegram or LLM calls).

\- At the end of each task, run `ruff check .` (and `pytest` once tests exist) and list every file created or modified.

