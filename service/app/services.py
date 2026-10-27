"""Пользователи, подписки, лимиты и цены."""
import math
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from . import db
from .config import ADMIN_IDS

DAY = 86400
TZ = ZoneInfo("Europe/Moscow")


def now() -> int:
    return int(time.time())


def fmt_date(ts: int) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%d.%m.%Y %H:%M")


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


def get_user(user_id: int) -> dict | None:
    return db.q1("SELECT * FROM users WHERE id=?", user_id)


def ensure_user(tg: dict) -> dict:
    """Создаёт пользователя при первом входе. Пробный период включается кнопкой — см. start_trial."""
    user = get_user(tg["id"])
    if user:
        db.ex("UPDATE users SET username=?, first_name=? WHERE id=?",
              tg.get("username") or "", tg.get("first_name") or "", tg["id"])
        return get_user(tg["id"])
    db.ex("INSERT INTO users(id, username, first_name, created_at) VALUES (?, ?, ?, ?)",
          tg["id"], tg.get("username") or "", tg.get("first_name") or "", now())
    return get_user(tg["id"])


def trial_terms() -> tuple[int, int]:
    days = int(db.get_setting("trial_days") or 0)
    return days, int(db.get_setting("trial_replies") or 0) if days else 0


def trial_available(user: dict) -> bool:
    return (not is_admin(user["id"]) and not user["trial_used"] and trial_terms()[0] > 0
            and user["expires_at"] <= now())


def start_trial(user: dict) -> bool:
    if not trial_available(user):
        return False
    days, replies = trial_terms()
    return bool(db.ex("UPDATE users SET plan='Пробный', expires_at=?, replies_left=?, slots=1, trial_used=1, "
                      "reminded=0 WHERE id=? AND trial_used=0", now() + days * DAY, replies, user["id"]).rowcount)


def sub_active(user: dict | None) -> bool:
    if not user or user["is_banned"]:
        return False
    if is_admin(user["id"]):
        return True
    return user["expires_at"] > now() and user["replies_left"] > 0


def max_accounts(user: dict) -> int:
    return 1000 if is_admin(user["id"]) else user["slots"]


def max_slots_per_user() -> int:
    return max(int(db.get_setting("max_slots_per_user") or 5), 1)


def server_full() -> bool:
    """Общий лимит подключённых аккаунтов на сервере (админы не считаются)."""
    total = db.q1("SELECT COUNT(*) AS n FROM accounts WHERE session!=''")["n"]
    return total >= int(db.get_setting("max_total_accounts") or 60)


def used_accounts(user_id: int) -> int:
    return db.q1("SELECT COUNT(*) AS n FROM accounts WHERE user_id=? AND session!=''", user_id)["n"]


def spend_reply(user_id: int) -> None:
    if not is_admin(user_id):
        db.ex("UPDATE users SET replies_left=replies_left-1 WHERE id=? AND replies_left>0", user_id)


def plan_price(plan: dict, slots: int) -> float:
    extra = (slots - 1) * float(db.get_setting("slot_price")) * plan["days"] / 30
    return round(plan["price"] + extra, 2)


def slot_offer(user: dict) -> tuple[float, int]:
    """Доп. аккаунт до конца текущего тарифа: цена и сколько ответов он добавит."""
    days_left = max(0, user["expires_at"] - now()) / DAY
    amount = max(0.5, math.ceil(float(db.get_setting("slot_price")) * days_left / 30 * 100) / 100)
    replies = int(int(db.get_setting("slot_replies_30d")) * days_left / 30)
    return amount, replies


def apply_invoice(inv: dict) -> None:
    user = get_user(inv["user_id"])
    t = now()
    if inv["kind"] == "plan":
        active = user["expires_at"] > t
        expires = max(t, user["expires_at"]) + inv["days"] * DAY
        replies = (user["replies_left"] if active else 0) + inv["replies"] * inv["slots"]
        slots = max(inv["slots"], user["slots"]) if active else inv["slots"]
        db.ex("UPDATE users SET plan=?, expires_at=?, replies_left=?, slots=?, reminded=0 WHERE id=?",
              inv["title"], expires, replies, slots, user["id"])
    elif inv["kind"] == "slot":
        db.ex("UPDATE users SET slots=slots+1, replies_left=replies_left+? WHERE id=?", inv["replies"], user["id"])


def user_view(user: dict) -> dict:
    admin = is_admin(user["id"])
    return {
        "id": user["id"], "first_name": user["first_name"], "username": user["username"],
        "plan": "Разработчик" if admin else user["plan"], "expires_at": user["expires_at"],
        "slots": max_accounts(user), "used": used_accounts(user["id"]),
        "replies_left": None if admin else user["replies_left"],
        "is_admin": admin, "active": sub_active(user), "is_banned": bool(user["is_banned"]),
        "needs_consent": not has_consent(user),
        "trial_available": trial_available(user), "trial": trial_terms(),
    }


def has_consent(user: dict) -> bool:
    return user["accepted_terms"] >= int(db.get_setting("terms_version") or 1)


def accept_terms(user_id: int) -> None:
    db.ex("UPDATE users SET accepted_terms=? WHERE id=?", int(db.get_setting("terms_version") or 1), user_id)
