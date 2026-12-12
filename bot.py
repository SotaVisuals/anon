import asyncio
import logging
import os
import re
from collections import deque
from typing import Optional

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

# ============ НАСТРОЙКИ ============
# Берем токен из переменной окружения API_TOKEN
BOT_TOKEN = os.getenv("API_TOKEN", "").strip()

# Проверка, что токен вообще есть и он валидный
if not BOT_TOKEN:
    raise SystemExit(
        "❌ ОШИБКА: Переменная окружения API_TOKEN не задана или пуста.\n"
        "Добавь её в настройках хостинга."
    )

_TOKEN_RE = re.compile(r"^\d{6,}:[A-Za-z0-9_-]{35}$")
if not _TOKEN_RE.match(BOT_TOKEN):
    raise SystemExit(
        f"❌ ОШИБКА: Неверный формат токена в API_TOKEN.\n"
        f"Текущее значение: {BOT_TOKEN[:10]}... (длина {len(BOT_TOKEN)})\n"
        "Ожидается что-то вроде: 1234567890:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"
    )

# ===================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("anon_chat")

# ============ IN-MEMORY STORAGE ============
waiting_users: deque[int] = deque()   # очередь ожидающих собеседника
pairs: dict[int, int] = {}            # user_id -> partner_id

# ============ BOT / DISPATCHER ============
bot = Bot(
    token=BOT_TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML),
)
dp = Dispatcher()
router = Router()
dp.include_router(router)

# ============ КЛАВИАТУРА ============
main_kb = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="🔍 Найти собеседника")],
        [KeyboardButton(text="❌ Остановить чат")],
    ],
    resize_keyboard=True,
)

# ============ ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ============

def add_to_queue(user_id: int) -> None:
    if user_id not in waiting_users and user_id not in pairs:
        waiting_users.append(user_id)


def remove_from_all(user_id: int) -> Optional[int]:
    """Убирает пользователя из очереди и пар.
    Возвращает id его собеседника (если был)."""
    if user_id in waiting_users:
        waiting_users.remove(user_id)

    partner = pairs.pop(user_id, None)
    if partner is not None:
        pairs.pop(partner, None)
    return partner


async def try_pair(user_id: int) -> Optional[int]:
    """Пытается найти собеседника. Возвращает id партнёра или None."""
    # страховка: если он уже был в очереди — убираем
    if user_id in waiting_users:
        waiting_users.remove(user_id)

    while waiting_users:
        candidate = waiting_users.popleft()
        if candidate == user_id:
            continue
        if candidate in pairs:
            continue  # уже занят

        pairs[user_id] = candidate
        pairs[candidate] = user_id
        return candidate

    return None


async def safe_send(chat_id: int, text: str, with_kb: bool = True) -> bool:
    """Отправка с защитой от блокировки бота. Возвращает успех."""
    try:
        await bot.send_message(
            chat_id,
            text,
            reply_markup=main_kb if with_kb else None,
        )
        return True
    except TelegramBadRequest as e:
        log.warning("send to %s failed: %s", chat_id, e.message)
        return False

# ============ HANDLERS ============

@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    user_id = message.from_user.id

    # если пользователь уже был в чате — уведомим партнёра
    partner = remove_from_all(user_id)
    if partner is not None:
        await safe_send(
            partner,
            "⚠️ Собеседник вышел из чата. Нажми 🔍 чтобы найти нового.",
        )

    await message.answer(
        "👋 Привет! Это <b>анонимный чат</b>.\n\n"
        "• 🔍 <b>Найти собеседника</b> — начать поиск\n"
        "• ❌ <b>Остановить чат</b> — завершить текущий диалог\n\n"
        "Всё, что ты отправляешь (текст, фото, стикеры, видео, голосовые и т.д.), "
        "автоматически пересылается собеседнику <b>без твоего имени</b>.",
        reply_markup=main_kb,
    )


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(
        "ℹ️ <b>Команды:</b>\n"
        "/start — главное меню\n"
        "/search — найти собеседника\n"
        "/stop — остановить чат\n"
        "/help — эта справка\n\n"
        "Можно также пользоваться кнопками снизу 👇",
        reply_markup=main_kb,
    )


@router.message(Command("search"))
@router.message(F.text == "🔍 Найти собеседника")
async def cmd_search(message: Message) -> None:
    user_id = message.from_user.id

    if user_id in pairs:
        await message.answer(
            "❗ Ты уже в чате. Напиши /stop чтобы выйти.",
            reply_markup=main_kb,
        )
        return

    if user_id in waiting_users:
        await message.answer("🔎 Ты уже в поиске. Подожди немного...")
        return

    partner = await try_pair(user_id)

    if partner is None:
        add_to_queue(user_id)
        await message.answer(
            "🔎 Ищу собеседника...\n"
            "Как только кто-то найдётся — я пришлю уведомление."
        )
        return

    # сообщаем собеседнику
    ok = await safe_send(
        partner,
        "✅ <b>Собеседник найден!</b>\n"
        "Можешь начинать общение. Для завершения — /stop.",
    )
    if not ok:
        # партнёр заблокировал бота — откатываем пару и пробуем ещё раз
        remove_from_all(user_id)
        add_to_queue(user_id)
        await message.answer(
            "⚠️ Собеседник оказался недоступен. Продолжаю поиск, попробуй ещё раз чуть позже."
        )
        return

    await message.answer(
        "✅ <b>Собеседник найден!</b>\n"
        "Можешь начинать общение. Для завершения — /stop.",
        reply_markup=main_kb,
    )


@router.message(Command("stop"))
@router.message(F.text == "❌ Остановить чат")
async def cmd_stop(message: Message) -> None:
    user_id = message.from_user.id
    was_waiting = user_id in waiting_users
    partner = remove_from_all(user_id)

    if partner is None and not was_waiting:
        await message.answer("Ты сейчас не в чате.", reply_markup=main_kb)
        return

    if was_waiting and partner is None:
        await message.answer("🛑 Поиск отменён.", reply_markup=main_kb)
        return

    await message.answer("🛑 Чат завершён.", reply_markup=main_kb)
    if partner is not None:
        await safe_send(
            partner,
            "⚠️ Собеседник завершил чат. Нажми 🔍 чтобы найти нового.",
        )


# ВАЖНО: этот хендлер должен идти ПОСЛЕДНИМ — он ловит всё остальное
@router.message()
async def relay_message(message: Message) -> None:
    user_id = message.from_user.id
    partner = pairs.get(user_id)

    if partner is None:
        await message.answer(
            "Ты сейчас не в чате.\n"
            "Нажми 🔍 <b>Найти собеседника</b> чтобы начать.",
            reply_markup=main_kb,
        )
        return

    try:
        await bot.copy_message(
            chat_id=partner,
            from_chat_id=message.chat.id,
            message_id=message.message_id,
        )
    except TelegramBadRequest as e:
        log.warning("copy_message failed %s -> %s: %s", user_id, partner, e.message)
        # Скорее всего партнёр заблокировал бота — рвём связь
        remove_from_all(user_id)
        await message.answer(
            "⚠️ Не удалось доставить сообщение — собеседник, вероятно, "
            "заблокировал бота. Чат завершён.",
            reply_markup=main_kb,
        )
        await safe_send(
            partner,
            "⚠️ Чат завершён из-за технической ошибки. Нажми 🔍 чтобы начать заново.",
        )

# ============ ЗАПУСК ============

async def main() -> None:
    log.info("Запуск бота...")
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        log.info("Бот остановлен.")
