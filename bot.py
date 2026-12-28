"""Run with: python bot.py (Python 3.11+)."""
import asyncio
import json
import logging
import os
from collections import defaultdict
from pathlib import Path

import httpx
from aiogram import Bot, Dispatcher, F
from aiogram.enums import ChatType
from aiogram.filters import Command, CommandStart
from aiogram.types import Message
from aiogram.utils.chat_action import ChatActionSender
from dotenv import load_dotenv

from memory import Memory, build_context
from routing import addressed_text, conversation_id

ROOT = Path(__file__).resolve().parent


async def main():
    load_dotenv(ROOT / ".env")
    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    key = os.getenv("API_KEY", "")
    if not token or not key or token.startswith("put_") or key.startswith("put_"):
        raise SystemExit("Заполни TELEGRAM_BOT_TOKEN и API_KEY в файле .env (образец: .env.example).")
    prompt_path = ROOT / os.getenv("PROMPT_FILE", "Prompts.txt")
    if not prompt_path.exists() or not prompt_path.read_text(encoding="utf-8-sig").strip():
        raise SystemExit(f"Заполни файл персонажа в UTF-8: {prompt_path}")
    limit = int(os.getenv("CONTEXT_TOKENS", "100000"))
    reserve = int(os.getenv("MAX_OUTPUT_TOKENS", "4096"))
    if reserve < 1 or limit <= reserve:
        raise SystemExit("CONTEXT_TOKENS должен быть больше положительного MAX_OUTPUT_TOKENS.")
    allowed = {int(x.strip()) for x in os.getenv("ALLOWED_USER_IDS", "").split(",") if x.strip()}
    memory = Memory(ROOT / "memory.db")
    locks = defaultdict(asyncio.Lock)
    bot = Bot(token)
    me = await bot.get_me()
    dp = Dispatcher()
    dp.message.filter(F.chat.type.in_({ChatType.PRIVATE, ChatType.GROUP, ChatType.SUPERGROUP}))

    def authorized(message):
        return message.from_user is not None and not message.from_user.is_bot and (not allowed or message.from_user.id in allowed)

    @dp.message(CommandStart())
    async def start(message: Message):
        if authorized(message):
            await message.answer(f"Привет! Напиши мне сообщение. В группе обращайся через @{me.username}, ответ на моё сообщение или /ask@{me.username} текст.\n/new — начать разговор заново\n/id — узнать свой Telegram ID")

    @dp.message(Command("id"))
    async def show_id(message: Message):
        await message.answer(f"Твой Telegram ID: {message.from_user.id}")

    @dp.message(Command("new", "reset"))
    async def reset(message: Message):
        if authorized(message):
            if message.chat.type != ChatType.PRIVATE:
                member = await bot.get_chat_member(message.chat.id, message.from_user.id)
                if member.status not in {"creator", "administrator"}:
                    await message.reply("Общую память группы может очистить только администратор.")
                    return
            cid = conversation_id(message)
            async with locks[cid]:
                memory.clear(cid)
                await message.answer("Память разговора очищена. Начнём заново!")

    async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=20)) as client:
        @dp.message(F.text)
        async def chat(message: Message):
            if not authorized(message):
                return
            text = addressed_text(message, me.id, me.username or "")
            if text is None:
                return
            if not text.strip():
                await message.reply("Добавь текст вопроса после /ask.")
                return
            uid = conversation_id(message)
            if message.chat.type != ChatType.PRIVATE:
                text = f"{message.from_user.full_name} (Telegram ID {message.from_user.id}): {text}"
            async with locks[uid]:
                try:
                    # Re-read on each turn: editing personality requires no restart.
                    prompt = prompt_path.read_text(encoding="utf-8-sig").strip()
                    if not prompt:
                        raise ValueError("Файл персонажа пуст. Заполни Prompts.txt.")
                    messages, kept = build_context(prompt, memory.history(uid), text, limit, reserve)
                    async with ChatActionSender.typing(bot=bot, chat_id=message.chat.id):
                        response = await client.post(
                            os.getenv("BASE_URL", "https://api.tokenwave.ru/v1").rstrip("/") + "/chat/completions",
                            headers={"Authorization": f"Bearer {key}"},
                            json={"model": os.getenv("MODEL_ID", "deepseek-v4.1-flash"), "messages": messages, "max_tokens": reserve},
                        )
                        response.raise_for_status()
                        answer = response.json()["choices"][0]["message"]["content"]
                        if not isinstance(answer, str) or not answer.strip():
                            raise ValueError("Модель вернула пустой ответ. Попробуй ещё раз.")
                        memory.save(uid, text, answer, kept)
                        # Telegram measures length in UTF-16; 2000 code points fits even emoji.
                        for offset in range(0, len(answer), 2000):
                            await message.reply(answer[offset:offset + 2000])
                except httpx.HTTPStatusError as exc:
                    status = exc.response.status_code
                    logging.warning("Model API returned HTTP %s", status)
                    hint = {401: "Проверь API_KEY.", 402: "Проверь баланс TokenWave.", 403: "Проверь доступ ключа к модели.", 404: "Проверь BASE_URL и MODEL_ID.", 429: "Лимит запросов. Попробуй позже."}.get(status, "Проверь доступность модели и размер контекста.")
                    await message.answer(f"Ошибка API ({status}). {hint}")
                except httpx.RequestError:
                    await message.answer("Не удалось дождаться ответа API. Попробуй позже.")
                except json.JSONDecodeError:
                    await message.answer("API вернул некорректный JSON.")
                except ValueError as exc:
                    await message.answer(str(exc))
                except Exception:
                    logging.error("Failed to process message", exc_info=False)
                    await message.answer("Не удалось обработать сообщение. Проверь настройки и попробуй ещё раз.")

        try:
            await bot.delete_webhook(drop_pending_updates=False)
            await dp.start_polling(bot)
        finally:
            memory.close()
            await bot.session.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(main())
