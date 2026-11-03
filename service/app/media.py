"""Заготовленные голосовые и файлы аккаунта: отправка по теме вопроса и напоминание, если собеседник замолчал."""
import asyncio
import logging
import random
import re
import shutil
import uuid
from pathlib import Path

from . import db, services
from .config import DATA

log = logging.getLogger("media")

MEDIA_DIR = DATA / "media"
MEDIA_RE = re.compile(r"<<\s*MEDIA\s*:\s*(\d+)\s*>>", re.I)
AUDIO_EXT = {".ogg", ".oga", ".opus", ".mp3", ".m4a", ".wav", ".aac"}
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp"}
MAX_SIZE = 10 * 1024 * 1024

SCHEMA = """
CREATE TABLE IF NOT EXISTS media(
  id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER, purpose TEXT, kind TEXT, topic TEXT,
  path TEXT, created_at INTEGER);
CREATE TABLE IF NOT EXISTS media_sent(
  account_id INTEGER, chat_id INTEGER, media_id INTEGER, PRIMARY KEY(account_id, chat_id, media_id));
CREATE TABLE IF NOT EXISTS media_msgs(
  account_id INTEGER, chat_id INTEGER, msg_id INTEGER, text TEXT, PRIMARY KEY(account_id, chat_id, msg_id));
CREATE TABLE IF NOT EXISTS transcripts(key TEXT PRIMARY KEY, text TEXT);
CREATE TABLE IF NOT EXISTS chat_activity(
  account_id INTEGER, chat_id INTEGER, last_in INTEGER DEFAULT 0, last_out INTEGER DEFAULT 0,
  followup_done INTEGER DEFAULT 0, PRIMARY KEY(account_id, chat_id));
"""


def init() -> None:
    db.conn.executescript(SCHEMA)
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    columns = {r["name"] for r in db.q("PRAGMA table_info(media)")}
    if "source" not in columns:  # заготовки из канала: ссылка на сообщение вместо файла
        db.conn.execute("ALTER TABLE media ADD COLUMN source TEXT DEFAULT 'upload'")
        db.conn.execute("ALTER TABLE media ADD COLUMN msg_id INTEGER DEFAULT 0")


class MediaError(Exception):
    pass


async def _to_voice(src: Path) -> Path:
    """Telegram показывает как голосовое только OGG/Opus — конвертируем через ffmpeg, если он есть."""
    if src.suffix.lower() in (".ogg", ".oga", ".opus") or not shutil.which("ffmpeg"):
        return src
    dst = src.with_suffix(".ogg")
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-y", "-i", str(src), "-ac", "1", "-c:a", "libopus", "-b:a", "48k", str(dst),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    if await proc.wait() == 0 and dst.exists():
        src.unlink(missing_ok=True)
        return dst
    log.warning("ffmpeg не смог сконвертировать %s, отправлю как есть", src.name)
    return src


async def save_upload(account_id: int, filename: str, data: bytes, purpose: str, topic: str) -> dict:
    if purpose not in ("topic", "followup"):
        raise MediaError("Неизвестное назначение")
    if purpose == "topic" and not topic.strip():
        raise MediaError("Опишите тему: на какие вопросы отправлять этот файл")
    if len(data) > MAX_SIZE:
        raise MediaError("Файл больше 10 МБ")
    ext = Path(filename or "").suffix.lower()
    kind = "voice" if ext in AUDIO_EXT else "photo" if ext in PHOTO_EXT else "file"
    folder = MEDIA_DIR / str(account_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid.uuid4().hex}{ext or '.bin'}"
    path.write_bytes(data)
    if kind == "voice":
        path = await _to_voice(path)
    mid = db.ex("INSERT INTO media(account_id, purpose, kind, topic, path, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                account_id, purpose, kind, topic.strip()[:300], str(path), services.now()).lastrowid
    return {"id": mid, "purpose": purpose, "kind": kind, "topic": topic.strip()[:300]}


def list_for(account_id: int) -> list[dict]:
    return db.q("SELECT id, purpose, kind, topic, source FROM media WHERE account_id=? ORDER BY id", account_id)


def parse_caption(caption: str) -> tuple[str, str] | None:
    """Подпись в канале → (назначение, тема). Без подписи сообщение пропускаем."""
    text = (caption or "").strip()
    if not text:
        return None
    if text.lower().startswith("#напоминание"):
        return "followup", ""
    return "topic", re.sub(r"^#\S+\s*", "", text)[:300]


def sync_channel(account_id: int, items: list[dict]) -> int:
    """items: [{msg_id, kind, purpose, topic}] из канала. Id заготовок сохраняются, чтобы не сбилось «уже отправляли»."""
    existing = {r["msg_id"]: r["id"] for r in db.q("SELECT id, msg_id FROM media WHERE account_id=? AND source='channel'",
                                                   account_id)}
    seen = set()
    for it in items:
        seen.add(it["msg_id"])
        if it["msg_id"] in existing:
            db.ex("UPDATE media SET purpose=?, kind=?, topic=? WHERE id=?", it["purpose"], it["kind"], it["topic"],
                  existing[it["msg_id"]])
        else:
            db.ex("INSERT INTO media(account_id, purpose, kind, topic, path, created_at, source, msg_id) "
                  "VALUES (?, ?, ?, ?, '', ?, 'channel', ?)", account_id, it["purpose"], it["kind"], it["topic"],
                  services.now(), it["msg_id"])
    for msg_id, mid in existing.items():
        if msg_id not in seen:
            db.ex("DELETE FROM media WHERE id=?", mid)
            db.ex("DELETE FROM media_sent WHERE media_id=?", mid)
    return len(items)


def clear_channel(account_id: int) -> None:
    for r in db.q("SELECT id FROM media WHERE account_id=? AND source='channel'", account_id):
        db.ex("DELETE FROM media_sent WHERE media_id=?", r["id"])
    db.ex("DELETE FROM media WHERE account_id=? AND source='channel'", account_id)


def delete(account_id: int, media_id: int) -> bool:
    row = db.q1("SELECT * FROM media WHERE id=? AND account_id=?", media_id, account_id)
    if not row:
        return False
    Path(row["path"]).unlink(missing_ok=True)
    db.ex("DELETE FROM media WHERE id=?", media_id)
    db.ex("DELETE FROM media_sent WHERE media_id=?", media_id)
    return True


def delete_all(account_id: int) -> None:
    shutil.rmtree(MEDIA_DIR / str(account_id), ignore_errors=True)
    db.ex("DELETE FROM media WHERE account_id=?", account_id)
    db.ex("DELETE FROM media_sent WHERE account_id=?", account_id)
    db.ex("DELETE FROM chat_activity WHERE account_id=?", account_id)


def unsent(account_id: int, chat_id: int, purpose: str) -> list[dict]:
    return db.q("SELECT * FROM media WHERE account_id=? AND purpose=? AND id NOT IN "
                "(SELECT media_id FROM media_sent WHERE account_id=? AND chat_id=?) ORDER BY id",
                account_id, purpose, account_id, chat_id)


def mark_sent(account_id: int, chat_id: int, media_id: int) -> None:
    db.ex("INSERT OR IGNORE INTO media_sent VALUES (?, ?, ?)", account_id, chat_id, media_id)


def prompt_block(items: list[dict]) -> str:
    """Подсказка нейросети: какие заготовки есть и как их отправить."""
    if not items:
        return ""
    kinds = {"voice": "голосовое", "photo": "фото", "file": "файл"}
    lines = "\n".join(f"{m['id']} — {kinds[m['kind']]}: «{m['topic']}»" for m in items)
    return ("\n\nЗаготовки, которые можно отправить в этом чате (каждая — только один раз). В кавычках — "
            "либо тема, либо то, что говорится в голосовом:\n" + lines +
            "\nЕсли заготовка подходит как ответ на последнее сообщение собеседника (по теме или по смыслу того, "
            "что в ней сказано), добавь в конце ответа отдельной строкой метку <<MEDIA:номер>>. Если отправляешь "
            "голосовое, текст обычно не пиши — оставь только метку, голосовое и есть ответ. Если ни одна заготовка "
            "не подходит — метку не ставь и отвечай текстом как обычно.")


CHOOSE_SYSTEM = """Ты помогаешь вести переписку. Есть заготовленные голосовые (и файлы).
У каждой в кавычках перечислены сообщения собеседника, на которые она отвечает (вопросы или темы).
Посмотри на последнее сообщение собеседника: если оно по смыслу совпадает с одним из перечисленных
(тот же вопрос или та же тема другими словами, с ошибками, сленгом), — выбери эту заготовку.
Например, у заготовки «что делаешь, чем занята»: «чем маешься?», «чо делаешь», «что делаешь сейчас» — подходит;
«как дела?» — не подходит, это другой вопрос.

Ответь ТОЛЬКО номером подходящей заготовки. Если ни одна не подходит — ответь 0."""


def choose_request(items: list[dict], history: list[dict]) -> list[dict]:
    """Сообщения для отдельного запроса «какую заготовку отправить»."""
    kinds = {"voice": "голосовое", "photo": "фото", "file": "файл"}
    listing = "\n".join(f"{m['id']}: {kinds[m['kind']]}, отвечает на: «{m['topic']}»" for m in items)
    dialog = "\n".join(f"{'Собеседник' if h['role'] == 'user' else 'Мы'}: {h['content']}" for h in history[-6:])
    return [{"role": "user", "content": f"Заготовки:\n{listing}\n\nПереписка (последнее сообщение внизу):\n{dialog}"}]


def _same_topic(topic: str) -> str:
    return re.sub(r"[^\w]+", " ", (topic or "").lower()).strip()


def unique_by_topic(items: list[dict]) -> list[dict]:
    """По одной заготовке на подпись — чтобы выбирающей нейросети не мешали одинаковые варианты."""
    seen, out = set(), []
    for m in items:
        key = _same_topic(m["topic"])
        if key not in seen:
            seen.add(key)
            out.append(m)
    return out


def parse_choice(text: str | None, items: list[dict]) -> dict | None:
    """Номер от нейросети → случайная из ещё не отправленных заготовок с той же подписью."""
    match = re.search(r"\d+", text or "")
    chosen = {m["id"]: m for m in items}.get(int(match.group(0))) if match else None
    if not chosen:
        return None
    key = _same_topic(chosen["topic"])
    return random.choice([m for m in items if _same_topic(m["topic"]) == key])


def get_transcript(key: str) -> str | None:
    row = db.q1("SELECT text FROM transcripts WHERE key=?", key)
    return row["text"] if row else None


def save_transcript(key: str, text: str) -> None:
    db.ex("INSERT OR REPLACE INTO transcripts VALUES (?, ?)", key, text)


def remember_message(account_id: int, chat_id: int, msg_id: int, text: str) -> None:
    """Что было в отправленной заготовке — чтобы нейросеть видела это в истории переписки."""
    db.ex("INSERT OR REPLACE INTO media_msgs VALUES (?, ?, ?, ?)", account_id, chat_id, msg_id, text)


def remembered(account_id: int, chat_id: int) -> dict[int, str]:
    return {r["msg_id"]: r["text"] for r in db.q("SELECT msg_id, text FROM media_msgs WHERE account_id=? AND chat_id=?",
                                                 account_id, chat_id)}


def touch_in(account_id: int, chat_id: int) -> None:
    db.ex("INSERT INTO chat_activity(account_id, chat_id, last_in, followup_done) VALUES (?, ?, ?, 0) "
          "ON CONFLICT(account_id, chat_id) DO UPDATE SET last_in=excluded.last_in, followup_done=0",
          account_id, chat_id, services.now())


def touch_out(account_id: int, chat_id: int) -> None:
    db.ex("INSERT INTO chat_activity(account_id, chat_id, last_out) VALUES (?, ?, ?) "
          "ON CONFLICT(account_id, chat_id) DO UPDATE SET last_out=excluded.last_out",
          account_id, chat_id, services.now())


def followups_due(account_id: int, hours: float) -> list[int]:
    """Чаты, где мы ответили последними, собеседник молчит дольше hours, а напоминания ещё не было."""
    border = services.now() - int(hours * 3600)
    rows = db.q("SELECT chat_id FROM chat_activity WHERE account_id=? AND followup_done=0 AND last_out>0 "
                "AND last_out>=last_in AND last_out<=? AND last_out>?", account_id, border, services.now() - 7 * 86400)
    return [r["chat_id"] for r in rows]


def mark_followup(account_id: int, chat_id: int) -> None:
    db.ex("UPDATE chat_activity SET followup_done=1 WHERE account_id=? AND chat_id=?", account_id, chat_id)
