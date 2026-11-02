"""Telegram-бот: вход в приложение и уведомления."""
import logging

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, MenuButtonWebApp,
                           Message, WebAppInfo)

from . import db, services
from .config import BOT_TOKEN, UPLOADS, WEBAPP_OPEN_URL, WEBAPP_URL

log = logging.getLogger("bot")
bot = Bot(BOT_TOKEN)
dp = Dispatcher()


def app_keyboard() -> InlineKeyboardMarkup:
    name = db.get_setting("app_name")
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=f"🚀 Открыть {name}", web_app=WebAppInfo(url=WEBAPP_OPEN_URL))]])


def consent_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📄 Пользовательское соглашение", url=f"{WEBAPP_URL}/terms")],
        [InlineKeyboardButton(text="🔒 Политика конфиденциальности", url=f"{WEBAPP_URL}/privacy")],
        [InlineKeyboardButton(text="✅ Принимаю", callback_data="accept_terms")],
    ])


async def ask_consent(m: Message) -> None:
    await m.answer(
        f"Добро пожаловать в {db.get_setting('app_name')}!\n\n"
        "Перед началом работы ознакомьтесь с пользовательским соглашением и политикой конфиденциальности.\n\n"
        "Нажимая «Принимаю», вы подтверждаете, что вам исполнилось 18 лет, и соглашаетесь с условиями "
        "сервиса и обработкой персональных данных.",
        reply_markup=consent_keyboard())


@dp.callback_query(F.data == "accept_terms")
async def on_accept(c: CallbackQuery) -> None:
    services.ensure_user({"id": c.from_user.id, "username": c.from_user.username, "first_name": c.from_user.first_name})
    services.accept_terms(c.from_user.id)
    await c.answer("Спасибо! Условия приняты")
    await c.message.edit_reply_markup(reply_markup=None)
    await send_welcome(c.message)


@dp.message(CommandStart())
async def on_start(m: Message) -> None:
    u = m.from_user
    user = services.ensure_user({"id": u.id, "username": u.username, "first_name": u.first_name})
    if not services.has_consent(user):
        await ask_consent(m)
        return
    await send_welcome(m)


async def send_welcome(m: Message) -> None:
    text = db.get_setting("welcome_text")
    logo = db.get_setting("logo")
    if logo and (UPLOADS / logo.rsplit("/", 1)[-1]).exists():
        await m.answer_photo(FSInputFile(UPLOADS / logo.rsplit("/", 1)[-1]), caption=text[:1024],
                             reply_markup=app_keyboard())
    else:
        await m.answer(text, reply_markup=app_keyboard())


@dp.message(Command("link"))
async def on_link(m: Message) -> None:
    """В группе: карточки клиентов владельца будут приходить сюда."""
    if m.chat.type == "private":
        await m.answer("Добавьте меня в группу и отправьте там /link — карточки клиентов будут приходить в группу.")
        return
    user = services.get_user(m.from_user.id)
    if not user:
        await m.answer("Сначала откройте меня в личке и нажмите /start.")
        return
    db.ex("UPDATE users SET report_chat_id=? WHERE id=?", m.chat.id, user["id"])
    await m.answer("✅ Готово: карточки клиентов будут приходить в эту группу. Отключить — /unlink")


@dp.message(Command("unlink"))
async def on_unlink(m: Message) -> None:
    db.ex("UPDATE users SET report_chat_id=0 WHERE id=?", m.from_user.id)
    await m.answer("Карточки снова будут приходить в личку от бота.")


@dp.message(F.chat.type == "private")
async def on_other(m: Message) -> None:
    user = services.get_user(m.from_user.id)
    if not user or not services.has_consent(user):
        await ask_consent(m)
        return
    await m.answer("Всё управление — в приложении 👇", reply_markup=app_keyboard())


async def notify(user_id: int, text: str) -> None:
    try:
        await bot.send_message(user_id, text)
    except Exception as e:
        log.warning("Не удалось отправить уведомление %s: %s", user_id, e)


async def setup() -> None:
    await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(
        text=db.get_setting("app_name")[:16] or "Открыть", web_app=WebAppInfo(url=WEBAPP_OPEN_URL)))


async def apply_profile() -> None:
    """Имя и описания бота из админки. Аватарку бота меняют только в @BotFather → /setuserpic."""
    s = db.all_settings()
    await bot.set_my_name(name=s["bot_name"][:64])
    await bot.set_my_short_description(short_description=s["bot_short_description"][:120])
    await bot.set_my_description(description=s["bot_description"][:512])
    await setup()
