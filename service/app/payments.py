"""Оплата через @CryptoBot (Crypto Pay API) и @xRocket (Rocket Pay API). Статусы счетов опрашиваются, вебхуки не нужны."""
import asyncio
import logging

import httpx

from . import db, services
from .bot import notify
from .config import CRYPTOBOT_TESTNET, CRYPTOBOT_TOKEN, XROCKET_TOKEN

log = logging.getLogger("payments")
INVOICE_TTL = 3600


class PaymentError(Exception):
    pass


class CryptoBot:
    title = "CryptoBot"

    def __init__(self, token: str, testnet: bool):
        self.base = ("https://testnet-pay.crypt.bot" if testnet else "https://pay.crypt.bot") + "/api"
        self.headers = {"Crypto-Pay-API-Token": token}

    async def create(self, amount: float, description: str, payload: str) -> tuple[str, str]:
        async with httpx.AsyncClient(timeout=20) as c:
            r = _json(await c.post(f"{self.base}/createInvoice", headers=self.headers, json={
                "currency_type": "fiat", "fiat": "USD", "amount": f"{amount:.2f}",
                "description": description[:1024], "payload": payload, "expires_in": INVOICE_TTL,
            }), "CryptoBot")
        if not r.get("ok"):
            raise PaymentError(f"CryptoBot: {r.get('error')}")
        res = r["result"]
        return str(res["invoice_id"]), res.get("bot_invoice_url") or res.get("pay_url")

    async def statuses(self, ids: list[str]) -> dict[str, str]:
        async with httpx.AsyncClient(timeout=20) as c:
            r = (await c.get(f"{self.base}/getInvoices", headers=self.headers,
                             params={"invoice_ids": ",".join(ids), "count": 1000})).json()
        return {str(i["invoice_id"]): i["status"] for i in r.get("result", {}).get("items", [])}


def _json(r: httpx.Response, name: str) -> dict:
    """Ответ платёжки как dict; если пришло не то — понятная ошибка с кодом и текстом ответа."""
    try:
        data = r.json()
    except ValueError:
        log.warning("%s ответил %s: %s", name, r.status_code, r.text[:500])
        raise PaymentError(f"{name}: ошибка {r.status_code}. Проверьте токен в .env")
    if r.status_code >= 400:
        log.warning("%s ответил %s: %s", name, r.status_code, r.text[:500])
    return data


class XRocket:
    """Новое API xRocket Pay (pay.api.xrocket.exchange), токен из @xrocket → /api → Api Token."""
    title = "xRocket"
    base = "https://pay.api.xrocket.exchange/api/v1"

    def __init__(self, token: str):
        self.headers = {"Authorization": f"Bearer {token}", "Rocket-Pay-Key": token,
                        "User-Agent": "Kinderheim/1.0", "Accept": "application/json"}

    @staticmethod
    def _unwrap(r: dict) -> dict:
        return r["data"] if isinstance(r.get("data"), dict) else r

    async def create(self, amount: float, description: str, payload: str) -> tuple[str, str]:
        async with httpx.AsyncClient(timeout=20) as c:
            resp = await c.post(f"{self.base}/invoice", headers=self.headers, json={
                "priceAmount": f"{amount:.2f}", "priceCurrency": "USDT",
                "description": description[:500], "clientInvoiceId": payload, "expiresIn": INVOICE_TTL,
            })
        r = self._unwrap(_json(resp, "xRocket"))
        if resp.status_code >= 400 or "id" not in r:
            detail = r.get("detail") or r.get("message") or r.get("errors") or r
            raise PaymentError(f"xRocket {resp.status_code}: {detail}"[:300])
        links = r.get("links") or {}
        link = links.get("telegramBotLink") or links.get("telegramMiniAppLink") or links.get("webLink")
        return str(r["id"]), link

    async def statuses(self, ids: list[str]) -> dict[str, str]:
        async with httpx.AsyncClient(timeout=20) as c:
            resp = await c.get(f"{self.base}/invoices", headers=self.headers,
                               params={"ids": ",".join(ids), "limit": 100})
        r = self._unwrap(_json(resp, "xRocket"))
        return {str(i["id"]): i["status"] for i in r.get("items", [])}


PROVIDERS = {}
if CRYPTOBOT_TOKEN:
    PROVIDERS["cryptobot"] = CryptoBot(CRYPTOBOT_TOKEN, CRYPTOBOT_TESTNET)
if XROCKET_TOKEN:
    PROVIDERS["xrocket"] = XRocket(XROCKET_TOKEN)


def available() -> list[dict]:
    return [{"id": k, "title": p.title} for k, p in PROVIDERS.items()]


async def create_invoice(user_id: int, provider: str, kind: str, title: str, days: int, replies: int,
                         slots: int, amount: float, description: str) -> str:
    prov = PROVIDERS.get(provider)
    if not prov:
        raise PaymentError("Этот способ оплаты недоступен")
    inv_id = db.ex("INSERT INTO invoices(user_id, provider, kind, title, days, replies, slots, amount, created_at) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   user_id, provider, kind, title, days, replies, slots, amount, services.now()).lastrowid
    try:
        ext_id, link = await prov.create(amount, description, str(inv_id))
    except PaymentError:
        db.ex("DELETE FROM invoices WHERE id=?", inv_id)
        raise
    except Exception as e:
        db.ex("DELETE FROM invoices WHERE id=?", inv_id)
        log.exception("Ошибка создания счёта")
        raise PaymentError("Платёжный сервис не отвечает, попробуйте позже") from e
    db.ex("UPDATE invoices SET ext_id=?, link=? WHERE id=?", ext_id, link, inv_id)
    return link


async def check_pending() -> None:
    pending = db.q("SELECT * FROM invoices WHERE status='active' AND ext_id IS NOT NULL")
    for name, prov in PROVIDERS.items():
        invs = [i for i in pending if i["provider"] == name]
        if not invs:
            continue
        statuses = await prov.statuses([i["ext_id"] for i in invs])
        for inv in invs:
            status = statuses.get(inv["ext_id"])
            if status == "paid":
                if db.ex("UPDATE invoices SET status='paid' WHERE id=? AND status='active'", inv["id"]).rowcount:
                    services.apply_invoice(inv)
                    user = services.get_user(inv["user_id"])
                    log.info("Оплата: счёт %s, пользователь %s, %.2f $", inv["id"], inv["user_id"], inv["amount"])
                    await notify(user["id"], f"✅ Оплата получена!\nТариф «{user['plan']}» активен до "
                                             f"{services.fmt_date(user['expires_at'])}.\n"
                                             f"Аккаунтов: {user['slots']}, ответов: {user['replies_left']}.")
            elif status == "expired" or services.now() - inv["created_at"] > INVOICE_TTL * 3:
                db.ex("UPDATE invoices SET status='expired' WHERE id=? AND status='active'", inv["id"])


async def poll_loop() -> None:
    while True:
        try:
            await check_pending()
        except Exception:
            log.exception("Ошибка проверки оплат")
        await asyncio.sleep(15)
