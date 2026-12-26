import asyncio
import json
import logging
from datetime import UTC, datetime
from typing import Any

from aiogram import Bot, Dispatcher

from src.bot import router
from src.collector.telethon_collector import create_telegram_client
from src.config import get_settings
from src.db.session import dispose_engine, get_session_factory


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level_name: str) -> None:
    level = logging.getLevelName(level_name.upper())
    if not isinstance(level, int):
        raise ValueError(f"Unsupported LOG_LEVEL: {level_name}")
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLogFormatter())
    logging.basicConfig(level=level, handlers=[handler], force=True)
    logging.getLogger("aiogram").setLevel(max(level, logging.WARNING))
    logging.getLogger("telethon").setLevel(max(level, logging.WARNING))


async def run_bot() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    if settings.bot_token is None or not settings.bot_token.get_secret_value().strip():
        raise RuntimeError("BOT_TOKEN must be set before starting the bot")

    bot = Bot(token=settings.bot_token.get_secret_value())
    telegram_client = None
    connected = False
    try:
        telegram_client = create_telegram_client(settings)
        await telegram_client.connect()
        connected = True
        if not await telegram_client.is_user_authorized():
            raise RuntimeError(
                "The Telethon session is not authorized; generate it with "
                "scripts/generate_session.py."
            )

        dispatcher = Dispatcher()
        dispatcher.include_router(router)
        await dispatcher.start_polling(
            bot,
            session_factory=get_session_factory(),
            telegram_client=telegram_client,
            close_bot_session=False,
        )
    finally:
        try:
            if connected and telegram_client is not None:
                await telegram_client.disconnect()
        finally:
            try:
                await bot.session.close()
            finally:
                await dispose_engine()


def main() -> None:
    asyncio.run(run_bot())


if __name__ == "__main__":
    main()
