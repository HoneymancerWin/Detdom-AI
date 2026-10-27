"""Подключение Telegram-аккаунта пользователя: по номеру и коду или по QR-коду."""
import asyncio
import re
import time

from telethon import errors

from . import db, services
from .runner import PERSONA_TEMPLATE, make_client, manager
from .security import encrypt

FLOW_TTL = 900


class LoginError(Exception):
    pass


def humanize(e: Exception) -> str:
    if isinstance(e, LoginError):
        return str(e)
    if isinstance(e, errors.FloodWaitError):
        return f"Слишком много попыток, подождите {e.seconds} сек."
    messages = {
        errors.PhoneNumberInvalidError: "Неверный номер телефона",
        errors.PhoneCodeInvalidError: "Неверный код",
        errors.PhoneCodeExpiredError: "Код истёк — запросите новый",
        errors.PasswordHashInvalidError: "Неверный пароль двухэтапной проверки",
        errors.PhoneNumberBannedError: "Этот номер заблокирован в Telegram",
    }
    for cls, text in messages.items():
        if isinstance(e, cls):
            return text
    return f"Ошибка Telegram: {e}"


class Flow:
    def __init__(self):
        self.client = make_client("", None)
        self.created = time.time()
        self.phone = self.code_hash = self.qr = self.task = None
        self.state = "new"   # waiting / password / done / expired / error
        self.error = ""


flows: dict[int, Flow] = {}


async def cancel(user_id: int) -> None:
    flow = flows.pop(user_id, None)
    if flow:
        if flow.task:
            flow.task.cancel()
        try:
            await flow.client.disconnect()
        except Exception:
            pass


async def _new_flow(user_id: int) -> Flow:
    for uid in [u for u, f in flows.items() if time.time() - f.created > FLOW_TTL]:
        await cancel(uid)
    await cancel(user_id)
    flow = Flow()
    await flow.client.connect()
    flows[user_id] = flow
    return flow


def _get(user_id: int) -> Flow:
    flow = flows.get(user_id)
    if not flow:
        raise LoginError("Время входа истекло, начните заново")
    return flow


async def start_phone(user_id: int, phone: str) -> None:
    phone = re.sub(r"[^\d+]", "", phone)
    flow = await _new_flow(user_id)
    try:
        sent = await flow.client.send_code_request(phone)
    except Exception as e:
        await cancel(user_id)
        raise LoginError(humanize(e)) from e
    flow.phone, flow.code_hash = phone, sent.phone_code_hash


async def submit_code(user_id: int, code: str) -> dict:
    flow = _get(user_id)
    try:
        await flow.client.sign_in(flow.phone, re.sub(r"\D", "", code), phone_code_hash=flow.code_hash)
    except errors.SessionPasswordNeededError:
        return {"need_password": True}
    except Exception as e:
        raise LoginError(humanize(e)) from e
    return await _finish(user_id, flow)


async def submit_password(user_id: int, password: str) -> dict:
    flow = _get(user_id)
    try:
        await flow.client.sign_in(password=password)
    except Exception as e:
        raise LoginError(humanize(e)) from e
    if flow.qr:
        flow.state = "done"
    return await _finish(user_id, flow)


async def start_qr(user_id: int) -> str:
    flow = await _new_flow(user_id)
    flow.qr = await flow.client.qr_login()
    flow.state = "waiting"
    flow.task = asyncio.create_task(_wait_qr(user_id, flow))
    return flow.qr.url


async def _wait_qr(user_id: int, flow: Flow) -> None:
    try:
        for _ in range(5):
            try:
                await flow.qr.wait()
                break
            except asyncio.TimeoutError:
                await flow.qr.recreate()
        else:
            flow.state = "expired"
            return
        await _finish(user_id, flow, keep_flow=True)
        flow.state = "done"
    except errors.SessionPasswordNeededError:
        flow.state = "password"
    except Exception as e:
        flow.state, flow.error = "error", humanize(e)


def qr_status(user_id: int) -> dict:
    flow = flows.get(user_id)
    if not flow or not flow.qr:
        return {"state": "none"}
    result = {"state": flow.state, "url": flow.qr.url, "error": flow.error}
    if flow.state in ("done", "expired", "error"):
        flows.pop(user_id, None)
    return result


async def _finish(user_id: int, flow: Flow, keep_flow: bool = False) -> dict:
    me = await flow.client.get_me()
    user = services.get_user(user_id)
    existing = db.q1("SELECT * FROM accounts WHERE tg_id=?", me.id)
    try:
        if existing and existing["user_id"] != user_id:
            raise LoginError("Этот аккаунт уже подключён другим пользователем")
        if not (existing and existing["session"]) and services.used_accounts(user_id) >= services.max_accounts(user):
            raise LoginError("Все слоты заняты — докупите аккаунт в разделе «Тариф»")
        if not existing and not services.is_admin(user_id) and services.server_full():
            raise LoginError("Сейчас нет свободных мест на сервере. Попробуйте позже или напишите в поддержку")
    except LoginError:
        await flow.client.log_out()
        if not keep_flow:
            flows.pop(user_id, None)
        raise
    session = encrypt(flow.client.session.save())
    await flow.client.disconnect()
    if not keep_flow:
        flows.pop(user_id, None)
    title = me.first_name or ""
    if me.username:
        title += f" (@{me.username})"
    if existing:
        db.ex("UPDATE accounts SET session=?, title=?, status='' WHERE id=?", session, title, existing["id"])
        account_id = existing["id"]
    else:
        account_id = db.ex("INSERT INTO accounts(user_id, tg_id, title, session, persona, persona_name, created_at) "
                           "VALUES (?, ?, ?, ?, ?, ?, ?)", user_id, me.id, title, session, PERSONA_TEMPLATE,
                           me.first_name or "", services.now()).lastrowid
    manager.kick()
    return {"ok": True, "account_id": account_id}
