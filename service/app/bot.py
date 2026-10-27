"""Telegram-бот: вход в приложение и уведомления."""
import logging

from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import (FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, MenuButtonWebApp, Message,
                           WebAppInfo)

from . import db, services
from .config import BOT_TOKEN, UPLOADS, WEBAPP_URL

log = logging.getLogger("bot")
bot = Bot(BOT_TOKEN)
dp = Dispatcher()


def app_keyboard() -> InlineKeyboardMarkup:
    name = db.get_setting("app_name")
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=f"🚀 Открыть {name}", web_app=WebAppInfo(url=WEBAPP_URL))]])


@dp.message(CommandStart())
async def on_start(m: Message) -> None:
    u = m.from_user
    services.ensure_user({"id": u.id, "username": u.username, "first_name": u.first_name})
    text = db.get_setting("welcome_text")
    logo = db.get_setting("logo")
    if logo and (UPLOADS / logo.rsplit("/", 1)[-1]).exists():
        await m.answer_photo(FSInputFile(UPLOADS / logo.rsplit("/", 1)[-1]), caption=text[:1024],
                             reply_markup=app_keyboard())
    else:
        await m.answer(text, reply_markup=app_keyboard())


@dp.message()
async def on_other(m: Message) -> None:
    await m.answer("Всё управление — в приложении 👇", reply_markup=app_keyboard())


async def notify(user_id: int, text: str) -> None:
    try:
        await bot.send_message(user_id, text)
    except Exception as e:
        log.warning("Не удалось отправить уведомление %s: %s", user_id, e)


async def setup() -> None:
    await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(
        text=db.get_setting("app_name")[:16] or "Открыть", web_app=WebAppInfo(url=WEBAPP_URL)))


async def apply_profile() -> None:
    """Имя и описания бота из админки. Аватарку бота меняют только в @BotFather → /setuserpic."""
    s = db.all_settings()
    await bot.set_my_name(name=s["bot_name"][:64])
    await bot.set_my_short_description(short_description=s["bot_short_description"][:120])
    await bot.set_my_description(description=s["bot_description"][:512])
    await setup()
