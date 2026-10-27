"""Карточки клиентов: нейросеть перечитывает диалог и коротко пишет, кто человек и о чём говорили."""
import json
import logging
import re
from datetime import datetime

from . import db, services
from .bot import bot, notify
from .config import LLM_REASONING_EFFORT
from .llm import generate

log = logging.getLogger("reports")

FIELDS = [("name", "Имя"), ("age", "Возраст"), ("city", "Город"), ("job", "Работа / учёба"),
          ("hobbies", "Увлечения"), ("wants", "Чего хочет"), ("topics", "О чём говорили"),
          ("mood", "Настрой"), ("notes", "Важное")]

SYSTEM = """Ты помощник, который читает переписку из Telegram и составляет короткую карточку собеседника.
«Собеседник» — человек, с которым шёл диалог. «Мы» — наш аккаунт.
Пиши ТОЛЬКО то, что собеседник сам сказал или что прямо следует из его слов. Ничего не придумывай и не угадывай.
Если чего-то нет в переписке — ставь null.
Ответь строго одним JSON-объектом без пояснений, все значения — короткие строки на русском:
{"name": имя собеседника, "age": возраст, "city": город, "job": работа или учёба,
 "hobbies": увлечения, "wants": чего хочет или зачем пишет,
 "topics": о чём говорили, 1–2 предложения, "mood": настрой и интерес к общению (например «тёплый, активно отвечает»),
 "notes": другие важные детали, которые он рассказал о себе}"""


def _fmt_duration(seconds: int) -> str:
    minutes = max(seconds // 60, 1)
    if minutes < 60:
        return f"{minutes} мин"
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return f"{hours} ч {minutes} мин" if minutes else f"{hours} ч"
    days, hours = divmod(hours, 24)
    return f"{days} дн {hours} ч"


def _parse_json(text: str) -> dict:
    match = re.search(r"\{.*\}", text or "", re.S)
    if not match:
        return {}
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return {}
    return {k: str(v).strip() for k, v in data.items() if v not in (None, "", "null")}


async def build(client, chat_id: int) -> dict:
    """Читает диалог и возвращает карточку: поля о человеке + длительность и число сообщений."""
    msgs = [m for m in reversed(await client.get_messages(chat_id, limit=300)) if m.message]
    if not msgs:
        return {"details": {}, "msg_count": 0, "started_at": services.now(), "duration": 0}
    transcript = "\n".join(f"{'Мы' if m.out else 'Собеседник'}: {m.message}" for m in msgs)[-12000:]
    answer = await generate(SYSTEM, [{"role": "user", "content": transcript}], temperature=0.2,
                            max_tokens=2048 if LLM_REASONING_EFFORT else 700)
    started, last = int(msgs[0].date.timestamp()), int(msgs[-1].date.timestamp())
    return {"details": _parse_json(answer), "msg_count": len(msgs), "started_at": started, "duration": last - started}


def card_text(title: str, who: str, link: str, report: dict, reason: str = "") -> str:
    d = report["details"]
    lines = [title, f"Кто: {who}" + (f" — {link}" if link else "")]
    if report["msg_count"]:
        started = datetime.fromtimestamp(report["started_at"], services.TZ).strftime("%d.%m %H:%M")
        lines.append(f"Общались: {_fmt_duration(report['duration'])} · {report['msg_count']} сообщ. (с {started})")
    lines.append("")
    lines += [f"{label}: {d.get(key, '—')}" for key, label in FIELDS]
    if reason:
        lines += ["", f"Почему передан: {reason}"]
    return "\n".join(lines)


def save(account_id: int, user_id: int, who: str, reason: str, report: dict) -> None:
    db.ex("INSERT INTO leads(account_id, user_id, client, summary, created_at, details, msg_count, started_at) "
          "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", account_id, user_id, who, reason, services.now(),
          json.dumps(report["details"], ensure_ascii=False), report["msg_count"], report["started_at"])


async def deliver(user_id: int, text: str) -> None:
    """В группу владельца, если он её привязал командой /link, иначе — в личку от бота."""
    user = services.get_user(user_id)
    if user and user["report_chat_id"]:
        try:
            await bot.send_message(user["report_chat_id"], text)
            return
        except Exception as e:
            log.warning("Не удалось отправить карточку в группу %s: %s", user["report_chat_id"], e)
    await notify(user_id, text)


def lead_view(row: dict) -> dict:
    details = json.loads(row.get("details") or "{}")
    return {**row, "details": details, "fields": FIELDS}
