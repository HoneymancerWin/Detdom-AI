#!/usr/bin/env bash
# Установка Kinderheim AI на Ubuntu/Debian. Запуск: bash /opt/kinderheim/service/deploy/install.sh
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a
trap 'echo; echo "❌ Установка остановилась на строке $LINENO, команда: $BASH_COMMAND"; df -h / | tail -1' ERR

SERVICE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="$SERVICE_DIR/.env"

if [ "$(id -u)" -ne 0 ]; then
  echo "Запустите от root: sudo bash $0"
  exit 1
fi

echo "=== 1/5 Устанавливаю системные пакеты ==="
apt-get update -q
apt-get install -y -q python3 python3-venv git curl ffmpeg debian-keyring debian-archive-keyring apt-transport-https gnupg
if ! command -v caddy >/dev/null; then
  curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -q
  apt-get install -y -q caddy
fi

echo "=== 2/5 Настройки ==="
if [ -f "$ENV_FILE" ]; then
  echo "Файл настроек уже есть ($ENV_FILE) — использую его. Чтобы изменить: nano $ENV_FILE"
else
  ask() { local v=""; while [ -z "$v" ]; do read -r -p "$1: " v; done; echo "$v"; }
  echo "Вставляйте значения (в терминале вставка — правая кнопка мыши или Ctrl+Shift+V) и жмите Enter."
  DOMAIN=$(ask "Домен для приложения, без https (например kinderheim.ru)")
  BOT_TOKEN=$(ask "Токен бота от @BotFather")
  ADMIN_IDS=$(ask "Ваш Telegram ID (цифры, от @userinfobot)")
  API_ID=$(ask "api_id с my.telegram.org")
  API_HASH=$(ask "api_hash с my.telegram.org")
  echo "Нейросеть: 1 — бесплатная Hermes прямо на этом сервере, 2 — по API-ключу (OpenRouter и т.п.)"
  LLM_CHOICE=$(ask "Введите 1 или 2")
  if [ "$LLM_CHOICE" = "2" ]; then
    LLM_API_KEY=$(ask "API-ключ нейросети")
    LLM_BASE_URL=$(ask "Адрес API (для OpenRouter: https://openrouter.ai/api/v1)")
    LLM_MODEL=$(ask "Модель (для OpenRouter: nousresearch/hermes-4-70b)")
  else
    LLM_API_KEY=ollama
    LLM_BASE_URL=http://127.0.0.1:11434/v1
    LLM_MODEL=hermes3:3b
  fi
  read -r -p "Токен Crypto Pay от @CryptoBot (Enter — пропустить): " CRYPTOBOT_TOKEN
  read -r -p "Токен Rocket Pay от @xrocket (Enter — пропустить): " XROCKET_TOKEN
  SECRET_KEY=$(python3 -c "import secrets; print(secrets.token_urlsafe(48))")
  cat > "$ENV_FILE" <<EOF
BOT_TOKEN=$BOT_TOKEN
ADMIN_IDS=$ADMIN_IDS
API_ID=$API_ID
API_HASH=$API_HASH
LLM_API_KEY=$LLM_API_KEY
LLM_BASE_URL=$LLM_BASE_URL
LLM_MODEL=$LLM_MODEL
WEBAPP_URL=https://$DOMAIN
# НЕ МЕНЯТЬ после запуска: им зашифрованы аккаунты пользователей
SECRET_KEY=$SECRET_KEY
CRYPTOBOT_TOKEN=$CRYPTOBOT_TOKEN
CRYPTOBOT_TESTNET=0
XROCKET_TOKEN=$XROCKET_TOKEN
HOST=127.0.0.1
PORT=8080
EOF
  chmod 600 "$ENV_FILE"
  echo "Настройки сохранены в $ENV_FILE"
fi
DOMAIN=$(grep '^WEBAPP_URL=' "$ENV_FILE" | sed 's#^WEBAPP_URL=https://##; s#/$##')

if grep -q '^LLM_BASE_URL=http://127.0.0.1:11434' "$ENV_FILE"; then
  LLM_MODEL=$(grep '^LLM_MODEL=' "$ENV_FILE" | cut -d= -f2-)
  echo "=== Нейросеть на сервере: $LLM_MODEL ==="
  if [ -z "$(swapon --show 2>/dev/null || true)" ]; then
    echo "Добавляю 4 ГБ запасной памяти (swap)"
    rm -f /swapfile
    if fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile; then
      grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
    else
      echo "⚠️ Не удалось добавить swap — продолжаю без него"
      rm -f /swapfile
    fi
  fi
  if ! command -v ollama >/dev/null || [ ! -f /etc/systemd/system/ollama.service ]; then
    apt-get install -y -q zstd
    curl -fsSL https://ollama.com/install.sh | sh
  fi
  mkdir -p /etc/systemd/system/ollama.service.d
  printf '[Service]\nEnvironment="OLLAMA_CONTEXT_LENGTH=8192"\nEnvironment="OLLAMA_KEEP_ALIVE=-1"\n' \
    > /etc/systemd/system/ollama.service.d/override.conf
  systemctl daemon-reload
  systemctl enable ollama >/dev/null 2>&1
  systemctl restart ollama
  sleep 5
  echo "Скачиваю модель $LLM_MODEL (около 2 ГБ, несколько минут)"
  ollama pull "$LLM_MODEL"
fi

echo "=== 3/5 Устанавливаю библиотеки Python (пара минут) ==="
python3 -m venv "$SERVICE_DIR/venv"
"$SERVICE_DIR/venv/bin/pip" install -q --upgrade pip
"$SERVICE_DIR/venv/bin/pip" install -q -r "$SERVICE_DIR/requirements.txt"

echo "=== 4/5 HTTPS для $DOMAIN ==="
cat > /etc/caddy/Caddyfile <<EOF
$DOMAIN {
    reverse_proxy 127.0.0.1:8080
}
EOF
if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then
  ufw allow 22/tcp >/dev/null; ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null
fi
systemctl enable caddy >/dev/null 2>&1
systemctl restart caddy

echo "=== 5/5 Запускаю сервис ==="
cat > /etc/systemd/system/kinderheim.service <<EOF
[Unit]
Description=Kinderheim AI
After=network-online.target

[Service]
WorkingDirectory=$SERVICE_DIR
ExecStart=$SERVICE_DIR/venv/bin/python -m app.main
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable kinderheim >/dev/null 2>&1
systemctl restart kinderheim
sleep 8

if systemctl is-active --quiet kinderheim; then
  echo
  echo "✅ Готово! Сервис работает."
  echo "   Откройте своего бота в Telegram и нажмите /start."
  echo "   Приложение: https://$DOMAIN"
  echo "   Логи: journalctl -u kinderheim -f"
else
  echo
  echo "❌ Сервис не запустился. Последние строки лога:"
  journalctl -u kinderheim -n 30 --no-pager
fi
