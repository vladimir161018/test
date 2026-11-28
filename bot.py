"""Точка входа: запуск Telegram-бота для учёта тренировок."""
import asyncio
import logging
import os
import sys

from dotenv import load_dotenv

# .env нужно загрузить до импорта database (он читает DB_PATH и TIMEZONE)
load_dotenv()

from aiogram import Bot, Dispatcher  # noqa: E402
from aiogram.client.default import DefaultBotProperties  # noqa: E402
from aiogram.client.session.aiohttp import AiohttpSession  # noqa: E402
from aiogram.enums import ParseMode  # noqa: E402
from aiogram.types import BotCommand  # noqa: E402

import database  # noqa: E402
from handlers import router  # noqa: E402


async def main() -> None:
    token = os.getenv("BOT_TOKEN")
    if not token:
        sys.exit("Не найден BOT_TOKEN. Скопируйте .env.example в .env и вставьте токен от @BotFather.")

    await database.init_db()

    # Если задан HTTPS_PROXY (корпоративная сеть, облачный контейнер) — ходим в Telegram через него
    proxy = os.getenv("HTTPS_PROXY") or os.getenv("https_proxy")
    session = AiohttpSession(proxy=proxy) if proxy else None
    bot = Bot(token=token, session=session, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(router)

    await bot.set_my_commands([
        BotCommand(command="start", description="Главное меню"),
        BotCommand(command="help", description="Как записывать подходы"),
    ])

    logging.info("Бот запущен")
    await dp.start_polling(bot)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
