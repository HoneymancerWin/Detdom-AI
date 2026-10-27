# Kinderheim AI — сервис

Telegram-бот + веб-приложение (Telegram Mini App): пользователи подключают свои Telegram-аккаунты,
пишут промт, оплачивают тариф через @CryptoBot или @xRocket, и нейросеть общается с их клиентами.

Всё работает одним процессом: бот, веб-приложение, подключённые аккаунты, проверка оплат.

## Что где

| Файл | Что делает |
|---|---|
| `app/bot.py` | бот: /start, кнопка приложения, уведомления |
| `app/web.py` | API приложения и админки |
| `app/runner.py` | нейросеть на аккаунтах пользователей |
| `app/login.py` | подключение аккаунта по номеру или QR-коду |
| `app/payments.py` | счета CryptoBot и xRocket, автоматическое зачисление |
| `app/persona_template.md` | шаблон промта, который получает каждый новый аккаунт |
| `webapp/` | само приложение (HTML/CSS/JS) |

## Подготовка (один раз)

1. **Бот**: @BotFather → `/newbot` → имя `Kinderheim AI` → получите токен.
   Аватарку боту ставьте там же: `/setuserpic`.
2. **Ваш Telegram ID**: напишите @userinfobot.
3. **API Telegram**: https://my.telegram.org → API development tools → `api_id`, `api_hash`.
4. **Нейросеть**: https://openrouter.ai → Keys → создайте ключ, пополните баланс (можно криптой).
5. **Оплата**:
   - @CryptoBot → Crypto Pay → Create App → скопируйте токен.
   - @xrocket → Rocket Pay → создайте приложение → скопируйте API-токен.
6. **Домен**: в панели регистратора создайте A-запись, указывающую на IP вашего сервера
   (например, `kinderheim.вашдомен.com`).

## Установка на сервер (Ubuntu 22.04/24.04)

Быстрый способ — скрипт сам всё спросит и настроит:

```bash
apt update && apt install -y git
git clone https://github.com/HoneymancerWin/Detdom-AI.git /opt/kinderheim
bash /opt/kinderheim/service/deploy/install.sh
```

Вручную, то же самое по шагам:

```bash
# 1. Система
apt update && apt install -y python3 python3-venv git caddy

# 2. Код
git clone https://github.com/HoneymancerWin/Detdom-AI.git /opt/kinderheim
cd /opt/kinderheim/service
python3 -m venv venv
venv/bin/pip install -r requirements.txt

# 3. Настройки
cp .env.example .env
python3 -c "import secrets; print(secrets.token_urlsafe(48))"   # это SECRET_KEY
nano .env                                                       # заполните все поля

# 4. HTTPS (замените домен в файле на свой)
cp deploy/Caddyfile /etc/caddy/Caddyfile
nano /etc/caddy/Caddyfile
systemctl restart caddy

# 5. Автозапуск
cp deploy/kinderheim.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now kinderheim
journalctl -u kinderheim -f        # логи (выход: Ctrl+C)
```

Откройте бота в Telegram → /start → «Открыть Kinderheim AI». Вы увидите вкладку **Админ**:
там меняются название, описания, приветствие, логотип, тарифы, цены и пользователи.
Кнопка «Применить имя и описание к боту» обновляет профиль бота в Telegram.

Для вас (ID из `ADMIN_IDS`) всё бесплатно и без лимитов: подключайте свои аккаунты
и пишите промт прямо в приложении.

## Обновление

```bash
cd /opt/kinderheim && git pull && service/venv/bin/pip install -r service/requirements.txt && systemctl restart kinderheim
```

## Важно

- `SECRET_KEY` после запуска не менять: им зашифрованы сессии аккаунтов.
- Резервная копия — папка `service/data/` (база и логотип). Копируйте её время от времени.
- Ключи из `.env` и папку `data/` никому не передавайте.
- Для проверки оплаты без денег: `CRYPTOBOT_TESTNET=1` и токен из тестового бота @CryptoTestnetBot.
