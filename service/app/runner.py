"""Подключённые аккаунты пользователей: нейросеть отвечает клиентам и передаёт их владельцу."""
import asyncio
import json
import logging
import random
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.tl.types import User

from . import db, media, reports, services
from .bot import notify
from .config import API_HASH, API_ID, LLM_REASONING_EFFORT, STT_MAX_SECONDS, STT_MODEL
from .llm import generate, transcribe
from .security import decrypt

log = logging.getLogger("runner")

TELEGRAM_SERVICE_ID = 777000  # служебный аккаунт Telegram (коды входа) — никогда не трогаем
HANDOFF_RE = re.compile(r"<<\s*HANDOFF\s*:(.*?)>>", re.S | re.I)
WEEKDAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
PERSONA_TEMPLATE = (Path(__file__).parent / "persona_template.md").read_text(encoding="utf-8")
DEFAULT_ACCOUNT_SETTINGS = {"working_hours": [9, 23], "timezone": "Europe/Moscow",
                            "reply_to_contacts": False, "pause_on_manual": True,
                            "reply_delay": [0, 0], "max_reply_chars": 0,
                            "reply_unread": True, "unread_hours": 48, "manual_pause_minutes": 30,
                            "stop_word": "мол", "start_word": "ббб", "followup_hours": 0, "followup_window": [10, 22],
                            "media_channel": ""}
HISTORY_LIMIT = 20
TYPING_CPS = 7
RETRY_FAILED_AFTER = 600


def account_settings(acc: dict) -> dict:
    return {**DEFAULT_ACCOUNT_SETTINGS, **json.loads(acc["settings"] or "{}")}


def parse_proxy(url: str) -> dict | None:
    if not url:
        return None
    u = urlparse(url)
    if u.scheme not in ("socks5", "socks4", "http") or not u.hostname or not u.port:
        raise ValueError("Прокси указывается так: socks5://логин:пароль@хост:порт")
    return {"proxy_type": u.scheme, "addr": u.hostname, "port": u.port,
            "username": u.username, "password": u.password, "rdns": True}


def make_client(session: str, proxy: str | None) -> TelegramClient:
    return TelegramClient(StringSession(session), API_ID, API_HASH, proxy=parse_proxy(proxy or ""),
                          device_model="Kinderheim AI", system_version="1.0", app_version="1.0",
                          lang_code="ru", system_lang_code="ru")


def get_chat_status(account_id: int, chat_id: int) -> str:
    """active — отвечает; paused — вы писали сами, временная пауза; off — выключено /ai off; handed_off — передан."""
    row = db.q1("SELECT status, paused_until FROM chats WHERE account_id=? AND chat_id=?", account_id, chat_id)
    if not row:
        return "active"
    if row["status"] == "paused" and row["paused_until"] and services.now() >= row["paused_until"]:
        return "active"
    return row["status"]


def set_chat_status(account_id: int, chat_id: int, status: str, paused_until: int = 0) -> None:
    db.ex("INSERT OR REPLACE INTO chats(account_id, chat_id, status, paused_until) VALUES (?, ?, ?, ?)",
          account_id, chat_id, status, paused_until)


def build_system_prompt(acc: dict, tz: ZoneInfo) -> str:
    text = re.sub(r"<!--.*?-->", "", acc["persona"] or PERSONA_TEMPLATE, flags=re.S).strip()
    text = text.replace("{NAME}", acc["persona_name"] or "").replace("{MAIN}", acc["main_username"] or "менеджеру")
    now = datetime.now(tz)
    return text + f"\n\nСейчас: {WEEKDAYS[now.weekday()]}, {now:%d.%m.%Y}, {now:%H:%M}."


def describe(msg) -> str:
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


def is_voice_only(msg) -> bool:
    return bool((msg.voice or msg.video_note) and not (msg.message or "").strip())


def clean_answer(text: str, persona_name: str, max_chars: int) -> str:
    """Убирает «Имя:» и кавычки, которыми маленькие модели обрамляют реплику, и обрезает длинный ответ."""
    text = text.strip()
    if persona_name:
        text = re.sub(rf"^\s*{re.escape(persona_name)}\s*:\s*", "", text, flags=re.I)
    text = text.strip().strip('"«»').strip()
    if max_chars and len(text) > max_chars:
        kept = ""
        for sentence in re.split(r"(?<=[.!?…)])\s+|\n+", text):
            if kept and len(kept) + len(sentence) > max_chars:
                break
            kept = f"{kept} {sentence}".strip() if kept else sentence
        text = kept[:max_chars * 2]
    return text


def split_messages(text: str) -> list[str]:
    parts = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if len(parts) > 4:
        parts = parts[:3] + ["\n".join(parts[3:])]
    return parts


async def wait_working_hours(settings: dict, tz: ZoneInfo) -> None:
    start, end = settings["working_hours"]
    if (start, end) == (0, 24):
        return
    now = datetime.now(tz)
    inside = start <= now.hour < end if start < end else (now.hour >= start or now.hour < end)
    if inside:
        return
    target = now.replace(hour=start % 24, minute=random.randint(0, 40), second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    await asyncio.sleep((target - now).total_seconds())


class AccountRunner:
    def __init__(self, acc: dict):
        self.id = acc["id"]
        self.user_id = acc["user_id"]
        self.session = acc["session"]
        self.proxy = acc["proxy"]
        self.client = make_client(decrypt(acc["session"]), acc["proxy"])
        self.version: dict[int, int] = {}
        self.locks: dict[int, asyncio.Lock] = {}
        self.answered: dict[int, int] = {}      # до какого входящего сообщения уже ответили
        self.sent_ids: set[int] = set()
        self.main_ids: dict[str, int | None] = {}
        self.me = None
        self.followup_task: asyncio.Task | None = None
        self.channel_task: asyncio.Task | None = None

    def account(self) -> dict | None:
        return db.q1("SELECT * FROM accounts WHERE id=?", self.id)

    async def start(self) -> bool:
        await self.client.connect()
        if not await self.client.is_user_authorized():
            db.ex("UPDATE accounts SET session='', status=? WHERE id=?",
                  "Сеанс завершён — подключите аккаунт заново", self.id)
            await notify(self.user_id, "⚠️ Сеанс одного из ваших аккаунтов завершён. Подключите его заново в приложении.")
            await self.client.disconnect()
            return False
        self.me = await self.client.get_me()
        self.client.add_event_handler(self.on_incoming, events.NewMessage(incoming=True, func=lambda e: e.is_private))
        self.client.add_event_handler(self.on_outgoing, events.NewMessage(outgoing=True, func=lambda e: e.is_private))
        db.ex("UPDATE accounts SET status='' WHERE id=?", self.id)
        log.info("Аккаунт %s запущен (%s)", self.id, self.me.first_name)
        asyncio.create_task(self.answer_unread())
        self.followup_task = asyncio.create_task(self.followup_loop())
        self.channel_task = asyncio.create_task(self.channel_loop())
        return True

    async def stop(self) -> None:
        for task in (self.followup_task, self.channel_task):
            if task:
                task.cancel()
        await self.client.disconnect()

    async def main_id(self, username: str) -> int | None:
        if not username:
            return None
        if username not in self.main_ids:
            try:
                self.main_ids[username] = (await self.client.get_entity(username)).id
            except Exception:
                self.main_ids[username] = None
        return self.main_ids[username]

    async def on_outgoing(self, event) -> None:
        """/ai off, /ai on — в чате с клиентом. Ручное сообщение владельца ставит чат на паузу."""
        await asyncio.sleep(1)
        if event.id in self.sent_ids:
            return
        cmd = (event.raw_text or "").strip().lower()
        acc = self.account()
        settings = account_settings(acc) if acc else {}
        stop_word = settings.get("stop_word", "").strip().lower()
        start_word = settings.get("start_word", "").strip().lower()
        if stop_word and cmd == stop_word:  # стоп-слово отдельным сообщением: молча удаляем и выключаем ИИ в чате
            set_chat_status(self.id, event.chat_id, "off")
            await event.delete()
            log.info("Аккаунт %s, чат %s: стоп-слово — нейросеть замолчала", self.id, event.chat_id)
            return
        if start_word and cmd == start_word:  # старт-слово: молча удаляем и снова включаем ИИ в чате
            set_chat_status(self.id, event.chat_id, "active")
            await event.delete()
            log.info("Аккаунт %s, чат %s: старт-слово — нейросеть снова отвечает", self.id, event.chat_id)
            return
        if cmd in ("/ai off", "/ai on"):
            set_chat_status(self.id, event.chat_id, "off" if cmd == "/ai off" else "active")
            await event.delete()
            return
        if cmd == "/ai report":
            await event.delete()
            await self.send_report(event.chat_id)
            return
        if not acc or get_chat_status(self.id, event.chat_id) not in ("active", "paused"):
            return
        settings = account_settings(acc)
        if settings["pause_on_manual"]:  # каждое ваше сообщение продлевает паузу
            minutes = int(settings["manual_pause_minutes"] or 0)
            set_chat_status(self.id, event.chat_id, "paused", services.now() + minutes * 60 if minutes else 0)

    async def should_answer(self, acc: dict | None, sender, chat_id: int) -> bool:
        if not isinstance(sender, User) or sender.bot or sender.is_self or sender.id == TELEGRAM_SERVICE_ID:
            return False
        name = f"@{sender.username}" if sender.username else (sender.first_name or str(sender.id))
        reason = None
        if not acc or not acc["enabled"]:
            reason = "нейросеть выключена для аккаунта"
        elif sender.id == await self.main_id(acc["main_username"]):
            reason = "это ваш основной аккаунт"
        elif sender.contact and not account_settings(acc)["reply_to_contacts"]:
            reason = "собеседник в ваших контактах (включите «Отвечать людям из моих контактов»)"
        else:
            status = get_chat_status(self.id, chat_id)
            if status == "paused":
                reason = "вы писали в этом чате сами — пауза. Вернуть сразу: /ai on в этом чате"
            elif status == "off":
                reason = "в этом чате нейросеть выключена (стоп-слово или /ai off). Включить: старт-слово или /ai on"
            elif status == "handed_off":
                reason = "клиент уже передан на основной аккаунт. Напишите в этом чате /ai on"
        if reason:
            log.info("Аккаунт %s, %s: не отвечаю — %s", self.id, name, reason)
            return False
        log.info("Аккаунт %s, %s: новое сообщение, отвечу", self.id, name)
        return True

    def schedule(self, chat_id: int, message, delay: float = 8) -> None:
        v = self.version.get(chat_id, 0) + 1
        self.version[chat_id] = v
        asyncio.create_task(self.handle(chat_id, v, message, delay))

    async def on_incoming(self, event) -> None:
        if is_voice_only(event.message) and not STT_MODEL:
            return  # голосовые и кружки без текста не слушаем — просто не отвечаем на них
        if await self.should_answer(self.account(), await event.get_sender(), event.chat_id):
            media.touch_in(self.id, event.chat_id)
            self.schedule(event.chat_id, event.message)

    async def answer_unread(self) -> None:
        """После запуска отвечает тем, кто написал, пока нейросеть была выключена (непрочитанные личные чаты)."""
        try:
            acc = self.account()
            settings = account_settings(acc) if acc else {}
            if not acc or not settings["reply_unread"]:
                return
            since = datetime.now(timezone.utc) - timedelta(hours=settings["unread_hours"])
            pending = []
            async for dialog in self.client.iter_dialogs(limit=300):
                msg = dialog.message
                unread = dialog.unread_count or getattr(dialog.dialog, "unread_mark", False)
                if not dialog.is_user or not unread or not msg or msg.out or msg.date < since:
                    continue
                if is_voice_only(msg) and not STT_MODEL:
                    continue
                if await self.should_answer(acc, dialog.entity, dialog.id):
                    pending.append((dialog.id, msg))
            if pending:
                log.info("Аккаунт %s: отвечаю на непрочитанные чаты — %d", self.id, len(pending))
            for i, (chat_id, msg) in enumerate(pending):  # не всем сразу: разносим ответы по времени
                self.schedule(chat_id, msg, delay=10 + i * random.uniform(20, 60))
        except Exception:
            log.exception("Аккаунт %s: ошибка при проверке непрочитанных", self.id)

    async def handle(self, chat_id: int, v: int, last_msg, delay: float = 8) -> None:
        await asyncio.sleep(delay)  # ждём, пока клиент допишет серию сообщений
        if self.version.get(chat_id) != v:
            return
        async with self.locks.setdefault(chat_id, asyncio.Lock()):
            if self.version.get(chat_id) != v or self.answered.get(chat_id, 0) >= v:
                return
            try:
                await self.reply(chat_id, last_msg)
            except Exception:
                log.exception("Аккаунт %s, чат %s: ошибка ответа", self.id, chat_id)

    async def reply(self, chat_id: int, last_msg) -> None:
        acc = self.account()
        settings = account_settings(acc)
        tz = ZoneInfo(settings["timezone"])
        await wait_working_hours(settings, tz)
        low, high = settings["reply_delay"]
        if high > 0:  # чаще отвечает быстро, иногда — сильно позже, как живой человек
            await asyncio.sleep(random.triangular(low, high, low) * 60)
        await asyncio.sleep(random.uniform(4, 20))
        await self.client.send_read_acknowledge(chat_id)
        await asyncio.sleep(random.uniform(2, 6))

        acc = self.account()
        if not acc or not acc["enabled"] or get_chat_status(self.id, chat_id) != "active":
            return
        if not services.sub_active(services.get_user(self.user_id)):
            return

        self.answered[chat_id] = self.version.get(chat_id, 0)
        history = await self.load_history(chat_id)
        max_chars = settings["max_reply_chars"]
        available = media.unsent(self.id, chat_id, "topic")
        if available and history and history[-1]["role"] == "user":
            # отдельный короткий запрос: подходит ли заготовка как ответ — так надёжнее, чем просить об этом в роли
            choice = media.parse_choice(await generate(media.CHOOSE_SYSTEM,
                                                       media.choose_request(media.unique_by_topic(available), history),
                                                       temperature=0, max_tokens=2048 if LLM_REASONING_EFFORT else 10),
                                        available)
            log.info("Аккаунт %s, чат %s: заготовок доступно %d, выбрано: %s", self.id, chat_id, len(available),
                     choice["id"] if choice else "ни одной")
            if choice:
                await self.send_media(chat_id, choice)
                media.touch_out(self.id, chat_id)
                services.spend_reply(self.user_id)
                return
        answer = await generate(build_system_prompt(acc, tz), history,
                                max_tokens=max_chars // 2 + 40 if max_chars and not LLM_REASONING_EFFORT else 2048)
        if not answer:
            log.warning("Аккаунт %s, чат %s: нейросеть не дала ответа (ошибки выше или пустой ответ)", self.id, chat_id)
            return
        match = HANDOFF_RE.search(answer)
        to_send = []
        answer = clean_answer(media.MEDIA_RE.sub("", HANDOFF_RE.sub("", answer)), acc["persona_name"], max_chars)
        if not answer and not to_send:
            return
        await self.send_text(chat_id, answer)
        for item in to_send:
            await self.send_media(chat_id, item)
        media.touch_out(self.id, chat_id)
        services.spend_reply(self.user_id)
        if match:
            await self.handoff(acc, chat_id, match.group(1).strip(), last_msg)

    async def send_text(self, chat_id: int, text: str) -> None:
        for part in split_messages(text):
            async with self.client.action(chat_id, "typing"):
                await asyncio.sleep(min(max(len(part) / TYPING_CPS, 1.5), 20))
            sent = await self.client.send_message(chat_id, part)
            self.sent_ids.add(sent.id)
            await asyncio.sleep(random.uniform(0.5, 2))

    async def media_channel(self) -> str:
        acc = self.account()
        return account_settings(acc)["media_channel"].strip() if acc else ""

    async def sync_channel(self) -> int:
        """Читает канал с заготовками: голосовые, фото и файлы с подписью-темой."""
        channel = await self.media_channel()
        if not channel:
            media.clear_channel(self.id)
            return 0
        msgs = [m async for m in self.client.iter_messages(channel, limit=300)][::-1]  # по порядку публикации
        is_file = lambda m: bool(m.media and (m.voice or m.audio or m.photo or m.document))
        is_label = lambda m: bool(m.message and not m.media)
        used_labels: set[int] = set()
        items = []
        for i, msg in enumerate(msgs):
            if not is_file(msg):
                continue
            caption = msg.message
            if not caption:  # тема отдельным сообщением: сразу перед файлом или сразу после
                for j in (i - 1, i + 1):
                    if 0 <= j < len(msgs) and is_label(msgs[j]) and msgs[j].id not in used_labels:
                        caption = msgs[j].message
                        used_labels.add(msgs[j].id)
                        break
            parsed = media.parse_caption(caption)
            if not parsed:
                continue
            kind = "voice" if (msg.voice or msg.audio) else "photo" if msg.photo else "file"
            items.append({"msg_id": msg.id, "kind": kind, "purpose": parsed[0], "topic": parsed[1]})
        count = media.sync_channel(self.id, items)
        log.info("Аккаунт %s: из канала загружено заготовок — %d", self.id, count)
        return count

    async def channel_loop(self) -> None:
        while True:
            try:
                await self.sync_channel()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("Аккаунт %s: не удалось прочитать канал с заготовками: %s", self.id, e)
            await asyncio.sleep(900)

    async def send_media(self, chat_id: int, item: dict) -> None:
        source = None
        if item.get("source") == "channel":
            msg = await self.client.get_messages(await self.media_channel(), ids=item["msg_id"])
            if not msg or not msg.media:
                log.warning("Аккаунт %s: сообщение заготовки %s пропало из канала", self.id, item["id"])
                return
            source = msg.media
        elif Path(item["path"]).exists():
            source = item["path"]
        else:
            log.warning("Аккаунт %s: файл заготовки %s пропал с диска", self.id, item["id"])
            return
        action = {"voice": "record-audio", "photo": "photo"}.get(item["kind"], "document")
        async with self.client.action(chat_id, action):
            await asyncio.sleep(random.uniform(3, 8) if item["kind"] == "voice" else random.uniform(2, 5))
        sent = await self.client.send_file(chat_id, source, voice_note=item["kind"] == "voice")
        self.sent_ids.add(sent.id)
        media.mark_sent(self.id, chat_id, item["id"])
        if item["topic"]:
            media.remember_message(self.id, chat_id, sent.id, item["topic"])
        log.info("Аккаунт %s, чат %s: отправлена заготовка %s", self.id, chat_id, item["id"])

    async def followup_loop(self) -> None:
        """Раз в 5 минут: кому пора напомнить о себе (собеседник молчит дольше заданного)."""
        while True:
            await asyncio.sleep(300)
            try:
                acc = self.account()
                if not acc or not acc["enabled"]:
                    continue
                settings = account_settings(acc)
                hours = float(settings["followup_hours"] or 0)
                if hours <= 0 or not services.sub_active(services.get_user(self.user_id)):
                    continue
                tz = ZoneInfo(settings["timezone"])
                hour = datetime.now(tz).hour
                # напоминание — только в рабочие часы И в часы для напоминаний (по умолчанию 10–22, не ночью)
                if not all(start <= hour < end if start < end else (hour >= start or hour < end)
                           for start, end in (settings["working_hours"], settings["followup_window"])
                           if (start, end) != (0, 24)):
                    continue
                for chat_id in media.followups_due(self.id, hours):
                    if get_chat_status(self.id, chat_id) == "active":
                        await self.send_followup(acc, chat_id, tz)
                    media.mark_followup(self.id, chat_id)
                    await asyncio.sleep(random.uniform(20, 60))
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Аккаунт %s: ошибка напоминаний", self.id)

    async def send_followup(self, acc: dict, chat_id: int, tz: ZoneInfo) -> None:
        voices = media.unsent(self.id, chat_id, "followup")
        if voices:
            await self.send_media(chat_id, random.choice(voices))
        else:
            history = await self.load_history(chat_id)
            note = ("\n\nСобеседник давно не отвечает. Напиши ОДНО короткое сообщение в своём стиле, чтобы мягко "
                    "продолжить разговор (например спроси, чем занимается). Не упрекай, что он молчал.")
            text = await generate(build_system_prompt(acc, tz) + note, history, max_tokens=2048)
            text = clean_answer(HANDOFF_RE.sub("", media.MEDIA_RE.sub("", text or "")), acc["persona_name"],
                                account_settings(acc)["max_reply_chars"])
            if not text:
                return
            await self.send_text(chat_id, text)
        media.touch_out(self.id, chat_id)
        services.spend_reply(self.user_id)
        log.info("Аккаунт %s, чат %s: отправлено напоминание", self.id, chat_id)

    async def voice_text(self, m) -> str | None:
        """Текст голосового или кружка. Распознаём один раз: одинаковые файлы (заготовки) — общий кеш."""
        if not STT_MODEL:
            return None
        doc = getattr(m, "document", None)
        key = f"doc:{doc.id}" if doc else f"msg:{self.id}:{m.chat_id}:{m.id}"
        cached = media.get_transcript(key)
        if cached is not None:
            return cached or None
        duration = getattr(getattr(m, "file", None), "duration", None) or 0
        if duration > STT_MAX_SECONDS:
            return None
        try:
            data = await self.client.download_media(m, file=bytes)
        except Exception as e:
            log.warning("Аккаунт %s: не удалось скачать голосовое: %s", self.id, e)
            return None
        text = await transcribe(data, "voice.ogg" if m.voice else "video.mp4")
        if text is not None:
            media.save_transcript(key, text)
        return text

    async def load_history(self, chat_id: int) -> list[dict]:
        history: list[dict] = []
        sent_media = media.remembered(self.id, chat_id)
        for m in reversed(await self.client.get_messages(chat_id, limit=HISTORY_LIMIT)):
            heard = await self.voice_text(m) if (m.voice or m.video_note) else None
            if heard:
                kind = "голосовое" if m.voice else "кружок"
                text = f"[твоё {kind}: «{heard}»]" if m.out else f"[{kind}: «{heard}»]"
                if m.message:
                    text += " " + m.message
            elif m.out and m.id in sent_media:
                text = f"[отправлено твоё голосовое — ответ на: «{sent_media[m.id]}»]"
            else:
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

    async def describe_client(self, chat_id: int) -> tuple[str, str]:
        u = await self.client.get_entity(chat_id)
        name = f"{u.first_name or ''} {u.last_name or ''}".strip()
        who = f"{name} (@{u.username})" if u.username else f"{name} (id {u.id})"
        return who, f"https://t.me/{u.username}" if u.username else ""

    async def send_report(self, chat_id: int) -> None:
        """Карточка по чату по команде /ai report — без передачи клиента."""
        acc = self.account()
        try:
            who, link = await self.describe_client(chat_id)
            report = await reports.build(self.client, chat_id)
            reports.save(self.id, self.user_id, who, "отчёт по запросу (/ai report)", report)
            await reports.deliver(self.user_id, reports.card_text(f"📋 Отчёт по диалогу · {acc['title']}", who, link, report))
        except Exception:
            log.exception("Аккаунт %s: не удалось составить отчёт по чату %s", self.id, chat_id)
            await notify(self.user_id, "Не удалось составить отчёт по чату, попробуйте ещё раз позже.")

    async def handoff(self, acc: dict, chat_id: int, summary: str, last_msg) -> None:
        set_chat_status(self.id, chat_id, "handed_off")
        who, link = await self.describe_client(chat_id)
        report = await reports.build(self.client, chat_id)
        reports.save(self.id, self.user_id, who, summary, report)
        text = reports.card_text(f"🔥 Клиент передан · {acc['title']}", who, link, report, reason=summary)
        if acc["main_username"]:
            try:
                await self.client.send_message(acc["main_username"], text)
                await self.client.forward_messages(acc["main_username"], last_msg)
            except Exception as e:
                log.warning("Аккаунт %s: не удалось написать на основной аккаунт: %s", self.id, e)
        await reports.deliver(self.user_id, text)


class Manager:
    """Держит запущенными аккаунты с активной подпиской и останавливает остальные."""

    def __init__(self):
        self.runners: dict[int, AccountRunner] = {}
        self.failed: dict[int, tuple[str, str, float]] = {}
        self._wake = asyncio.Event()
        self._lock = asyncio.Lock()

    def kick(self) -> None:
        self._wake.set()

    async def sync(self) -> None:
        async with self._lock:
            rows = db.q("SELECT a.* FROM accounts a JOIN users u ON u.id=a.user_id "
                        "WHERE a.enabled=1 AND a.blocked=0 AND a.session!='' AND u.is_banned=0")
            wanted = {r["id"]: r for r in rows if services.sub_active(services.get_user(r["user_id"]))}
            for aid in list(self.runners):
                r, w = self.runners[aid], wanted.get(aid)
                if not w or w["session"] != r.session or w["proxy"] != r.proxy:
                    await r.stop()
                    del self.runners[aid]
            for aid, row in wanted.items():
                if aid in self.runners:
                    continue
                fail = self.failed.get(aid)
                if fail and fail[:2] == (row["session"], row["proxy"]) and time.time() - fail[2] < RETRY_FAILED_AFTER:
                    continue
                runner = None
                try:
                    runner = AccountRunner(row)
                    if await asyncio.wait_for(runner.start(), 60):
                        self.runners[aid] = runner
                        self.failed.pop(aid, None)
                except Exception as e:
                    log.warning("Аккаунт %s не запустился: %s", aid, e)
                    self.failed[aid] = (row["session"], row["proxy"], time.time())
                    db.ex("UPDATE accounts SET status=? WHERE id=?", f"Ошибка подключения: {e}"[:300], aid)
                    if runner:
                        try:
                            await runner.client.disconnect()
                        except Exception:
                            pass

    async def loop(self) -> None:
        while True:
            try:
                await self.sync()
            except Exception:
                log.exception("Ошибка синхронизации аккаунтов")
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), 30)
            except asyncio.TimeoutError:
                pass

    async def remove(self, acc: dict) -> None:
        """Завершает сеанс в Telegram (аккаунт пропадёт из «Устройств» пользователя)."""
        async with self._lock:
            runner = self.runners.pop(acc["id"], None)
        try:
            client = runner.client if runner else make_client(decrypt(acc["session"]), acc["proxy"])
            if not runner:
                await client.connect()
            await client.log_out()
        except Exception as e:
            log.warning("Аккаунт %s: не удалось завершить сеанс: %s", acc["id"], e)

    def is_running(self, account_id: int) -> bool:
        return account_id in self.runners


manager = Manager()
