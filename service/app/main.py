"""Запуск: python -m app.main  (бот + веб-приложение + аккаунты + проверка оплат в одном процессе)."""
import asyncio
import logging

import uvicorn

from . import db, payments, services
from .bot import bot, dp, notify, setup
from .config import HOST, PORT
from .runner import manager
from .web import app

log = logging.getLogger("main")


async def reminders() -> None:
    """Напоминание за сутки до конца тарифа."""
    while True:
        try:
            t = services.now()
            for u in db.q("SELECT * FROM users WHERE reminded=0 AND plan!='' AND expires_at>? AND expires_at<?",
                          t, t + services.DAY):
                if not services.is_admin(u["id"]):
                    await notify(u["id"], f"⏰ Тариф закончится {services.fmt_date(u['expires_at'])}. "
                                          "Продлите его в приложении, чтобы нейросеть не перестала отвечать клиентам.")
                db.ex("UPDATE users SET reminded=1 WHERE id=?", u["id"])
        except Exception:
            log.exception("Ошибка напоминаний")
        await asyncio.sleep(3600)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
    logging.getLogger("telethon").setLevel(logging.WARNING)
    db.init()
    await setup()
    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=PORT, log_level="warning"))
    log.info("Kinderheim AI запущен на http://%s:%s", HOST, PORT)
    await asyncio.gather(server.serve(), dp.start_polling(bot, handle_signals=False),
                         manager.loop(), payments.poll_loop(), reminders())


if __name__ == "__main__":
    asyncio.run(main())
