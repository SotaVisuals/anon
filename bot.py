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

# Берем ID админа из переменной окружения ADMIN_ID
try:
    ADMIN_ID = int(os.getenv("ADMIN_ID", "0").strip())
except ValueError:
    ADMIN_ID = 0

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
def get_main_kb(user_id: int) -> ReplyKeyboardMarkup:
    kb = [
        [KeyboardButton(text="🔍 Найти собеседника")],
        [KeyboardButton(text="❌ Остановить чат")],
    ]
    
    # Если это админ — добавляем ему секретную кнопку
    if ADMIN_ID != 0 and user_id == ADMIN_ID:
        kb.append([KeyboardButton(text="🕵️ Инфо о собеседнике")])
        
    return ReplyKeyboardMarkup(
        keyboard=kb,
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
            reply_markup=get_main_kb(chat_id) if with_kb else None,
        )
        return True
    except TelegramBadRequest as e:
        log.warning("send to %s failed: %s", chat_id, e.message)
        return False

# ============ HANDLERS ============

@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    user_id = message.from_user.id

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
        reply_markup=get_main_kb(user_id),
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
        reply_markup=get_main_kb(message.from_user.id),
    )


@router.message(Command("search"))
@router.message(F.text == "🔍 Найти собеседника")
async def cmd_search(message: Message) -> None:
    user_id = message.from_user.id

    if user_id in pairs:
        await message.answer(
            "❗ Ты уже в чате. Напиши /stop чтобы выйти.",
            reply_markup=get_main_kb(user_id),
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

    ok = await safe_send(
        partner,
        "✅ <b>Собеседник найден!</b>\n"
        "Можешь начинать общение. Для завершения — /stop.",
    )
    if not ok:
        remove_from_all(user_id)
        add_to_queue(user_id)
        await message.answer(
            "⚠️ Собеседник оказался недоступен. Продолжаю поиск, попробуй ещё раз чуть позже."
        )
        return

    await message.answer(
        "✅ <b>Собеседник найден!</b>\n"
        "Можешь начинать общение. Для завершения — /stop.",
        reply_markup=get_main_kb(user_id),
    )


@router.message(Command("stop"))
@router.message(F.text == "❌ Остановить чат")
async def cmd_stop(message: Message) -> None:
    user_id = message.from_user.id
    was_waiting = user_id in waiting_users
    partner = remove_from_all(user_id)

    if partner is None and not was_waiting:
        await message.answer("Ты сейчас не в чате.", reply_markup=get_main_kb(user_id))
        return

    if was_waiting and partner is None:
        await message.answer("🛑 Поиск отменён.", reply_markup=get_main_kb(user_id))
        return

    await message.answer("🛑 Чат завершён.", reply_markup=get_main_kb(user_id))
    if partner is not None:
        await safe_send(
            partner,
            "⚠️ Собеседник завершил чат. Нажми 🔍 чтобы найти нового.",
        )

# ============ АДМИН-ПАНЕЛЬ ============

@router.message(Command("who"))
@router.message(F.text == "🕵️ Инфо о собеседнике")
async def cmd_who(message: Message) -> None:
    """Показывает инфу о собеседнике текущего пользователя (для админа)."""
    if message.from_user.id != ADMIN_ID:
        return # Игнорируем, если пишет не админ
        
    partner_id = pairs.get(message.from_user.id)
    
    if not partner_id:
        await message.answer("Вы сейчас не в чате.", reply_markup=get_main_kb(message.from_user.id))
        return
        
    try:
        partner_chat = await bot.get_chat(partner_id)
        username = f"@{partner_chat.username}" if partner_chat.username else "нет"
        await message.answer(
            f"🕵️ <b>Информация о собеседнике:</b>\n"
            f"🆔 ID: <code>{partner_id}</code>\n"
            f"👤 Юзернейм: {username}\n"
            f"📛 Имя: {partner_chat.full_name}",
            reply_markup=get_main_kb(message.from_user.id)
        )
    except Exception as e:
        await message.answer(f"Ошибка получения данных: {e}")


@router.message(Command("info"))
async def cmd_info(message: Message) -> None:
    """Позволяет админу узнать, с кем общается конкретный пользователь: /info 12345678"""
    if message.from_user.id != ADMIN_ID:
        return
        
    args = message.text.split()
    target_id = message.from_user.id
    
    if len(args) > 1:
        try:
            target_id = int(args[1])
        except ValueError:
            await message.answer("❌ Неверный формат ID. Пример: <code>/info 123456789</code>")
            return
            
    partner_id = pairs.get(target_id)
    
    if not partner_id:
        if target_id in waiting_users:
            await message.answer(f"Пользователь <code>{target_id}</code> сейчас в поиске.")
        else:
            await message.answer(f"Пользователь <code>{target_id}</code> сейчас не в чате.")
        return
        
    try:
        user_chat = await bot.get_chat(target_id)
        partner_chat = await bot.get_chat(partner_id)
        
        u_name = f"@{user_chat.username}" if user_chat.username else "нет"
        p_name = f"@{partner_chat.username}" if partner_chat.username else "нет"
        
        await message.answer(
            f"👤 Пользователь <code>{target_id}</code> ({u_name}) общается с:\n"
            f"👥 <code>{partner_id}</code> ({p_name})"
        )
    except Exception as e:
        await message.answer(f"Ошибка при получении данных: {e}")


@router.message(Command("pairs"))
async def cmd_pairs(message: Message) -> None:
    """Выводит список всех активных пар (для админа)."""
    if message.from_user.id != ADMIN_ID:
        return
        
    if not pairs:
        await message.answer("Сейчас нет активных пар.")
        return
        
    text = "👥 <b>Активные пары:</b>\n\n"
    seen = set()
    for u1, u2 in pairs.items():
        if u1 in seen:
            continue
        seen.add(u1)
        seen.add(u2)
        text += f"<code>{u1}</code> ↔️ <code>{u2}</code>\n"
        
    await message.answer(text)


# ============ ОБЫЧНЫЕ СООБЩЕНИЯ ============
# ВАЖНО: этот хендлер должен идти ПОСЛЕДНИМ — он ловит всё остальное
@router.message()
async def relay_message(message: Message) -> None:
    user_id = message.from_user.id
    partner = pairs.get(user_id)

    if partner is None:
        await message.answer(
            "Ты сейчас не в чате.\n"
            "Нажми 🔍 <b>Найти собеседника</b> чтобы начать.",
            reply_markup=get_main_kb(user_id),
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
        remove_from_all(user_id)
        await message.answer(
            "⚠️ Не удалось доставить сообщение — собеседник, вероятно, "
            "заблокировал бота. Чат завершён.",
            reply_markup=get_main_kb(user_id),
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
