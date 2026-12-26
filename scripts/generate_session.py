import asyncio
import os
import sys
from pathlib import Path

from dotenv import dotenv_values
from telethon import TelegramClient
from telethon.sessions import StringSession


def _setting(
    environment: dict[str, str],
    dotenv: dict[str, str | None],
    name: str,
    legacy_name: str,
) -> str | None:
    return (
        environment.get(name)
        or environment.get(legacy_name)
        or dotenv.get(name)
        or dotenv.get(legacy_name)
    )


def load_credentials() -> tuple[int, str]:
    env_path = Path(__file__).resolve().parents[1] / ".env"
    values = dotenv_values(env_path) if env_path.exists() else {}
    api_id_value = _setting(os.environ, values, "TELETHON_API_ID", "TG_API_ID")
    api_hash = _setting(os.environ, values, "TELETHON_API_HASH", "TG_API_HASH")

    if not api_id_value or not api_hash:
        raise SystemExit(
            "Set TELETHON_API_ID and TELETHON_API_HASH in .env or the environment."
        )
    try:
        api_id = int(api_id_value)
    except ValueError as error:
        raise SystemExit("TELETHON_API_ID must be a positive integer.") from error
    if api_id <= 0:
        raise SystemExit("TELETHON_API_ID must be a positive integer.")
    return api_id, api_hash


async def generate_session(api_id: int, api_hash: str) -> str:
    client = TelegramClient(StringSession(), api_id, api_hash)
    try:
        await client.start()
        return client.session.save()
    finally:
        await client.disconnect()


def main() -> None:
    api_id, api_hash = load_credentials()
    session_string = asyncio.run(generate_session(api_id, api_hash))
    print(
        "WARNING: This session string grants access to your Telegram account. "
        "Keep it private and never commit it.",
        file=sys.stderr,
    )
    print(f"TELETHON_STRING_SESSION={session_string}")


if __name__ == "__main__":
    main()
