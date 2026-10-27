"""Получение api_id и api_hash с my.telegram.org без браузера.

Запуск на сервере: python3 /opt/kinderheim/service/deploy/get_api_keys.py
Код для входа придёт в приложение Telegram (чат «Telegram»), не по SMS.
"""
import html
import http.cookiejar
import json
import random
import re
import string
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://my.telegram.org"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/124.0 Safari/537.36",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "en-US,en;q=0.9",
}
AJAX = {"Origin": BASE, "X-Requested-With": "XMLHttpRequest",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"}

opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def request(path: str, data: dict | None = None, referer: str = "/") -> str:
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    headers = {**HEADERS, **(AJAX if data is not None else {}), "Referer": BASE + referer}
    req = urllib.request.Request(BASE + path, data=body, headers=headers)
    try:
        with opener.open(req, timeout=30) as r:
            return r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8", "replace").strip()
        sys.exit(f"my.telegram.org ответил ошибкой {e.code} на {path}: {html.unescape(text)[:500] or 'пустой ответ'}")


def find_keys(page: str) -> tuple[str, str] | None:
    api_id = re.search(r"api_id.*?<strong>(\d+)</strong>", page, re.S)
    api_hash = re.search(r"api_hash.*?>\s*([0-9a-f]{32})\s*<", page, re.S)
    return (api_id.group(1), api_hash.group(1)) if api_id and api_hash else None


def main() -> None:
    request("/auth")  # получаем cookie, как обычный браузер
    phone = input("Номер телефона Telegram (с +, например +79001234567): ").strip().replace(" ", "")
    answer = request("/auth/send_password", {"phone": phone}, "/auth")
    try:
        random_hash = json.loads(answer)["random_hash"]
    except Exception:
        sys.exit(f"Telegram не отправил код. Ответ: {answer.strip()[:300]}")

    code = input("Код из приложения Telegram (чат «Telegram»): ").strip()
    answer = request("/auth/login", {"phone": phone, "random_hash": random_hash, "password": code}, "/auth")
    if answer.strip() != "true":
        sys.exit(f"Не удалось войти. Ответ: {answer.strip()[:300]}")
    print("Вход выполнен.")

    page = request("/apps", referer="/")
    keys = find_keys(page)
    if not keys:
        form_hash = re.search(r'name="hash"\s+value="([^"]+)"', page)
        if not form_hash:
            sys.exit("Не нашёл форму создания приложения. Пришлите этот текст разработчику:\n" + page[:1500])
        suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=6))
        answer = request("/apps/create", {
            "hash": form_hash.group(1),
            "app_title": f"Kinderheim {suffix}",
            "app_shortname": f"kinderheim{suffix}",
            "app_url": "",
            "app_platform": "desktop",
            "app_desc": "Customer support assistant",
        }, "/apps")
        if answer.strip():
            sys.exit(f"Telegram не дал создать приложение. Ответ: {html.unescape(answer.strip())[:300]}")
        keys = find_keys(request("/apps", referer="/apps"))
    if not keys:
        sys.exit("Приложение создано, но не удалось прочитать ключи. Попробуйте запустить скрипт ещё раз.")

    print("\n✅ Готово! Сохраните эти значения:")
    print(f"   api_id:   {keys[0]}")
    print(f"   api_hash: {keys[1]}")


if __name__ == "__main__":
    main()
