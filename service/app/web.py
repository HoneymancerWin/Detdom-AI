"""API веб-приложения (Telegram Mini App) и раздача его файлов."""
import html
import json
import time
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import bot, db, login, media, payments, reports, services
from .config import APP_VERSION, BASE, UPLOADS
from .runner import PERSONA_TEMPLATE, manager, parse_proxy
from .security import check_init_data

app = FastAPI(title="Kinderheim AI", docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def no_stale_app(request: Request, call_next):
    """Telegram кеширует файлы приложения: просим всегда сверяться с сервером, чтобы обновления видели сразу."""
    response = await call_next(request)
    if not request.url.path.startswith(("/api/", "/uploads/")):
        response.headers["Cache-Control"] = "no-cache"
    return response

PUBLIC_SETTINGS = ["app_name", "app_tagline", "app_description", "support", "logo", "slot_price",
                   "slot_replies_30d", "pay_help", "background", "max_slots_per_user"]
LEGAL_PAGES = {"terms": "Пользовательское соглашение", "privacy": "Политика конфиденциальности"}
LEGAL_PAGE = """<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{title} — {app}</title>
<style>body{{margin:0;background:#0b0b0c;color:#e8e8e8;font:15px/1.6 -apple-system,Segoe UI,Roboto,sans-serif}}
main{{max-width:760px;margin:0 auto;padding:28px 18px 60px}}h1{{font-size:22px;margin:0 0 4px}}
.app{{color:#8d8d93;margin:0 0 24px}}.text{{white-space:pre-wrap}}</style></head>
<body><main><h1>{title}</h1><p class="app">{app}</p><div class="text">{text}</div></main></body></html>"""


async def current_user(request: Request) -> dict:
    auth = request.headers.get("Authorization", "")
    tg_user = check_init_data(auth[4:]) if auth.startswith("tma ") else None
    if not tg_user:
        raise HTTPException(401, "Откройте приложение через бота в Telegram")
    user = services.ensure_user(tg_user)
    if user["is_banned"]:
        raise HTTPException(403, "Доступ заблокирован")
    return user


async def consented_user(user: dict = Depends(current_user)) -> dict:
    if not services.has_consent(user):
        raise HTTPException(451, "Сначала примите пользовательское соглашение и политику конфиденциальности")
    return user


async def current_admin(user: dict = Depends(current_user)) -> dict:
    if not services.is_admin(user["id"]):
        raise HTTPException(403, "Только для администратора")
    return user


def account_view(acc: dict) -> dict:
    view = {k: v for k, v in acc.items() if k != "session"}
    view["settings"] = json.loads(acc["settings"] or "{}")
    view["connected"] = bool(acc["session"])
    view["running"] = manager.is_running(acc["id"])
    view["enabled"] = bool(acc["enabled"])
    view["blocked"] = bool(acc["blocked"])
    view["media"] = media.list_for(acc["id"])
    return view


# Слова-подсказки для проверки промтов: не доказательство нарушения, просто повод посмотреть внимательнее
FLAG_WORDS = ["номер карт", "реквизит", "перевед", "переведи", "предоплат", "инвест", "заработ", "крипт", "казино",
              "ставк", "пароль", "код из", "код подтвержд", "смс-код", "наркот", "закладк", "интим", "эскорт", "вирт",
              "18+", "оружи", "паспорт", "кредит", "займ", "выигр", "розыгрыш", "приз", "доверенн", "срочно перев"]


def prompt_flags(text: str) -> list[str]:
    low = (text or "").lower()
    return [w for w in FLAG_WORDS if w in low]


def own_account(account_id: int, user: dict) -> dict:
    acc = db.q1("SELECT * FROM accounts WHERE id=? AND user_id=?", account_id, user["id"])
    if not acc:
        raise HTTPException(404, "Аккаунт не найден")
    return acc


@app.get("/api/me")
async def me(user: dict = Depends(current_user)):
    s = db.all_settings()
    return {
        "user": services.user_view(user),
        "settings": {k: s.get(k, "") for k in PUBLIC_SETTINGS},
        "plans": db.q("SELECT * FROM plans WHERE active=1 ORDER BY sort, days"),
        "accounts": [account_view(a) for a in db.q("SELECT * FROM accounts WHERE user_id=? ORDER BY id", user["id"])],
        "providers": payments.available(),
        "slot_offer": services.slot_offer(user) if user["expires_at"] > services.now() else None,
        "persona_template": PERSONA_TEMPLATE,
    }


@app.post("/api/trial")
async def trial(user: dict = Depends(consented_user)):
    if not services.start_trial(user):
        raise HTTPException(400, "Пробный период уже использован или недоступен")
    return services.user_view(services.get_user(user["id"]))


@app.get("/api/leads")
async def leads(user: dict = Depends(current_admin)):
    rows = db.q("SELECT l.*, a.title AS account_title FROM leads l LEFT JOIN accounts a ON a.id=l.account_id "
                "WHERE l.user_id=? ORDER BY l.id DESC LIMIT 100", user["id"])
    return {"leads": [reports.lead_view(r) for r in rows], "report_chat": bool(user["report_chat_id"])}


@app.post("/api/accept")
async def accept(user: dict = Depends(current_user)):
    services.accept_terms(user["id"])
    return {"ok": True}


@app.get("/terms", response_class=HTMLResponse)
@app.get("/privacy", response_class=HTMLResponse)
async def legal_page(request: Request):
    key = request.url.path.strip("/")
    support = db.get_setting("support").strip() or "в Telegram-боте сервиса"
    text = db.get_setting(key).replace("{SUPPORT}", support)
    return LEGAL_PAGE.format(title=LEGAL_PAGES[key], app=html.escape(db.get_setting("app_name")),
                             text=html.escape(text))


# ---------- подключение аккаунта ----------

def _can_add(user: dict) -> None:
    if not services.sub_active(user):
        raise HTTPException(402, "Нужен активный тариф")
    if not services.is_admin(user["id"]) and services.server_full():
        raise HTTPException(503, "Сейчас нет свободных мест на сервере. Попробуйте позже или напишите в поддержку")


async def _login_call(coro):
    try:
        return await coro
    except login.LoginError as e:
        raise HTTPException(400, str(e))


class PhoneIn(BaseModel):
    phone: str


class CodeIn(BaseModel):
    code: str


class PasswordIn(BaseModel):
    password: str


@app.post("/api/login/phone")
async def login_phone(body: PhoneIn, user: dict = Depends(consented_user)):
    _can_add(user)
    await _login_call(login.start_phone(user["id"], body.phone))
    return {"ok": True}


@app.post("/api/login/code")
async def login_code(body: CodeIn, user: dict = Depends(consented_user)):
    return await _login_call(login.submit_code(user["id"], body.code))


@app.post("/api/login/password")
async def login_password(body: PasswordIn, user: dict = Depends(consented_user)):
    return await _login_call(login.submit_password(user["id"], body.password))


@app.post("/api/login/qr")
async def login_qr(user: dict = Depends(consented_user)):
    _can_add(user)
    return {"url": await _login_call(login.start_qr(user["id"]))}


@app.get("/api/login/qr")
async def login_qr_status(user: dict = Depends(current_user)):
    return login.qr_status(user["id"])


@app.post("/api/login/cancel")
async def login_cancel(user: dict = Depends(current_user)):
    await login.cancel(user["id"])
    return {"ok": True}


# ---------- настройки аккаунта ----------

class AccountIn(BaseModel):
    persona: str | None = None
    persona_name: str | None = None
    main_username: str | None = None
    enabled: bool | None = None
    proxy: str | None = None
    settings: dict | None = None


def clean_settings(raw: dict) -> dict:
    out = {}
    hours = raw.get("working_hours")
    if isinstance(hours, list) and len(hours) == 2:
        out["working_hours"] = [min(max(int(hours[0]), 0), 23), min(max(int(hours[1]), 1), 24)]
    if raw.get("timezone"):
        try:
            ZoneInfo(raw["timezone"])
            out["timezone"] = raw["timezone"]
        except Exception:
            raise HTTPException(400, "Неизвестный часовой пояс")
    delay = raw.get("reply_delay")
    if isinstance(delay, list) and len(delay) == 2:
        low, high = (min(max(float(x), 0), 120) for x in delay)
        out["reply_delay"] = [min(low, high), max(low, high)]
    if "reply_unread" in raw:
        out["reply_unread"] = bool(raw["reply_unread"])
    if "unread_hours" in raw:
        out["unread_hours"] = min(max(int(raw["unread_hours"] or 48), 1), 24 * 30)
    for key in ("stop_word", "start_word"):
        if key in raw:
            out[key] = str(raw[key] or "").strip()[:50]
    if out.get("stop_word") and out.get("stop_word", "").lower() == out.get("start_word", "").lower():
        raise HTTPException(400, "Стоп-слово и старт-слово должны отличаться")
    if "media_channel" in raw:
        ch = str(raw["media_channel"] or "").strip().replace("https://t.me/", "").replace("http://t.me/", "")
        out["media_channel"] = ("@" + ch.lstrip("@")) if ch and not ch.startswith("+") else (("https://t.me/" + ch) if ch else "")
    window = raw.get("followup_window")
    if isinstance(window, list) and len(window) == 2:
        out["followup_window"] = [min(max(int(window[0]), 0), 23), min(max(int(window[1]), 1), 24)]
    if "followup_hours" in raw:
        out["followup_hours"] = min(max(float(raw["followup_hours"] or 0), 0), 24 * 7)
    if "manual_pause_minutes" in raw:
        out["manual_pause_minutes"] = min(max(int(raw["manual_pause_minutes"] or 0), 0), 60 * 24 * 7)
    if "max_reply_chars" in raw:
        out["max_reply_chars"] = min(max(int(raw["max_reply_chars"] or 0), 0), 4000)
    for key in ("reply_to_contacts", "pause_on_manual"):
        if key in raw:
            out[key] = bool(raw[key])
    return out


@app.patch("/api/accounts/{account_id}")
async def update_account(account_id: int, body: AccountIn, user: dict = Depends(consented_user)):
    acc = own_account(account_id, user)
    fields = body.model_dump(exclude_none=True)
    if len(fields.get("persona", "")) > 30000:
        raise HTTPException(400, "Промт слишком длинный (максимум 30 000 символов)")
    if "main_username" in fields:
        name = fields["main_username"].strip().replace("https://t.me/", "").lstrip("@")
        fields["main_username"] = f"@{name}" if name else ""
    if "proxy" in fields:
        fields["proxy"] = fields["proxy"].strip()
        try:
            parse_proxy(fields["proxy"])
        except ValueError as e:
            raise HTTPException(400, str(e))
    if "settings" in fields:
        current = json.loads(acc["settings"] or "{}")
        fields["settings"] = json.dumps({**current, **clean_settings(fields["settings"])})
    if "enabled" in fields:
        if fields["enabled"] and acc["blocked"]:
            raise HTTPException(403, f"Аккаунт отключён администратором: {acc['block_reason'] or 'нарушение правил'}")
        fields["enabled"] = int(fields["enabled"])
    db.update("accounts", account_id, fields)
    manager.kick()
    return account_view(own_account(account_id, user))


@app.delete("/api/accounts/{account_id}")
async def delete_account(account_id: int, user: dict = Depends(current_user)):
    acc = own_account(account_id, user)
    if acc["session"]:
        await manager.remove(acc)
    db.ex("DELETE FROM accounts WHERE id=?", account_id)
    db.ex("DELETE FROM chats WHERE account_id=?", account_id)
    media.delete_all(account_id)
    return {"ok": True}


@app.post("/api/accounts/{account_id}/media")
async def upload_media(account_id: int, file: UploadFile = File(...), purpose: str = Form("topic"),
                       topic: str = Form(""), user: dict = Depends(consented_user)):
    own_account(account_id, user)
    if len(media.list_for(account_id)) >= 30:
        raise HTTPException(400, "Не больше 30 заготовок на аккаунт")
    try:
        item = await media.save_upload(account_id, file.filename or "", await file.read(), purpose, topic)
    except media.MediaError as e:
        raise HTTPException(400, str(e))
    return item


@app.post("/api/accounts/{account_id}/media/sync")
async def sync_media_channel(account_id: int, user: dict = Depends(consented_user)):
    own_account(account_id, user)
    runner = manager.runners.get(account_id)
    if not runner:
        raise HTTPException(400, "Аккаунт сейчас не работает — включите его и попробуйте снова")
    try:
        count = await runner.sync_channel()
    except Exception as e:
        raise HTTPException(400, f"Не удалось прочитать канал: {e}. Проверьте, что аккаунт состоит в канале")
    return {"count": count}


@app.delete("/api/accounts/{account_id}/media/{media_id}")
async def delete_media(account_id: int, media_id: int, user: dict = Depends(consented_user)):
    own_account(account_id, user)
    if not media.delete(account_id, media_id):
        raise HTTPException(404, "Заготовка не найдена")
    return {"ok": True}


# ---------- оплата ----------

class BuyIn(BaseModel):
    plan_id: int
    slots: int = 1
    provider: str


class SlotIn(BaseModel):
    provider: str


async def _invoice(user: dict, provider: str, **kwargs) -> dict:
    try:
        return {"link": await payments.create_invoice(user["id"], provider, **kwargs)}
    except payments.PaymentError as e:
        raise HTTPException(400, str(e))


@app.post("/api/buy")
async def buy(body: BuyIn, user: dict = Depends(consented_user)):
    plan = db.q1("SELECT * FROM plans WHERE id=? AND active=1", body.plan_id)
    if not plan:
        raise HTTPException(404, "Тариф не найден")
    slots = min(max(body.slots, 1), services.max_slots_per_user())
    if not services.used_accounts(user["id"]) and services.server_full():
        raise HTTPException(503, "Сейчас нет свободных мест на сервере. Попробуйте позже или напишите в поддержку")
    amount = services.plan_price(plan, slots)
    name = db.get_setting("app_name")
    return await _invoice(user, body.provider, kind="plan", title=plan["title"], days=plan["days"],
                          replies=plan["replies"], slots=slots, amount=amount,
                          description=f"{name}: тариф «{plan['title']}», аккаунтов: {slots}")


@app.post("/api/buy_slot")
async def buy_slot(body: SlotIn, user: dict = Depends(consented_user)):
    if user["expires_at"] <= services.now():
        raise HTTPException(400, "Сначала оформите тариф")
    if user["slots"] >= services.max_slots_per_user():
        raise HTTPException(400, f"Максимум аккаунтов на одного пользователя — {services.max_slots_per_user()}")
    if services.server_full():
        raise HTTPException(503, "Сейчас нет свободных мест на сервере. Попробуйте позже или напишите в поддержку")
    amount, replies = services.slot_offer(user)
    name = db.get_setting("app_name")
    return await _invoice(user, body.provider, kind="slot", title="Доп. аккаунт", days=0, replies=replies,
                          slots=1, amount=amount, description=f"{name}: дополнительный аккаунт до конца тарифа")


# ---------- админка ----------

class PlanIn(BaseModel):
    id: int | None = None
    title: str
    days: int
    price: float
    replies: int
    active: bool = True


class UserEditIn(BaseModel):
    add_days: int = 0
    add_replies: int = 0
    slots: int | None = None
    is_banned: bool | None = None


@app.get("/api/admin/data")
async def admin_data(_: dict = Depends(current_admin)):
    t = services.now()
    paid = lambda since: db.q1("SELECT COALESCE(SUM(amount), 0) AS s FROM invoices WHERE status='paid' "
                               "AND created_at>?", since)["s"]
    stats = {
        "users": db.q1("SELECT COUNT(*) AS n FROM users")["n"],
        "paying": db.q1("SELECT COUNT(*) AS n FROM users WHERE expires_at>? AND plan!='Пробный'", t)["n"],
        "accounts": db.q1("SELECT COUNT(*) AS n FROM accounts WHERE session!=''")["n"],
        "running": len(manager.runners),
        "leads_24h": db.q1("SELECT COUNT(*) AS n FROM leads WHERE created_at>?", t - 86400)["n"],
        "revenue_30d": round(paid(t - 30 * 86400), 2),
        "revenue_total": round(paid(0), 2),
    }
    return {"settings": db.all_settings(), "plans": db.q("SELECT * FROM plans ORDER BY sort, days"), "stats": stats}


@app.put("/api/admin/settings")
async def admin_settings(body: dict[str, str], _: dict = Depends(current_admin)):
    legal_changed = False
    for key, value in body.items():
        if key in db.DEFAULT_SETTINGS and key not in ("logo", "background", "terms_version"):
            if key in LEGAL_PAGES and value != db.get_setting(key):
                legal_changed = True
            db.set_setting(key, value)
    if legal_changed:  # новая редакция документов — все пользователи примут её заново
        db.set_setting("terms_version", str(int(db.get_setting("terms_version") or 1) + 1))
    return {"ok": True}


@app.put("/api/admin/plans")
async def admin_plans(body: list[PlanIn], _: dict = Depends(current_admin)):
    keep = []
    for sort, p in enumerate(body):
        values = (p.title.strip(), max(p.days, 1), max(p.price, 0.1), max(p.replies, 1), sort, int(p.active))
        if p.id and db.q1("SELECT id FROM plans WHERE id=?", p.id):
            db.ex("UPDATE plans SET title=?, days=?, price=?, replies=?, sort=?, active=? WHERE id=?", *values, p.id)
            keep.append(p.id)
        else:
            keep.append(db.ex("INSERT INTO plans(title, days, price, replies, sort, active) VALUES (?, ?, ?, ?, ?, ?)",
                              *values).lastrowid)
    db.ex(f"DELETE FROM plans WHERE id NOT IN ({','.join('?' * len(keep)) or 'NULL'})", *keep)
    return {"ok": True}


@app.post("/api/admin/image/{kind}")
async def admin_image(kind: str, file: UploadFile = File(...), _: dict = Depends(current_admin)):
    """kind: logo — логотип, background — фон приложения."""
    if kind not in ("logo", "background"):
        raise HTTPException(404)
    ext = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}.get(file.content_type)
    if not ext:
        raise HTTPException(400, "Нужна картинка PNG, JPG или WEBP")
    data = await file.read()
    if len(data) > 8 * 1024 * 1024:
        raise HTTPException(400, "Картинка больше 8 МБ")
    for old in UPLOADS.glob(f"{kind}_*"):
        old.unlink()
    name = f"{kind}_{int(time.time())}.{ext}"
    (UPLOADS / name).write_bytes(data)
    db.set_setting(kind, f"/uploads/{name}")
    return {kind: f"/uploads/{name}"}


@app.delete("/api/admin/image/background")
async def admin_reset_background(_: dict = Depends(current_admin)):
    for old in UPLOADS.glob("background_*"):
        old.unlink()
    db.set_setting("background", db.DEFAULT_SETTINGS["background"])
    return {"ok": True}


# ---------- проверка аккаунтов (модерация) ----------

class ModerateIn(BaseModel):
    blocked: bool
    reason: str = ""


@app.get("/api/admin/accounts")
async def admin_accounts(search: str = "", flagged: bool = False, _: dict = Depends(current_admin)):
    like = f"%{search.strip().lstrip('@')}%"
    rows = db.q("SELECT a.*, u.username AS owner_username, u.first_name AS owner_name, u.is_banned AS owner_banned, "
                "(SELECT COUNT(*) FROM leads l WHERE l.account_id=a.id) AS leads_count "
                "FROM accounts a JOIN users u ON u.id=a.user_id "
                "WHERE a.title LIKE ? OR u.username LIKE ? OR u.first_name LIKE ? OR CAST(a.user_id AS TEXT) LIKE ? "
                "OR a.persona LIKE ? ORDER BY a.created_at DESC LIMIT 200", like, like, like, like, like)
    out = []
    for r in rows:
        view = account_view(r)
        view["flags"] = prompt_flags(r["persona"])
        if not flagged or view["flags"]:
            out.append(view)
    return out


@app.get("/api/admin/accounts/{account_id}/leads")
async def admin_account_leads(account_id: int, _: dict = Depends(current_admin)):
    return db.q("SELECT client, summary, created_at FROM leads WHERE account_id=? ORDER BY id DESC LIMIT 20", account_id)


@app.post("/api/admin/accounts/{account_id}")
async def admin_moderate_account(account_id: int, body: ModerateIn, _: dict = Depends(current_admin)):
    acc = db.q1("SELECT * FROM accounts WHERE id=?", account_id)
    if not acc:
        raise HTTPException(404, "Аккаунт не найден")
    reason = body.reason.strip()[:300]
    if body.blocked:
        db.ex("UPDATE accounts SET blocked=1, block_reason=?, enabled=0 WHERE id=?", reason, account_id)
        await bot.notify(acc["user_id"], f"⛔️ Аккаунт «{acc['title']}» отключён администратором за нарушение правил."
                                         + (f"\nПричина: {reason}" if reason else "")
                                         + "\nЕсли это ошибка, напишите в поддержку.")
    else:
        db.ex("UPDATE accounts SET blocked=0, block_reason='' WHERE id=?", account_id)
        await bot.notify(acc["user_id"], f"✅ Аккаунт «{acc['title']}» снова доступен. Включите нейросеть в приложении.")
    manager.kick()
    return {"ok": True}


@app.delete("/api/admin/accounts/{account_id}")
async def admin_delete_account(account_id: int, _: dict = Depends(current_admin)):
    acc = db.q1("SELECT * FROM accounts WHERE id=?", account_id)
    if not acc:
        raise HTTPException(404, "Аккаунт не найден")
    if acc["session"]:
        await manager.remove(acc)
    db.ex("DELETE FROM accounts WHERE id=?", account_id)
    db.ex("DELETE FROM chats WHERE account_id=?", account_id)
    await bot.notify(acc["user_id"], f"⛔️ Аккаунт «{acc['title']}» удалён администратором за нарушение правил.")
    return {"ok": True}


@app.post("/api/admin/apply_bot")
async def admin_apply_bot(_: dict = Depends(current_admin)):
    try:
        await bot.apply_profile()
    except Exception as e:
        raise HTTPException(400, f"Telegram не принял изменения: {e}")
    return {"ok": True}


@app.get("/api/admin/users")
async def admin_users(search: str = "", _: dict = Depends(current_admin)):
    like = f"%{search.strip().lstrip('@')}%"
    rows = db.q("SELECT * FROM users WHERE CAST(id AS TEXT) LIKE ? OR username LIKE ? OR first_name LIKE ? "
                "ORDER BY created_at DESC LIMIT 100", like, like, like)
    return [services.user_view(u) for u in rows]


@app.post("/api/admin/users/{user_id}")
async def admin_edit_user(user_id: int, body: UserEditIn, _: dict = Depends(current_admin)):
    user = services.get_user(user_id)
    if not user:
        raise HTTPException(404, "Пользователь не найден")
    t = services.now()
    if body.add_days:
        expires = max(t, user["expires_at"]) + body.add_days * services.DAY
        db.ex("UPDATE users SET expires_at=?, plan=CASE WHEN plan='' THEN 'Выдан вручную' ELSE plan END WHERE id=?",
              expires, user_id)
    if body.add_replies:
        db.ex("UPDATE users SET replies_left=MAX(0, replies_left+?) WHERE id=?", body.add_replies, user_id)
    if body.slots is not None:
        db.ex("UPDATE users SET slots=? WHERE id=?", max(body.slots, 1), user_id)
    if body.is_banned is not None:
        db.ex("UPDATE users SET is_banned=? WHERE id=?", int(body.is_banned), user_id)
    manager.kick()
    return services.user_view(services.get_user(user_id))


app.mount("/uploads", StaticFiles(directory=UPLOADS), name="uploads")
@app.get("/", response_class=HTMLResponse)
@app.get("/index.html", response_class=HTMLResponse)
async def index(request: Request):
    """Главная страница с версией в ссылках на app.js и style.css — после обновления браузер берёт новые файлы."""
    if request.query_params.get("v") != APP_VERSION:
        return RedirectResponse(f"/?v={APP_VERSION}", status_code=302)
    page = (BASE / "webapp" / "index.html").read_text(encoding="utf-8")
    return page.replace('"app.js"', f'"app.js?v={APP_VERSION}"').replace('"style.css"', f'"style.css?v={APP_VERSION}"')


app.mount("/", StaticFiles(directory=BASE / "webapp", html=True), name="webapp")
