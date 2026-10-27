"""ИИ-агент на нескольких Telegram-аккаунтах: отвечает клиентам в личке и передаёт их на основной аккаунт."""
import asyncio
import logging
import os
import random
import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from dotenv import load_dotenv
from openai import AsyncOpenAI
from telethon import TelegramClient, events
from telethon.tl.types import User

BASE = Path(__file__).parent
load_dotenv(BASE / ".env")
CFG = yaml.safe_load((BASE / "config.yaml").read_text(encoding="utf-8"))
B = CFG["behavior"]
TZ = ZoneInfo(B.get("timezone", "Europe/Moscow"))
TELEGRAM_SERVICE_ID = 777000  # служебный аккаунт Telegram (коды входа) — никогда не трогаем

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
log = logging.getLogger("agent")

llm = AsyncOpenAI(base_url=CFG["llm"]["base_url"], api_key=os.environ["LLM_API_KEY"])

HANDOFF_RE = re.compile(r"<<\s*HANDOFF\s*:(.*?)>>", re.S | re.I)
THINK_RE = re.compile(r"<think>.*?</think>", re.S)
WEEKDAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]

# Статус чата: active — отвечает ИИ, paused — вы взяли чат на себя, handed_off — клиент передан
db = sqlite3.connect(BASE / "state.db")
db.execute("CREATE TABLE IF NOT EXISTS chats (account TEXT, chat_id INTEGER, status TEXT, "
           "PRIMARY KEY (account, chat_id))")


def get_status(account: str, chat_id: int) -> str:
    row = db.execute("SELECT status FROM chats WHERE account=? AND chat_id=?", (account, chat_id)).fetchone()
    return row[0] if row else "active"


def set_status(account: str, chat_id: int, status: str) -> None:
    db.execute("INSERT OR REPLACE INTO chats VALUES (?, ?, ?)", (account, chat_id, status))
    db.commit()


def build_system_prompt(acc: dict) -> str:
    text = (BASE / acc.get("persona_file", CFG["persona_file"])).read_text(encoding="utf-8")
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S).strip()  # комментарии для вас, не для модели
    text = text.replace("{NAME}", acc.get("persona_name", "")).replace("{MAIN}", CFG["main_account"]["username"])
    now = datetime.now(TZ)
    return text + f"\n\nСейчас: {WEEKDAYS[now.weekday()]}, {now:%d.%m.%Y}, {now:%H:%M}."


def describe(msg) -> str:
    """Текст сообщения для нейросети; медиа заменяем пометками."""
    parts = []
    if msg.voice:
        parts.append("[голосовое сообщение]")
    elif msg.video_note:
        parts.append("[видеокружок]")
    elif msg.sticker:
        parts.append("[стикер]")
    elif msg.photo:
        parts.append("[фото]")
    elif msg.video:
        parts.append("[видео]")
    elif msg.document:
        parts.append("[файл]")
    if msg.message:
        parts.append(msg.message)
    return " ".join(parts)


async def load_history(client: TelegramClient, chat_id: int) -> list[dict]:
    """История берётся прямо из Telegram, поэтому ваши ручные сообщения тоже попадают в контекст."""
    msgs = await client.get_messages(chat_id, limit=B["history_limit"])
    history: list[dict] = []
    for m in reversed(msgs):
        text = describe(m)
        if not text:
            continue
        role = "assistant" if m.out else "user"
        if history and history[-1]["role"] == role:
            history[-1]["content"] += "\n" + text
        else:
            history.append({"role": role, "content": text})
    while history and history[0]["role"] == "assistant":
        history.pop(0)
    return history


async def generate(system: str, history: list[dict]) -> str | None:
    for attempt in range(3):
        try:
            r = await llm.chat.completions.create(
                model=CFG["llm"]["model"],
                temperature=CFG["llm"].get("temperature", 0.8),
                max_tokens=CFG["llm"].get("max_tokens", 600),
                messages=[{"role": "system", "content": system}, *history],
            )
            return THINK_RE.sub("", r.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning("Ошибка нейросети (попытка %d): %s", attempt + 1, e)
            await asyncio.sleep(3 * 2 ** attempt)
    return None


def split_messages(text: str) -> list[str]:
    """Пустая строка в ответе = отдельное сообщение, как пишут живые люди."""
    parts = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if len(parts) > 4:
        parts = parts[:3] + ["\n".join(parts[3:])]
    return parts


async def wait_working_hours() -> None:
    start, end = B.get("working_hours", [0, 24])
    now = datetime.now(TZ)
    if start <= now.hour < end:
        return
    target = now.replace(hour=start, minute=random.randint(0, 40), second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    log.info("Нерабочее время, ответ отложен до %s", target)
    await asyncio.sleep((target - now).total_seconds())


class Agent:
    def __init__(self, acc: dict):
        self.acc = acc
        self.name = acc["session"]
        self.log = logging.getLogger(self.name)
        self.client = TelegramClient(str(BASE / "sessions" / self.name), CFG["api_id"], CFG["api_hash"],
                                     proxy=acc.get("proxy"))
        self.version: dict[int, int] = {}       # счётчик входящих по чату — для склейки серии сообщений
        self.locks: dict[int, asyncio.Lock] = {}
        self.sent_ids: set[int] = set()         # сообщения, отправленные ИИ (чтобы отличать от ручных)
        self.main = None

    async def run(self) -> None:
        await self.client.connect()
        if not await self.client.is_user_authorized():
            self.log.error("Аккаунт не авторизован. Выполните: python login.py %s", self.name)
            return
        me = await self.client.get_me()
        self.main = await self.client.get_entity(CFG["main_account"]["username"])
        self.client.add_event_handler(self.on_incoming, events.NewMessage(incoming=True, func=lambda e: e.is_private))
        self.client.add_event_handler(self.on_outgoing, events.NewMessage(outgoing=True, func=lambda e: e.is_private))
        self.log.info("Запущен как %s (@%s)", me.first_name, me.username)
        await self.client.run_until_disconnected()

    async def on_outgoing(self, event) -> None:
        """Команды в чате с клиентом (пишете с рабочего аккаунта): /ai off, /ai on. Ручное сообщение = пауза."""
        await asyncio.sleep(1)
        if event.id in self.sent_ids:
            return
        chat_id = event.chat_id
        cmd = (event.raw_text or "").strip().lower()
        if cmd in ("/ai off", "/ai on"):
            set_status(self.name, chat_id, "paused" if cmd == "/ai off" else "active")
            await event.delete()
            self.log.info("Чат %s: %s", chat_id, cmd)
        elif B.get("pause_on_manual", True) and get_status(self.name, chat_id) == "active":
            set_status(self.name, chat_id, "paused")
            self.log.info("Чат %s: вы ответили вручную — ИИ на паузе (/ai on чтобы вернуть)", chat_id)

    async def on_incoming(self, event) -> None:
        sender = await event.get_sender()
        if (not isinstance(sender, User) or sender.bot or sender.is_self
                or sender.id in (TELEGRAM_SERVICE_ID, self.main.id) or sender.id in B.get("ignore_ids", [])):
            return
        if sender.contact and not B.get("reply_to_contacts", False):
            return
        chat_id = event.chat_id
        if get_status(self.name, chat_id) != "active":
            return
        v = self.version.get(chat_id, 0) + 1
        self.version[chat_id] = v
        asyncio.create_task(self.handle(chat_id, v, event.message))

    async def handle(self, chat_id: int, v: int, last_msg) -> None:
        await asyncio.sleep(B["debounce_seconds"])
        if self.version.get(chat_id) != v:
            return  # клиент дописал ещё — ответит более свежая задача
        async with self.locks.setdefault(chat_id, asyncio.Lock()):
            if self.version.get(chat_id) != v:
                return
            try:
                await self.reply(chat_id, last_msg)
            except Exception:
                self.log.exception("Ошибка в чате %s", chat_id)

    async def reply(self, chat_id: int, last_msg) -> None:
        await wait_working_hours()
        await asyncio.sleep(random.uniform(*B["read_delay"]))
        await self.client.send_read_acknowledge(chat_id)
        await asyncio.sleep(random.uniform(2, 6))  # "думает"
        if get_status(self.name, chat_id) != "active":
            return

        history = await load_history(self.client, chat_id)
        answer = await generate(build_system_prompt(self.acc), history)
        if not answer:
            return
        match = HANDOFF_RE.search(answer)
        answer = HANDOFF_RE.sub("", answer).strip()

        for part in split_messages(answer):
            async with self.client.action(chat_id, "typing"):
                await asyncio.sleep(min(max(len(part) / B["typing_cps"], 1.5), 20))
            sent = await self.client.send_message(chat_id, part)
            self.sent_ids.add(sent.id)
            await asyncio.sleep(random.uniform(0.5, 2))

        if match:
            await self.handoff(chat_id, match.group(1).strip(), last_msg)

    async def handoff(self, chat_id: int, summary: str, last_msg) -> None:
        set_status(self.name, chat_id, "handed_off")
        user = await self.client.get_entity(chat_id)
        who = f"@{user.username}" if user.username else f"{user.first_name or ''} {user.last_name or ''}".strip()
        await self.client.send_message(
            self.main, f"🔥 Клиент передан с аккаунта {self.name}\nКто: {who} (id {user.id})\n\n{summary}")
        await self.client.forward_messages(self.main, last_msg)  # по пересланному можно открыть профиль
        self.log.info("Чат %s передан на основной аккаунт", chat_id)


async def main() -> None:
    await asyncio.gather(*(Agent(acc).run() for acc in CFG["accounts"]))


if __name__ == "__main__":
    asyncio.run(main())
