"""SQLite: пользователи, аккаунты, тарифы, счета, настройки."""
import sqlite3
from pathlib import Path

from .config import DATA

LEGAL = Path(__file__).parent / "legal"

conn = sqlite3.connect(DATA / "kinderheim.db", check_same_thread=False, isolation_level=None)
conn.row_factory = sqlite3.Row
conn.execute("PRAGMA journal_mode=WAL")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, username TEXT, first_name TEXT, created_at INTEGER,
  is_banned INTEGER DEFAULT 0, plan TEXT DEFAULT '', expires_at INTEGER DEFAULT 0,
  slots INTEGER DEFAULT 1, replies_left INTEGER DEFAULT 0, reminded INTEGER DEFAULT 0,
  accepted_terms INTEGER DEFAULT 0, trial_used INTEGER DEFAULT 0, report_chat_id INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS accounts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, tg_id INTEGER UNIQUE, title TEXT,
  session TEXT DEFAULT '', enabled INTEGER DEFAULT 1, persona TEXT DEFAULT '', persona_name TEXT DEFAULT '',
  main_username TEXT DEFAULT '', settings TEXT DEFAULT '{}', proxy TEXT DEFAULT '',
  status TEXT DEFAULT '', created_at INTEGER, blocked INTEGER DEFAULT 0, block_reason TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS chats(
  account_id INTEGER, chat_id INTEGER, status TEXT, paused_until INTEGER DEFAULT 0,
  PRIMARY KEY(account_id, chat_id));
CREATE TABLE IF NOT EXISTS plans(
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, days INTEGER, price REAL, replies INTEGER,
  sort INTEGER DEFAULT 0, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS invoices(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, provider TEXT, ext_id TEXT, kind TEXT,
  title TEXT, days INTEGER DEFAULT 0, replies INTEGER DEFAULT 0, slots INTEGER DEFAULT 1,
  amount REAL, link TEXT, status TEXT DEFAULT 'active', created_at INTEGER);
CREATE TABLE IF NOT EXISTS leads(
  id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER, user_id INTEGER, client TEXT,
  summary TEXT, created_at INTEGER, details TEXT DEFAULT '', msg_count INTEGER DEFAULT 0,
  started_at INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
"""

# Всё это меняется в админке приложения
DEFAULT_SETTINGS = {
    "app_name": "Kinderheim AI",
    "app_tagline": "ИИ-менеджер, который общается с клиентами в Telegram вместо вас",
    "app_description": (
        "Подключите свой Telegram-аккаунт, опишите личность и манеру общения — нейросеть будет отвечать "
        "клиентам как живой менеджер, выяснять, что им нужно, и передавать готовых клиентов вам."
    ),
    "support": "",
    "logo": "",
    "bot_name": "Kinderheim AI",
    "bot_short_description": "ИИ-менеджер для вашего Telegram: общается с клиентами вместо вас 24/7",
    "bot_description": (
        "Kinderheim AI подключает нейросеть к вашему Telegram-аккаунту. Она отвечает клиентам по вашему "
        "сценарию, как живой человек, и передаёт готовых клиентов на ваш основной аккаунт."
    ),
    "welcome_text": (
        "Привет! Это Kinderheim AI 🤖\n\n"
        "Подключаю нейросеть к вашему Telegram-аккаунту: она общается с клиентами по вашему сценарию "
        "и передаёт вам готовых клиентов.\n\nОткрывайте приложение 👇"
    ),
    "slot_price": "8",
    "max_slots_per_user": "5",
    "max_total_accounts": "60",
    "slot_replies_30d": "8000",
    "trial_days": "1",
    "trial_replies": "50",
    "pay_help": (
        "Оплата проходит через @CryptoBot или @xRocket в USDT.\n"
        "Нет криптовалюты? Откройте бота → раздел P2P / Купить → купите USDT за рубли с карты РФ, "
        "затем вернитесь и оплатите счёт. Это занимает пару минут."
    ),
    "terms": (LEGAL / "terms.txt").read_text(encoding="utf-8"),
    "privacy": (LEGAL / "privacy.txt").read_text(encoding="utf-8"),
    "terms_version": "1",
    "background": "/bg.jpg",
}

# Первые цены — если в базе всё ещё они, заменяем на новые
OLD_DEFAULT_PLANS = [("1 день", 1, 1.5, 300), ("7 дней", 7, 9.0, 2000), ("15 дней", 15, 18.0, 4000),
                     ("30 дней", 30, 35.0, 8000), ("90 дней", 90, 90.0, 24000), ("1 год", 365, 299.0, 100000)]

DEFAULT_PLANS = [
    ("1 день", 1, 2, 300),
    ("7 дней", 7, 12, 2000),
    ("15 дней", 15, 22, 4000),
    ("30 дней", 30, 40, 8000),
    ("90 дней", 90, 105, 24000),
    ("1 год", 365, 390, 100000),
]


# Короткий текст условий из первой версии — заменяем на полное соглашение
OLD_TERMS_PREFIX = "Сервис подключает нейросеть к вашему Telegram-аккаунту по вашему согласию."


def init() -> None:
    conn.executescript(SCHEMA)
    from . import media
    media.init()
    columns = {r["name"] for r in q("PRAGMA table_info(users)")}
    if "accepted_terms" not in columns:
        conn.execute("ALTER TABLE users ADD COLUMN accepted_terms INTEGER DEFAULT 0")
    if "trial_used" not in columns:  # раньше пробный выдавался сразу — у таких он уже использован
        conn.execute("ALTER TABLE users ADD COLUMN trial_used INTEGER DEFAULT 0")
        conn.execute("UPDATE users SET trial_used=1 WHERE plan!='' OR expires_at>0")
    if "report_chat_id" not in columns:
        conn.execute("ALTER TABLE users ADD COLUMN report_chat_id INTEGER DEFAULT 0")
    if "paused_until" not in {r["name"] for r in q("PRAGMA table_info(chats)")}:
        conn.execute("ALTER TABLE chats ADD COLUMN paused_until INTEGER DEFAULT 0")
        conn.execute("UPDATE chats SET paused_until=1 WHERE status='paused'")  # старые бессрочные паузы снимаем
    lead_columns = {r["name"] for r in q("PRAGMA table_info(leads)")}
    for col, kind in (("details", "TEXT DEFAULT ''"), ("msg_count", "INTEGER DEFAULT 0"), ("started_at", "INTEGER DEFAULT 0")):
        if col not in lead_columns:
            conn.execute(f"ALTER TABLE leads ADD COLUMN {col} {kind}")
    acc_columns = {r["name"] for r in q("PRAGMA table_info(accounts)")}
    if "blocked" not in acc_columns:
        conn.execute("ALTER TABLE accounts ADD COLUMN blocked INTEGER DEFAULT 0")
        conn.execute("ALTER TABLE accounts ADD COLUMN block_reason TEXT DEFAULT ''")
    legal_updated = False
    for key in ("terms", "privacy"):  # нетронутая прошлая редакция — обновляем на текущую
        row = q1("SELECT value FROM settings WHERE key=?", key)
        if row and row["value"] == (LEGAL / f"prev_{key}.txt").read_text(encoding="utf-8"):
            set_setting(key, DEFAULT_SETTINGS[key])
            legal_updated = True
    if legal_updated:
        set_setting("terms_version", str(int(get_setting("terms_version") or 1) + 1))
    old = q1("SELECT value FROM settings WHERE key='terms'")
    if old and old["value"].startswith(OLD_TERMS_PREFIX):
        set_setting("terms", DEFAULT_SETTINGS["terms"])
    for key in ("terms", "privacy"):  # нетронутые тексты с [ФИО ...] — на версию с контактом поддержки
        row = q1("SELECT value FROM settings WHERE key=?", key)
        if row and "[ФИО или наименование]" in row["value"]:
            set_setting(key, DEFAULT_SETTINGS[key])
    for key, value in DEFAULT_SETTINGS.items():
        conn.execute("INSERT OR IGNORE INTO settings VALUES (?, ?)", (key, value))
    current = [(r["title"], r["days"], r["price"], r["replies"]) for r in q("SELECT * FROM plans ORDER BY sort, days")]
    if current == OLD_DEFAULT_PLANS:
        ex("DELETE FROM plans")
    if get_setting("slot_price") == "3":
        set_setting("slot_price", DEFAULT_SETTINGS["slot_price"])
    if not q1("SELECT id FROM plans LIMIT 1"):
        for sort, (title, days, price, replies) in enumerate(DEFAULT_PLANS):
            ex("INSERT INTO plans(title, days, price, replies, sort) VALUES (?, ?, ?, ?, ?)",
               title, days, price, replies, sort)


def q(sql: str, *args) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def q1(sql: str, *args) -> dict | None:
    row = conn.execute(sql, args).fetchone()
    return dict(row) if row else None


def ex(sql: str, *args) -> sqlite3.Cursor:
    return conn.execute(sql, args)


def update(table: str, row_id: int, fields: dict) -> None:
    if fields:
        sets = ", ".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE {table} SET {sets} WHERE id=?", (*fields.values(), row_id))


def all_settings() -> dict:
    return {r["key"]: r["value"] for r in q("SELECT key, value FROM settings")}


def get_setting(key: str) -> str:
    row = q1("SELECT value FROM settings WHERE key=?", key)
    return row["value"] if row else DEFAULT_SETTINGS.get(key, "")


def set_setting(key: str, value: str) -> None:
    ex("INSERT OR REPLACE INTO settings VALUES (?, ?)", key, value)
