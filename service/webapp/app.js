const tg = window.Telegram?.WebApp;
tg?.ready();
tg?.expand();
try {
  tg?.setHeaderColor?.("#000000");
  tg?.setBackgroundColor?.("#000000");
  tg?.setBottomBarColor?.("#000000");
} catch (_) {}

const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const money = (n) => "$" + (+n).toFixed(2).replace(/\.00$/, "");
const fmtDate = (ts) => new Date(ts * 1000).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });
const ask = (msg) => new Promise((res) => (tg?.isVersionAtLeast?.("6.2") ? tg.showConfirm(msg, res) : res(confirm(msg))));

let S = null;          // данные пользователя (/api/me)
let A = null;          // данные админки
let U = [];            // пользователи в админке
let L = null;          // карточки клиентов
let M = null;          // аккаунты на проверке
let modSearch = "";
let modFlagged = false;
const modLeads = {};   // id аккаунта -> последние переданные клиенты
let userSearch = "";
let tab = "home";
let editId = null;     // аккаунт, открытый в редакторе
let conn = null;       // подключение аккаунта: {mode, step, url}
let qrTimer = null;
let slots = 1;
let provider = null;

const TIMEZONES = ["Europe/Kaliningrad", "Europe/Moscow", "Europe/Samara", "Asia/Yekaterinburg", "Asia/Omsk",
  "Asia/Novosibirsk", "Asia/Krasnoyarsk", "Asia/Irkutsk", "Asia/Yakutsk", "Asia/Vladivostok", "Europe/Minsk",
  "Europe/Kyiv", "Asia/Almaty", "Asia/Tashkent", "Europe/Berlin"];

const SETTINGS_GROUPS = [
  ["Оформление приложения", [["app_name", "Название"], ["app_tagline", "Подзаголовок"],
    ["app_description", "Описание на главной", "area"], ["support", "Поддержка (например @username)"]]],
  ["Бот", [["bot_name", "Имя бота"], ["bot_short_description", "Короткое описание (профиль бота, до 120 символов)", "area"],
    ["bot_description", "Описание (экран до нажатия «Старт», до 512 символов)", "area"],
    ["welcome_text", "Приветствие на /start", "area"]]],
  ["Цены и пробный период", [["slot_price", "Доп. аккаунт, $ за 30 дней"], ["slot_replies_30d", "Ответов на доп. аккаунт за 30 дней"],
    ["trial_days", "Пробный период, дней (0 = без пробного)"], ["trial_replies", "Ответов в пробном периоде"]]],
  ["Ограничения (защита сервера)", [["max_slots_per_user", "Максимум аккаунтов на одного пользователя"],
    ["max_total_accounts", "Максимум аккаунтов на весь сервер (сейчас: 2 CPU / 4 ГБ — примерно 60)"]]],
  ["Тексты", [["pay_help", "Как оплатить картой РФ", "area"]]],
  ["Документы", [["terms", "Пользовательское соглашение", "legal"], ["privacy", "Политика конфиденциальности", "legal"]]],
];

const ICONS = {
  home: '<path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6h-6v6H4a1 1 0 0 1-1-1z"/>',
  accounts: '<rect x="4" y="7" width="16" height="12" rx="3"/><path d="M12 3v4M9 12h.01M15 12h.01M9.5 15.5h5"/>',
  plans: '<path d="M6 3h12l4 6-10 12L2 9z"/><path d="M2 9h20M12 21 8 9l4-6 4 6z"/>',
  leads: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c.8-3.6 3.4-5.5 6.5-5.5s5.7 1.9 6.5 5.5"/><path d="M16 4.5a3.5 3.5 0 0 1 0 7M18.5 14.8c1.6.8 2.6 2.6 3 5.2"/>',
  mod: '<path d="M12 3 4 6v6c0 4.5 3.4 8.3 8 9 4.6-.7 8-4.5 8-9V6z"/><path d="m9 12 2 2 4-4"/>',
  admin: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
};
const icon = (name) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${ICONS[name]}</svg>`;

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.remove("show"), 3500);
}

async function api(path, method = "GET", body) {
  const headers = { Authorization: "tma " + (tg?.initData || "") };
  if (body && !(body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  const r = await fetch(path, { method, headers, body });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Ошибка сервера");
  return data;
}

async function load() {
  try {
    S = await api("/api/me");
  } catch (e) {
    $("#app").innerHTML = `<div class="card">${esc(e.message)}</div>`;
    return;
  }
  if (!provider || !S.providers.some((p) => p.id === provider)) provider = S.providers[0]?.id || null;
  document.documentElement.style.setProperty("--bg-image", S.settings.background ? `url("${S.settings.background}")` : "none");
  render();
}

function openLink(link) {
  if (tg && link.startsWith("https://t.me/")) tg.openTelegramLink(link);
  else if (tg) tg.openLink(link);
  else window.open(link, "_blank");
}

// ---------- экраны ----------

function brand() {
  const s = S.settings;
  const logo = s.logo ? `<img src="${esc(s.logo)}" alt="">` : `<div class="logo-ph">${esc((s.app_name || "K")[0])}</div>`;
  return `<header class="brand">${logo}<div><h1>${esc(s.app_name)}</h1><p>${esc(s.app_tagline)}</p></div></header>`;
}

function render() {
  const s = S.settings;
  if (S.user.needs_consent) {
    $("#app").innerHTML = brand() + consentView();
    document.title = s.app_name;
    return;
  }
  const view = tab === "accounts" && editId ? editorView() : { home: homeView, accounts: accountsView, leads: leadsView, plans: plansView, mod: modView, admin: adminView }[tab]();
  const tabs = S.user.is_admin
    ? [["home", "Главная"], ["accounts", "Аккаунты"], ["leads", "Клиенты"], ["plans", "Тариф"], ["mod", "Проверка"], ["admin", "Админ"]]
    : [["home", "Главная"], ["accounts", "Аккаунты"], ["plans", "Тариф"]];
  $("#app").innerHTML = `
    ${brand()}
    <main class="view">${view}</main>
    <nav class="tabs">${tabs.map(([k, t]) => `<button data-act="tab" data-tab="${k}" class="${tab === k ? "on" : ""}">${icon(k)}<span>${t}</span></button>`).join("")}</nav>`;
  document.title = s.app_name;
  if (conn?.step === "qr" && conn.url) drawQr(conn.url);
}

function consentView() {
  return `
    <div class="card consent">
      <h2>Прежде чем начать</h2>
      <p class="muted">Ознакомьтесь с документами сервиса. Без их принятия пользоваться приложением нельзя.</p>
      <button class="doc" data-act="openDoc" data-doc="terms"><span>📄</span><b>Пользовательское соглашение</b><i>›</i></button>
      <button class="doc" data-act="openDoc" data-doc="privacy"><span>🔒</span><b>Политика конфиденциальности</b><i>›</i></button>
      <label class="check"><input type="checkbox" id="consent_check" data-act="consentCheck">
        <span>Мне есть 18 лет. Я прочитал(а) и принимаю пользовательское соглашение, политику конфиденциальности и даю согласие на обработку персональных данных</span></label>
      <button id="consent_btn" data-act="accept" disabled>Принять и продолжить</button>
    </div>`;
}

function trialCard() {
  const u = S.user;
  if (!u.trial_available) return "";
  const [days, replies] = u.trial;
  return `
    <div class="card trial">
      <h2>🎁 Попробуйте бесплатно</h2>
      <p class="muted">${days} ${days === 1 ? "день" : days < 5 ? "дня" : "дней"} и ${replies} ответов нейросети без оплаты. Пробный период можно включить один раз.</p>
      <button data-act="startTrial">Активировать пробный период</button>
    </div>`;
}

function homeView() {
  const u = S.user, s = S.settings;
  return `
    ${trialCard()}
    <div class="card">
      <div class="row"><h2>Привет, ${esc(u.first_name)}!</h2>${u.active ? '<span class="badge ok">активен</span>' : '<span class="badge bad">не активен</span>'}</div>
      <div class="stats">
        <div class="stat"><b>${esc(u.plan || "—")}</b><span>тариф</span></div>
        <div class="stat"><b>${u.is_admin ? "∞" : u.expires_at ? fmtDate(u.expires_at) : "—"}</b><span>действует до</span></div>
        <div class="stat"><b>${u.replies_left === null ? "∞" : u.replies_left}</b><span>ответов осталось</span></div>
        <div class="stat"><b>${u.used} / ${u.is_admin ? "∞" : u.slots}</b><span>аккаунтов</span></div>
      </div>
      <div class="btns">
        <button data-act="tab" data-tab="accounts">Мои аккаунты</button>
        ${u.is_admin ? "" : `<button class="secondary" data-act="tab" data-tab="plans">${u.active ? "Продлить" : "Выбрать тариф"}</button>`}
      </div>
    </div>
    <div class="card">
      <h2>Как это работает</h2>
      <p class="pre">${esc(s.app_description)}</p>
      <ol class="muted">
        <li>Подключите свой Telegram-аккаунт</li>
        <li>Опишите в промте личность, манеру общения и ваш продукт</li>
        <li>Укажите основной аккаунт, куда передавать готовых клиентов</li>
        <li>Нейросеть отвечает клиентам, а вы получаете готовых покупателей</li>
      </ol>
    </div>
    <div class="card">
      <h2>Документы</h2>
      <button class="doc" data-act="openDoc" data-doc="terms"><span>📄</span><b>Пользовательское соглашение</b><i>›</i></button>
      <button class="doc" data-act="openDoc" data-doc="privacy"><span>🔒</span><b>Политика конфиденциальности</b><i>›</i></button>
      ${s.support ? `<p class="muted" style="margin-top:10px">Поддержка: ${esc(s.support)}</p>` : ""}
    </div>`;
}

function accountStatus(a) {
  if (a.blocked) return "⛔️ отключён администратором" + (a.block_reason ? ": " + esc(a.block_reason) : "");
  if (!a.connected) return "⚠️ " + esc(a.status || "не подключён");
  if (a.status) return "⚠️ " + esc(a.status);
  if (!a.enabled) return "⏸ выключен";
  if (a.running) return "🟢 работает";
  if (!S.user.active) return "⏸ тариф не активен";
  return "⏳ запускается…";
}

function accountsView() {
  const u = S.user;
  let html = conn ? connectView() : "";
  html += S.accounts.map((a) => `
    <div class="card">
      <div class="row">
        <div><b>${esc(a.title)}</b><div class="muted">${accountStatus(a)}</div></div>
        <button class="small secondary" data-act="edit" data-id="${a.id}">Настроить</button>
      </div>
      ${a.connected
        ? `<label class="check"><input type="checkbox" data-act="toggle" data-id="${a.id}" ${a.enabled ? "checked" : ""}> Нейросеть отвечает клиентам</label>`
        : `<button class="small" style="margin-top:8px" data-act="connect" data-mode="phone">Подключить заново</button>`}
    </div>`).join("");
  if (!S.accounts.length && !conn) html += `<div class="card muted">Пока нет подключённых аккаунтов.</div>`;
  if (!conn) {
    if (!u.active) html += `<div class="card"><p class="muted">Чтобы подключить аккаунт, нужен активный тариф.</p><button data-act="tab" data-tab="plans">Выбрать тариф</button></div>`;
    else if (!u.is_admin && u.used >= u.slots) html += `<div class="card"><p class="muted">Все места заняты (${u.used} из ${u.slots}).</p><button data-act="tab" data-tab="plans">Добавить аккаунт к тарифу</button></div>`;
    else html += `<div class="card"><button data-act="connect" data-mode="phone">＋ Подключить Telegram-аккаунт</button></div>`;
  }
  return html;
}

function connectView() {
  let body = "";
  if (conn.step === "phone") body = `
    <label>Номер телефона аккаунта</label>
    <input id="phone" type="tel" placeholder="+7 900 000-00-00">
    <button style="margin-top:10px" data-act="sendPhone">Получить код</button>`;
  if (conn.step === "code") body = `
    <p class="muted">Код пришёл в Telegram — в чат «Telegram» на подключаемом аккаунте. Введите его здесь. Не пересылайте код в сообщениях: Telegram его сразу заблокирует.</p>
    <label>Код</label>
    <input id="code" inputmode="numeric" autocomplete="one-time-code">
    <button style="margin-top:10px" data-act="sendCode">Войти</button>`;
  if (conn.step === "password") body = `
    <p class="muted">На аккаунте включена двухэтапная проверка. Введите облачный пароль.</p>
    <label>Пароль</label>
    <input id="password" type="password">
    <button style="margin-top:10px" data-act="sendPassword">Войти</button>`;
  if (conn.step === "qr") body = `
    <p class="muted">Откройте Telegram на другом устройстве, где выполнен вход в этот аккаунт: Настройки → Устройства → Подключить устройство — и отсканируйте код.</p>
    <div id="qr"></div>`;
  return `
    <div class="card">
      <div class="row"><h2>Подключение аккаунта</h2><button class="small secondary" data-act="cancelConnect">Отмена</button></div>
      <div class="seg">
        <button data-act="connect" data-mode="phone" class="${conn.mode === "phone" ? "on" : ""}">По номеру</button>
        <button data-act="connect" data-mode="qr" class="${conn.mode === "qr" ? "on" : ""}">По QR-коду</button>
      </div>
      <p class="muted">Подключая аккаунт, вы соглашаетесь с условиями использования. Отключить доступ можно в любой момент.</p>
      ${body}
    </div>`;
}

function editorView() {
  const a = S.accounts.find((x) => x.id === editId);
  if (!a) { editId = null; return accountsView(); }
  const st = { working_hours: [9, 23], timezone: "Europe/Moscow", reply_to_contacts: false, pause_on_manual: true,
    reply_delay: [0, 0], max_reply_chars: 0, reply_unread: true, unread_hours: 48, manual_pause_minutes: 30, stop_word: "мол", start_word: "ббб", followup_hours: 0, followup_window: [10, 22], media_channel: "", ...a.settings };
  const kindName = { voice: "🎤 голосовое", photo: "🖼 фото", file: "📎 файл" };
  const mediaRow = (m) => `<div class="media-row"><div><b>${kindName[m.kind]}${m.source === "channel" ? " · из канала" : ""}</b><div class="muted">${m.purpose === "followup" ? "напоминание, если молчит" : esc(m.topic)}</div></div>
    ${m.source === "channel" ? "" : `<button class="small danger" data-act="delMedia" data-id="${m.id}">✕</button>`}</div>`;
  const zones = TIMEZONES.includes(st.timezone) ? TIMEZONES : [st.timezone, ...TIMEZONES];
  return `
    <div class="card">
      <div class="row"><h2>${esc(a.title)}</h2><button class="small secondary" data-act="back">← Назад</button></div>
      <label>Имя личности (как нейросеть представляется)</label>
      <input id="e_name" value="${esc(a.persona_name)}">
      <label>Основной аккаунт — куда передавать готовых клиентов</label>
      <input id="e_main" placeholder="@username" value="${esc(a.main_username)}">
      <label>Промт: личность, манера общения, информация о продукте</label>
      <p class="muted">Заполните всё в [квадратных скобках]. {NAME} и {MAIN} подставятся автоматически — их не трогайте.</p>
      <textarea id="e_persona" class="big">${esc(a.persona)}</textarea>
      <button class="secondary small" style="margin-top:6px" data-act="template">Вставить шаблон заново</button>

      <h3>Поведение</h3>
      <div class="inline">
        <div><label>Отвечать с (час)</label><input id="e_h1" type="number" min="0" max="23" value="${st.working_hours[0]}"></div>
        <div><label>до (час)</label><input id="e_h2" type="number" min="1" max="24" value="${st.working_hours[1]}"></div>
      </div>
      <p class="muted">С 0 до 24 — круглосуточно. Вне этих часов ответ откладывается до утра.</p>
      <div class="inline">
        <div><label>Пауза перед ответом от (мин)</label><input id="e_d1" type="number" min="0" max="120" step="0.5" value="${st.reply_delay[0]}"></div>
        <div><label>до (мин)</label><input id="e_d2" type="number" min="0" max="120" step="0.5" value="${st.reply_delay[1]}"></div>
      </div>
      <p class="muted">Каждый раз случайно в этих пределах: чаще ближе к минимуму, иногда дольше. 0 и 0 — без паузы.</p>
      <label>Максимальная длина ответа (символов, 0 — без ограничения)</label>
      <input id="e_max" type="number" min="0" max="4000" value="${st.max_reply_chars}">
      <label>Часовой пояс</label>
      <select id="e_tz">${zones.map((z) => `<option ${z === st.timezone ? "selected" : ""}>${esc(z)}</option>`).join("")}</select>
      <label class="check"><input type="checkbox" id="e_contacts" ${st.reply_to_contacts ? "checked" : ""}> Отвечать людям из моих контактов</label>
      <label class="check"><input type="checkbox" id="e_unread" ${st.reply_unread ? "checked" : ""}> Отвечать тем, кто уже писал и ждёт ответа (непрочитанные чаты)</label>
      <label>За сколько последних часов отвечать на непрочитанные</label>
      <input id="e_unread_h" type="number" min="1" max="720" value="${st.unread_hours}">
      <p class="muted">Проверяется при запуске аккаунта: после подключения, включения или перезапуска сервера.</p>
      <div class="inline">
        <div><label>Стоп-слово</label><input id="e_stop" placeholder="мол" value="${esc(st.stop_word)}"></div>
        <div><label>Старт-слово</label><input id="e_start" placeholder="ббб" value="${esc(st.start_word)}"></div>
      </div>
      <p class="muted">Напишите слово в чате с человеком отдельным сообщением — оно сразу удалится. Стоп-слово: нейросеть в этом чате замолкает. Старт-слово: снова отвечает. Пусто — слово не используется.</p>
      <label class="check"><input type="checkbox" id="e_pause" ${st.pause_on_manual ? "checked" : ""}> Если я сам написал в чате — нейросеть там ненадолго замолкает</label>
      <label>На сколько минут замолкать после вашего сообщения (0 — пока не напишете /ai on)</label>
      <input id="e_pause_min" type="number" min="0" max="10080" value="${st.manual_pause_minutes}">
      <label>Прокси (необязательно, снижает риск блокировки)</label>
      <input id="e_proxy" placeholder="socks5://логин:пароль@хост:порт" value="${esc(a.proxy)}">

      <h3>Заготовки: голосовые и файлы</h3>
      <p class="muted">Нейросеть сама поймёт, что вопрос по теме, и отправит заготовку — в каждый чат один раз. Голосовые лучше загружать в формате .ogg, .mp3 или .m4a.</p>
      <label>Канал с заготовками (необязательно)</label>
      <div class="inline"><input id="e_channel" placeholder="@my_voices или ссылка-приглашение" value="${esc(st.media_channel)}"><button class="small secondary" style="flex:none" data-act="syncChannel">Обновить</button></div>
      <p class="muted">Загрузите в канал голосовые и в подписи к каждому напишите, на какие сообщения собеседника оно отвечает (например: что делаешь, чем занята, чем маешься). Для голосового-напоминания подпись <b>#напоминание</b>. Аккаунт должен состоять в канале. Список обновляется сам каждые 15 минут; после изменения канала нажмите «Сохранить», затем «Обновить».</p>
      ${a.media.length ? a.media.map(mediaRow).join("") : '<p class="muted">Пока нет заготовок.</p>'}
      <label>Новая заготовка</label>
      <select id="m_purpose">
        <option value="topic">Ответ на вопросы по теме</option>
        <option value="followup">Напоминание, если человек молчит</option>
      </select>
      <input id="m_topic" placeholder="На что отвечает, например: что делаешь, чем занята" style="margin-top:8px">
      <label class="file" style="margin-top:8px">Загрузить файл<input type="file" data-media="${a.id}" accept="audio/*,image/*,.ogg,.opus,.mp3,.m4a,.wav,.pdf"></label>

      <h3>Напоминание о себе</h3>
      <label>Если человек молчит после ответа (часов, 0 — выключено)</label>
      <input id="e_followup" type="number" min="0" max="168" step="0.5" value="${st.followup_hours}">
      <div class="inline">
        <div><label>Напоминать с (час)</label><input id="e_fw1" type="number" min="0" max="23" value="${st.followup_window[0]}"></div>
        <div><label>до (час)</label><input id="e_fw2" type="number" min="1" max="24" value="${st.followup_window[1]}"></div>
      </div>
      <p class="muted">Отправляется один раз, пока человек снова не напишет, и только в эти часы — ночью не беспокоит, напомнит утром. Если загружено голосовое-напоминание — отправит его, иначе напишет коротко текстом.</p>

      <div class="btns"><button data-act="save">Сохранить</button></div>
      <button class="danger" style="margin-top:8px" data-act="remove">Отключить и удалить аккаунт</button>
      <details style="margin-top:10px">
        <summary>Команды в чате с клиентом</summary>
        <p class="muted">Напишите в чате с клиентом с этого аккаунта: <b>/ai off</b> — выключить нейросеть в этом чате насовсем, <b>/ai on</b> — включить снова (в том числе после паузы или передачи клиента), <b>/ai report</b> — карточка клиента. Команда сразу удаляется.</p>
      </details>
    </div>`;
}

function planPrice(p, n) {
  return Math.round((p.price + (n - 1) * +S.settings.slot_price * p.days / 30) * 100) / 100;
}

function plansView() {
  const u = S.user, s = S.settings, provs = S.providers;
  let html = `
    <div class="card">
      <h2>Ваш тариф</h2>
      ${u.is_admin ? `<p>Режим разработчика: всё бесплатно и без лимитов.</p>` : `
        <p>${u.active ? `<span class="badge ok">активен</span> «${esc(u.plan)}» до ${fmtDate(u.expires_at)}` : '<span class="badge bad">не активен</span>'}</p>
        <p class="muted">Аккаунтов: ${u.slots} · ответов осталось: ${u.replies_left}</p>`}
    </div>
    ${trialCard()}`;
  if (!provs.length) html += `<div class="card muted">Оплата пока не настроена.</div>`;
  html += `
    <div class="card">
      <h2>Тарифы</h2>
      <div class="row">
        <span>Аккаунтов в тарифе</span>
        <div class="stepper"><button class="secondary" data-act="slots" data-d="-1">−</button><b>${slots}</b><button class="secondary" data-act="slots" data-d="1">＋</button></div>
      </div>
      <p class="muted">Каждый дополнительный аккаунт — ${money(s.slot_price)} за 30 дней.</p>
      ${provs.length > 1 ? `<label>Способ оплаты</label><div class="seg">${provs.map((p) => `<button data-act="prov" data-id="${p.id}" class="${provider === p.id ? "on" : ""}">${esc(p.title)}</button>`).join("")}</div>` : ""}
      <div style="margin-top:12px">
        ${S.plans.map((p) => {
          const price = planPrice(p, slots);
          return `
            <div class="plan">
              <div class="row">
                <div><b>${esc(p.title)}</b><div class="muted">${(p.replies * slots).toLocaleString("ru-RU")} ответов · ${money(price / p.days)} в день</div></div>
                <div class="price">${money(price)}</div>
              </div>
              <button style="margin-top:8px" data-act="buy" data-id="${p.id}" ${provs.length ? "" : "disabled"}>Оплатить</button>
            </div>`;
        }).join("")}
      </div>
    </div>`;
  if (S.slot_offer && !u.is_admin && u.active) {
    const [amount, replies] = S.slot_offer;
    html += `
      <div class="card">
        <h2>Добавить аккаунт к текущему тарифу</h2>
        <p class="muted">До конца тарифа: ${money(amount)}, +${replies.toLocaleString("ru-RU")} ответов.</p>
        <button data-act="buySlot" ${provs.length ? "" : "disabled"}>Оплатить ${money(amount)}</button>
      </div>`;
  }
  html += `<div class="card"><details><summary>Как оплатить картой РФ</summary><p class="pre muted">${esc(s.pay_help)}</p></details></div>`;
  return html;
}

function leadsView() {
  if (!L) return `<div class="card muted">Загрузка…</div>`;
  const ago = (ts) => fmtDate(ts);
  const dur = (sec) => { const m = Math.max(Math.round(sec / 60), 1); return m < 60 ? `${m} мин` : m < 1440 ? `${Math.floor(m / 60)} ч ${m % 60} мин` : `${Math.floor(m / 1440)} дн`; };
  return `
    <div class="card">
      <h2>Клиенты</h2>
      <p class="muted">Карточка появляется, когда нейросеть передаёт человека на ваш основной аккаунт. По любому чату её можно получить вручную: напишите в чате с рабочего аккаунта <b>/ai report</b>.</p>
      <p class="muted">Куда приходят карточки: <b>${L.report_chat ? "в вашу группу" : "в личку от бота"}</b>.
        ${L.report_chat ? "Вернуть в личку — команда /unlink в группе." : "Чтобы получать их в группу: добавьте бота в группу и отправьте там <b>/link</b>."}</p>
    </div>
    ${L.leads.length ? "" : `<div class="card muted">Пока карточек нет.</div>`}
    ${L.leads.map((l) => `
      <div class="card lead">
        <div class="row"><b>${esc(l.client)}</b><span class="muted">${ago(l.created_at)}</span></div>
        <p class="muted">${esc(l.account_title || "аккаунт удалён")}${l.msg_count ? ` · общались ${dur(l.created_at - l.started_at)} · ${l.msg_count} сообщ.` : ""}</p>
        <div class="kv">${l.fields.filter(([k]) => l.details[k]).map(([k, label]) => `<span>${esc(label)}</span><b>${esc(l.details[k])}</b>`).join("") || '<span>Подробностей нет</span><b>—</b>'}</div>
        ${l.summary ? `<p class="muted" style="margin-top:8px">${esc(l.summary)}</p>` : ""}
      </div>`).join("")}`;
}

async function loadLeads() {
  L = await api("/api/leads");
  render();
}

function modView() {
  if (!M) return `<div class="card muted">Загрузка…</div>`;
  const flagged = M.filter((a) => a.flags.length).length;
  return `
    <div class="card">
      <h2>Проверка аккаунтов</h2>
      <p class="muted">Все подключённые аккаунты пользователей и их промты. ⚠️ — в промте есть слова, на которые стоит обратить внимание (это подсказка, а не доказательство нарушения).</p>
      <div class="inline" style="margin-top:10px"><input id="mod_search" placeholder="Ник, имя, ID или слово из промта" value="${esc(modSearch)}"><button class="small" style="flex:none" data-act="modFind">Найти</button></div>
      <label class="check"><input type="checkbox" data-act="modFlag" ${modFlagged ? "checked" : ""}> Только с подозрительными словами</label>
      <p class="muted">Найдено: ${M.length} · с подсказками ⚠️: ${flagged}</p>
    </div>
    ${M.length ? "" : `<div class="card muted">Ничего не найдено.</div>`}
    ${M.map((a) => `
      <div class="card">
        <div class="row">
          <div><b>${esc(a.title)}</b>
            <div class="muted">владелец: ${esc(a.owner_name)} ${a.owner_username ? "@" + esc(a.owner_username) : ""} · id ${a.user_id}${a.owner_banned ? " · <span class=\"badge bad\">владелец заблокирован</span>" : ""}</div>
          </div>
          ${a.blocked ? '<span class="badge bad">отключён</span>' : a.running ? '<span class="badge ok">работает</span>' : '<span class="badge">не работает</span>'}
        </div>
        ${a.flags.length ? `<p class="flags">⚠️ ${a.flags.map(esc).join(", ")}</p>` : ""}
        <p class="muted">Имя личности: ${esc(a.persona_name || "—")} · передаёт клиентов: ${esc(a.main_username || "—")} · передано клиентов: ${a.leads_count}</p>
        ${a.blocked && a.block_reason ? `<p class="muted">Причина отключения: ${esc(a.block_reason)}</p>` : ""}
        <details><summary>Промт</summary><div class="prompt">${esc(a.persona)}</div></details>
        <details data-act="modLeads" data-id="${a.id}"><summary>Последние переданные клиенты</summary>
          <div id="leads_${a.id}" class="muted">${modLeads[a.id] ? (modLeads[a.id].length ? modLeads[a.id].map((l) => `<p><b>${esc(l.client)}</b> · ${fmtDate(l.created_at)}<br>${esc(l.summary)}</p>`).join("") : "Пока никого.") : "Загрузка…"}</div>
        </details>
        ${a.blocked
          ? `<div class="btns"><button class="secondary small" data-act="modUnblock" data-id="${a.id}">Разблокировать</button><button class="danger small" data-act="modDelete" data-id="${a.id}">Удалить аккаунт</button></div>`
          : `<input id="reason_${a.id}" placeholder="Причина отключения (увидит владелец)" style="margin-top:10px">
             <div class="btns"><button class="secondary small" data-act="modBlock" data-id="${a.id}">Отключить</button><button class="danger small" data-act="modDelete" data-id="${a.id}">Удалить аккаунт</button></div>`}
      </div>`).join("")}`;
}

async function loadMod() {
  M = await api(`/api/admin/accounts?search=${encodeURIComponent(modSearch)}&flagged=${modFlagged}`);
  render();
}

function adminView() {
  if (!A) return `<div class="card muted">Загрузка…</div>`;
  const st = A.stats, s = A.settings;
  const field = ([key, label, type]) => `<label>${esc(label)}</label>${type === "area" || type === "legal"
    ? `<textarea id="s_${key}" class="${type === "legal" ? "big" : ""}">${esc(s[key])}</textarea>` : `<input id="s_${key}" value="${esc(s[key])}">`}`;
  return `
    <div class="card">
      <h2>Статистика</h2>
      <div class="stats">
        <div class="stat"><b>${st.users}</b><span>пользователей</span></div>
        <div class="stat"><b>${st.paying}</b><span>с оплаченным тарифом</span></div>
        <div class="stat"><b>${st.running} / ${st.accounts}</b><span>аккаунтов работает</span></div>
        <div class="stat"><b>${st.leads_24h}</b><span>клиентов передано за сутки</span></div>
        <div class="stat"><b>${money(st.revenue_30d)}</b><span>выручка за 30 дней</span></div>
        <div class="stat"><b>${money(st.revenue_total)}</b><span>выручка всего</span></div>
      </div>
    </div>

    <div class="card">
      <h2>Логотип и фон</h2>
      <div class="images">
        <div>
          ${s.logo ? `<img class="thumb" src="${esc(s.logo)}">` : `<div class="thumb empty">нет</div>`}
          <label class="file">Загрузить логотип<input type="file" data-upload="logo" accept="image/png,image/jpeg,image/webp"></label>
        </div>
        <div>
          ${s.background ? `<img class="thumb tall" src="${esc(s.background)}">` : `<div class="thumb tall empty">нет</div>`}
          <label class="file">Загрузить фон<input type="file" data-upload="background" accept="image/png,image/jpeg,image/webp"></label>
          <button class="ghost small" data-act="resetBg">Вернуть стандартный</button>
        </div>
      </div>
      <p class="muted">Логотип показывается в приложении и в приветствии бота. Аватарку самого бота меняют в @BotFather → /setuserpic.</p>
    </div>

    <div class="card">
      ${SETTINGS_GROUPS.map(([title, fields]) => `<h3>${esc(title)}</h3>${fields.map(field).join("")}`).join("")}
      <p class="muted">Если изменить документы, всем пользователям нужно будет принять новую редакцию.</p>
      <div class="btns"><button data-act="saveSettings">Сохранить настройки</button></div>
      <button class="secondary" style="margin-top:8px" data-act="applyBot">Применить имя и описание к боту</button>
    </div>

    <div class="card">
      <h2>Тарифы</h2>
      <table>
        <tr class="muted"><td>Название</td><td>Дней</td><td>Цена $</td><td>Ответов</td><td>Вкл</td><td></td></tr>
        ${A.plans.map((p, i) => `
          <tr class="plan-row" data-pid="${p.id ?? ""}">
            <td><input class="p_title" value="${esc(p.title)}"></td>
            <td><input class="p_days" type="number" min="1" value="${p.days}"></td>
            <td><input class="p_price" type="number" min="0" step="0.01" value="${p.price}"></td>
            <td><input class="p_replies" type="number" min="1" value="${p.replies}"></td>
            <td><input class="p_active" type="checkbox" ${p.active ? "checked" : ""}></td>
            <td><button class="small danger" data-act="delPlan" data-i="${i}">✕</button></td>
          </tr>`).join("")}
      </table>
      <p class="muted">«Ответов» — на один аккаунт за весь срок тарифа. Если в тарифе несколько аккаунтов, ответы умножаются.</p>
      <div class="btns"><button class="secondary" data-act="addPlan">＋ Тариф</button><button data-act="savePlans">Сохранить тарифы</button></div>
    </div>

    <div class="card">
      <h2>Пользователи</h2>
      <div class="inline"><input id="u_search" placeholder="ID, @ник или имя" value="${esc(userSearch)}"><button class="small" style="flex:none" data-act="searchUsers">Найти</button></div>
      ${U.map((x) => `
        <div class="user-row">
          <div class="row"><b>${esc(x.first_name)} ${x.username ? "@" + esc(x.username) : ""}</b><span class="muted">id ${x.id}</span></div>
          <div class="muted">${esc(x.plan || "нет тарифа")} · ${x.is_admin ? "∞" : x.expires_at ? "до " + fmtDate(x.expires_at) : "—"} · ответов: ${x.replies_left ?? "∞"} · аккаунтов: ${x.used}/${x.slots}
            ${x.is_banned ? '<span class="badge bad">заблокирован</span>' : ""}</div>
          <div class="inline" style="margin-top:6px">
            <input id="ud_${x.id}" type="number" placeholder="+дней">
            <input id="ur_${x.id}" type="number" placeholder="+ответов">
            <input id="us_${x.id}" type="number" placeholder="слотов">
          </div>
          <div class="btns">
            <button class="small" data-act="userApply" data-id="${x.id}">Применить</button>
            <button class="small secondary" data-act="userBan" data-id="${x.id}">${x.is_banned ? "Разблокировать" : "Заблокировать"}</button>
          </div>
        </div>`).join("")}
    </div>`;
}

// ---------- QR ----------

function drawQr(url) {
  const box = $("#qr");
  if (!box || box.dataset.url === url) return;
  box.innerHTML = "";
  box.dataset.url = url;
  new QRCode(box, { text: url, width: 220, height: 220 });
}

function stopQr() {
  clearInterval(qrTimer);
  qrTimer = null;
}

async function pollQr() {
  const r = await api("/api/login/qr").catch(() => null);
  if (!r || !conn) return stopQr();
  if (r.state === "waiting" && r.url !== conn.url) { conn.url = r.url; drawQr(r.url); }
  else if (r.state === "done") { stopQr(); await connected(); }
  else if (r.state === "password") { stopQr(); conn.step = "password"; render(); }
  else if (r.state !== "waiting") { stopQr(); toast(r.error || "QR-код устарел, попробуйте ещё раз"); conn = null; render(); }
}

async function connected() {
  conn = null;
  toast("Аккаунт подключён ✅ Теперь настройте промт");
  await load();
  const last = S.accounts[S.accounts.length - 1];
  if (last) { editId = last.id; render(); }
}

async function loadAdmin() {
  [A, U] = await Promise.all([api("/api/admin/data"), api("/api/admin/users?search=" + encodeURIComponent(userSearch))]);
  render();
}

function collectPlans() {
  return $$(".plan-row").map((row) => ({
    id: row.dataset.pid ? +row.dataset.pid : null,
    title: row.querySelector(".p_title").value,
    days: +row.querySelector(".p_days").value,
    price: +row.querySelector(".p_price").value,
    replies: +row.querySelector(".p_replies").value,
    active: row.querySelector(".p_active").checked,
  }));
}

// ---------- действия ----------

const ACT = {
  async tab(el) {
    tab = el.dataset.tab;
    editId = null;
    render();
    if (tab === "admin") await loadAdmin();
    if (tab === "mod") await loadMod();
    if (tab === "leads") await loadLeads();
  },
  async connect(el) {
    stopQr();
    if (conn) await api("/api/login/cancel", "POST").catch(() => {});
    tab = "accounts";
    editId = null;
    conn = { mode: el.dataset.mode, step: el.dataset.mode === "qr" ? "qr" : "phone" };
    render();
    if (conn.mode === "qr") {
      try {
        conn.url = (await api("/api/login/qr", "POST")).url;
      } catch (e) {
        conn = null;
        render();
        throw e;
      }
      render();
      qrTimer = setInterval(pollQr, 2000);
    }
  },
  async cancelConnect() {
    stopQr();
    conn = null;
    render();
    await api("/api/login/cancel", "POST").catch(() => {});
  },
  async sendPhone() {
    await api("/api/login/phone", "POST", { phone: $("#phone").value });
    conn.step = "code";
    render();
  },
  async sendCode() {
    const r = await api("/api/login/code", "POST", { code: $("#code").value });
    if (r.need_password) { conn.step = "password"; render(); } else await connected();
  },
  async sendPassword() {
    await api("/api/login/password", "POST", { password: $("#password").value });
    await connected();
  },
  async toggle(el) {
    const a = await api(`/api/accounts/${el.dataset.id}`, "PATCH", { enabled: el.checked });
    S.accounts = S.accounts.map((x) => (x.id === a.id ? a : x));
    toast(a.enabled ? "Нейросеть включена" : "Нейросеть выключена");
    setTimeout(load, 3000);
  },
  edit(el) {
    editId = +el.dataset.id;
    render();
    window.scrollTo(0, 0);
  },
  back() {
    editId = null;
    render();
  },
  async template() {
    if (await ask("Заменить текущий промт шаблоном? Несохранённый текст пропадёт.")) $("#e_persona").value = S.persona_template;
  },
  async save() {
    const a = await api(`/api/accounts/${editId}`, "PATCH", {
      persona_name: $("#e_name").value,
      main_username: $("#e_main").value,
      persona: $("#e_persona").value,
      proxy: $("#e_proxy").value,
      settings: {
        working_hours: [+$("#e_h1").value, +$("#e_h2").value],
        timezone: $("#e_tz").value,
        reply_delay: [+$("#e_d1").value || 0, +$("#e_d2").value || 0],
        max_reply_chars: +$("#e_max").value || 0,
        reply_to_contacts: $("#e_contacts").checked,
        pause_on_manual: $("#e_pause").checked,
        manual_pause_minutes: +$("#e_pause_min").value || 0,
        stop_word: $("#e_stop").value,
        start_word: $("#e_start").value,
        followup_hours: +$("#e_followup").value || 0,
        followup_window: [+$("#e_fw1").value || 0, +$("#e_fw2").value || 24],
        media_channel: $("#e_channel").value,
        reply_unread: $("#e_unread").checked,
        unread_hours: +$("#e_unread_h").value || 48,
      },
    });
    S.accounts = S.accounts.map((x) => (x.id === a.id ? a : x));
    toast("Сохранено ✅");
  },
  async remove() {
    if (!(await ask("Отключить аккаунт? Нейросеть перестанет отвечать, сеанс будет завершён."))) return;
    await api(`/api/accounts/${editId}`, "DELETE");
    editId = null;
    toast("Аккаунт отключён");
    await load();
  },
  slots(el) {
    slots = Math.min(+S.settings.max_slots_per_user || 5, Math.max(1, slots + +el.dataset.d));
    render();
  },
  prov(el) {
    provider = el.dataset.id;
    render();
  },
  async buy(el) {
    const r = await api("/api/buy", "POST", { plan_id: +el.dataset.id, slots, provider });
    openLink(r.link);
    toast("После оплаты тариф включится автоматически в течение минуты");
  },
  async buySlot() {
    const r = await api("/api/buy_slot", "POST", { provider });
    openLink(r.link);
    toast("После оплаты аккаунт добавится автоматически");
  },
  async resetBg() {
    await api("/api/admin/image/background", "DELETE");
    toast("Стандартный фон");
    await load();
    await loadAdmin();
  },
  openDoc(el) {
    const url = `${location.origin}/${el.dataset.doc}`;
    if (tg) tg.openLink(url); else window.open(url, "_blank");
  },
  consentCheck(el) {
    $("#consent_btn").disabled = !el.checked;
  },
  async modFind() {
    modSearch = $("#mod_search").value;
    await loadMod();
  },
  async modFlag(el) {
    modFlagged = el.checked;
    await loadMod();
  },
  async modLeads(el) {
    const id = +el.dataset.id;
    if (modLeads[id]) return;
    modLeads[id] = await api(`/api/admin/accounts/${id}/leads`);
    const box = $(`#leads_${id}`);
    if (box) box.innerHTML = modLeads[id].length
      ? modLeads[id].map((l) => `<p><b>${esc(l.client)}</b> · ${fmtDate(l.created_at)}<br>${esc(l.summary)}</p>`).join("") : "Пока никого.";
  },
  async modBlock(el) {
    const id = el.dataset.id;
    if (!(await ask("Отключить этот аккаунт? Нейросеть перестанет на нём работать, владелец получит уведомление."))) return;
    await api(`/api/admin/accounts/${id}`, "POST", { blocked: true, reason: $(`#reason_${id}`).value });
    toast("Аккаунт отключён");
    await loadMod();
  },
  async modUnblock(el) {
    await api(`/api/admin/accounts/${el.dataset.id}`, "POST", { blocked: false });
    toast("Аккаунт разблокирован");
    await loadMod();
  },
  async modDelete(el) {
    if (!(await ask("Удалить аккаунт? Сеанс в Telegram будет завершён, настройки удалятся. Это нельзя отменить."))) return;
    await api(`/api/admin/accounts/${el.dataset.id}`, "DELETE");
    toast("Аккаунт удалён");
    await loadMod();
  },
  async syncChannel() {
    const r = await api(`/api/accounts/${editId}/media/sync`, "POST");
    await load();
    toast(`Из канала загружено заготовок: ${r.count}`);
  },
  async delMedia(el) {
    if (!(await ask("Удалить заготовку?"))) return;
    await api(`/api/accounts/${editId}/media/${el.dataset.id}`, "DELETE");
    await load();
    toast("Удалено");
  },
  async startTrial() {
    if (!(await ask("Включить пробный период? Его можно активировать только один раз."))) return;
    await api("/api/trial", "POST");
    await load();
    toast("Пробный период активирован 🎉 Подключите аккаунт");
  },
  async accept() {
    await api("/api/accept", "POST");
    await load();
    toast("Добро пожаловать!");
  },
  async saveSettings() {
    const body = {};
    $$("[id^=s_]").forEach((el) => (body[el.id.slice(2)] = el.value));
    await api("/api/admin/settings", "PUT", body);
    toast("Настройки сохранены");
    await load();
    await loadAdmin();
  },
  async applyBot() {
    await api("/api/admin/apply_bot", "POST");
    toast("Имя и описание бота обновлены");
  },
  addPlan() {
    A.plans = collectPlans();
    A.plans.push({ id: null, title: "Новый тариф", days: 30, price: 10, replies: 5000, active: true });
    render();
  },
  delPlan(el) {
    A.plans = collectPlans();
    A.plans.splice(+el.dataset.i, 1);
    render();
  },
  async savePlans() {
    await api("/api/admin/plans", "PUT", collectPlans());
    toast("Тарифы сохранены");
    await load();
    await loadAdmin();
  },
  async searchUsers() {
    userSearch = $("#u_search").value;
    U = await api("/api/admin/users?search=" + encodeURIComponent(userSearch));
    render();
  },
  async userApply(el) {
    const id = el.dataset.id;
    const slotsVal = $(`#us_${id}`).value;
    const x = await api(`/api/admin/users/${id}`, "POST", {
      add_days: +$(`#ud_${id}`).value || 0,
      add_replies: +$(`#ur_${id}`).value || 0,
      slots: slotsVal ? +slotsVal : null,
    });
    U = U.map((u) => (u.id === x.id ? x : u));
    render();
    toast("Готово");
  },
  async userBan(el) {
    const cur = U.find((u) => u.id === +el.dataset.id);
    const x = await api(`/api/admin/users/${cur.id}`, "POST", { is_banned: !cur.is_banned });
    U = U.map((u) => (u.id === x.id ? x : u));
    render();
  },
};

document.addEventListener("click", async (e) => {
  const el = e.target.closest("[data-act]");
  if (!el || !ACT[el.dataset.act]) return;
  if (el.tagName === "BUTTON") el.disabled = true;
  try {
    await ACT[el.dataset.act](el);
  } catch (err) {
    toast(err.message);
    if (el.type === "checkbox") el.checked = !el.checked;
  } finally {
    if (el.isConnected) el.disabled = false;
  }
});

document.addEventListener("change", async (e) => {
  const mediaFor = e.target.dataset?.media;
  if (mediaFor && e.target.files[0]) {
    const fd = new FormData();
    fd.append("file", e.target.files[0]);
    fd.append("purpose", $("#m_purpose").value);
    fd.append("topic", $("#m_topic").value);
    try {
      toast("Загружаю…");
      await api(`/api/accounts/${mediaFor}/media`, "POST", fd);
      await load();
      toast("Заготовка добавлена");
    } catch (err) {
      toast(err.message);
    }
    return;
  }
  const kind = e.target.dataset?.upload;
  if (!kind || !e.target.files[0]) return;
  const fd = new FormData();
  fd.append("file", e.target.files[0]);
  try {
    toast("Загружаю…");
    await api(`/api/admin/image/${kind}`, "POST", fd);
    toast(kind === "logo" ? "Логотип обновлён" : "Фон обновлён");
    await load();
    await loadAdmin();
  } catch (err) {
    toast(err.message);
  }
});

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && S && !editId && !conn && tab !== "admin") load();
});

load();
