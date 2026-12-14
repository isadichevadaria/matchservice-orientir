// Общие функции веб-клиента: обращение к REST API, сессия, навигация, форматирование
const API = {
  token: () => localStorage.getItem("token"),
  user: () => JSON.parse(localStorage.getItem("user") || "null"),
  save(data) { localStorage.setItem("token", data.token); localStorage.setItem("user", JSON.stringify(data.user)); },
  logout() { localStorage.removeItem("token"); localStorage.removeItem("user"); location.href = "/index.html"; },
  async call(method, url, body) {
    const multipart = body instanceof FormData;
    const headers = multipart ? {} : { "Content-Type": "application/json" };
    if (API.token()) headers.Authorization = "Bearer " + API.token();
    const resp = await fetch(url, { method, headers, body: body ? (multipart ? body : JSON.stringify(body)) : undefined });
    if (resp.status === 401 && API.token()) { API.logout(); return; }
    const data = resp.status === 204 ? null : await resp.json().catch(() => null);
    if (!resp.ok) throw new Error(errorText(data) || ("Ошибка " + resp.status));
    return data;
  },
  get: (u) => API.call("GET", u), post: (u, b) => API.call("POST", u, b || {}),
  put: (u, b) => API.call("PUT", u, b), del: (u) => API.call("DELETE", u),
};

async function downloadCredential(id, name) {
  try {
    const response = await fetch(`/api/credentials/${id}/document`, {
      headers: { Authorization: "Bearer " + API.token() },
    });
    if (!response.ok) {
      const data = await response.json().catch(() => null);
      throw new Error(errorText(data) || "Не удалось загрузить документ");
    }
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url; link.download = name || "document";
    document.body.appendChild(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (err) { toast(err.message, "danger"); }
}

function credentialDownloadButton(c) {
  return c.file_name ? `<button type="button" class="btn btn-sm btn-link p-0" data-credential="${c.id}" data-filename="${esc(c.file_name)}"
    onclick="downloadCredential(Number(this.dataset.credential), this.dataset.filename)">Скачать: ${esc(c.file_name)}</button>` : "";
}

function credentialPeriod(c) {
  if (c.kind === "experience" && c.start_date) {
    const month = (value) => new Date(value).toLocaleDateString("ru-RU", {
      timeZone: "UTC", month: "long", year: "numeric",
    });
    return esc(month(c.start_date) + " — " + (c.is_current ? "настоящее время" : month(c.end_date)));
  }
  // Старый год сохраняется без предположений о начале или окончании работы.
  return c.year ? esc(c.year) : "";
}

function errorText(data) {
  if (!data || !data.detail) return "";
  if (typeof data.detail === "string") return data.detail;
  return data.detail.map(e => (e.msg || "").replace("Value error, ", "")).join("; ");
}

const LABELS = {
  psychologist: "Психолог", mentor: "Ментор",
  online: "Онлайн", offline: "Очно", both: "Онлайн и очно", any: "Любой",
  new: "Новая", accepted: "Принята", rejected: "Отклонена", cancelled: "Отменена",
  draft: "Черновик", pending: "На проверке", verified: "Проверен",
  topic: "Тема запроса", method: "Метод работы", area: "Направление", technology: "Технология", goal: "Карьерная задача",
  education: "Образование", training: "Повышение квалификации", experience: "Опыт работы",
};
const MEETING_FORMATS = { online: "Онлайн", offline: "Очно" };
const OFFLINE_CITY = "Москва";
const STATUS_CLASS = { new: "text-bg-warning", accepted: "text-bg-success", rejected: "text-bg-danger",
  cancelled: "text-bg-secondary", draft: "text-bg-secondary", pending: "text-bg-warning",
  verified: "text-bg-success" };
const CRIT_COLORS = { directions: "var(--c1)", extras: "var(--c2)", experience: "var(--c3)",
  price: "var(--c4)", availability: "var(--c5)" };
const CRIT_NAMES = { directions: "Направления", experience: "Опыт", price: "Стоимость", availability: "Доступность" };
const critName = (c, stype) => c === "extras" ? (stype === "mentor" ? "Карьерная задача" : "Метод работы") : CRIT_NAMES[c];
const num = (v, d = 1) => Number(v).toFixed(d).replace(".", ",");
const BRAND_MARK = `<svg width="30" height="30" viewBox="0 0 30 30" aria-hidden="true"><circle cx="15" cy="15" r="13" fill="none" stroke="#2d6cb0" stroke-width="2.5"/><path d="M15 4 L19 15 L15 13.2 L11 15 Z" fill="#e4704f"/><path d="M15 26 L11 15 L15 16.8 L19 15 Z" fill="#2d6cb0"/></svg>`;

// Все время в интерфейсе - московское, независимо от часового пояса браузера
const TZ = "Europe/Moscow";
const mskISODate = (d = new Date()) => new Intl.DateTimeFormat("sv-SE", { timeZone: TZ }).format(d);
const fmt = {
  money: (v) => Number(v).toLocaleString("ru-RU", { maximumFractionDigits: 0 }) + " ₽",
  date: (v) => new Date(v).toLocaleDateString("ru-RU", { timeZone: TZ, day: "2-digit", month: "2-digit", year: "numeric" }),
  dt: (v) => new Date(v).toLocaleString("ru-RU", { timeZone: TZ, weekday: "short", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) + " МСК",
  day: (v) => new Date(v).toLocaleDateString("ru-RU", { timeZone: TZ, weekday: "short", day: "numeric", month: "long" }),
  time: (v) => new Date(v).toLocaleTimeString("ru-RU", { timeZone: TZ, hour: "2-digit", minute: "2-digit" }),
  place: (p) => [p.district ? "р-н " + p.district : "", p.metro ? "м. " + p.metro : ""].filter(Boolean).join(", "),
  years: (n) => n + " " + (n % 10 === 1 && n % 100 !== 11 ? "год" : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100) ? "года" : "лет"),
};
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const badge = (status) => `<span class="status st-${status}">${LABELS[status] || status}</span>`;
const qs = (name) => new URLSearchParams(location.search).get(name);

function toast(message, kind = "success") {
  let box = document.getElementById("toastBox");
  if (!box) { box = document.createElement("div"); box.id = "toastBox"; box.className = "toast-container position-fixed bottom-0 end-0 p-3"; document.body.appendChild(box); }
  const el = document.createElement("div");
  el.className = `toast align-items-center text-bg-${kind} border-0`;
  el.innerHTML = `<div class="d-flex"><div class="toast-body">${esc(message)}</div><button class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast"></button></div>`;
  box.appendChild(el); new bootstrap.Toast(el, { delay: 3500 }).show();
}

function requireRole(...roles) {
  const u = API.user();
  if (!u || !roles.includes(u.role)) { location.href = "/login.html?next=" + encodeURIComponent(location.pathname + location.search); return null; }
  return u;
}

function renderNav(active) {
  const u = API.user();
  const showSupport = u && u.role !== "admin";
  const links = [];
  if (!u || u.role === "client") links.push(["index.html", "Подбор"]);
  if (u && u.role === "client") links.push(["cabinet.html", "Мои заявки"]);
  if (u && u.role === "specialist") links.push(["specialist.html", "Кабинет специалиста"]);
  if (u && u.role === "admin") links.push(["admin.html", "Модерация"]);
  const nav = document.getElementById("nav");
  const main = document.querySelector("main");
  if (main && !main.id) main.id = "content";
  nav.innerHTML = `<a class="skip-link" href="#content">Перейти к содержанию</a>
  <header class="topbar"><nav class="navbar navbar-expand-md">
    <div class="container">
      <a class="brand me-4" href="/index.html">${BRAND_MARK}Ориентир</a>
      <button type="button" class="navbar-toggler" data-bs-toggle="collapse" data-bs-target="#navMain" aria-controls="navMain" aria-expanded="false" aria-label="Меню"><span class="navbar-toggler-icon"></span></button>
      <div class="collapse navbar-collapse" id="navMain">
        <ul class="navbar-nav me-auto gap-1">${links.map(([h, t]) => `<li class="nav-item"><a class="nav-link ${active === h ? "active" : ""}" href="/${h}">${t}</a></li>`).join("")}</ul>
        <div class="nav-actions">
          ${u ? `<span class="user-name d-none d-lg-inline me-2">${esc(u.full_name)}</span>
                 ${showSupport ? '<button class="btn btn-sm btn-quiet" data-bs-toggle="modal" data-bs-target="#supportModal">Поддержка</button>' : ""}
                 <button class="btn btn-sm btn-quiet" onclick="API.logout()">Выйти</button>`
              : `<a class="btn btn-sm btn-primary" href="/login.html">Войти</a>`}
        </div>
      </div>
    </div>
  </nav></header>`;
  if (showSupport) document.body.insertAdjacentHTML("beforeend", `
  <div class="modal fade" id="supportModal" tabindex="-1"><div class="modal-dialog"><form class="modal-content" id="supportForm">
    <div class="modal-header"><h5 class="modal-title">Обращение в поддержку</h5><button type="button" class="btn-close" data-bs-dismiss="modal"></button></div>
    <div class="modal-body"><input class="form-control mb-2" name="subject" placeholder="Тема" required minlength="3">
      <textarea class="form-control" name="message" rows="4" placeholder="Опишите вопрос" required minlength="5"></textarea></div>
    <div class="modal-footer"><button class="btn btn-primary">Отправить обращение</button></div></form></div></div>`);
  const sf = document.getElementById("supportForm");
  if (sf) sf.onsubmit = async (e) => {
    e.preventDefault();
    try { await API.post("/api/support", Object.fromEntries(new FormData(sf))); sf.reset();
      bootstrap.Modal.getInstance(document.getElementById("supportModal")).hide(); toast("Обращение отправлено"); }
    catch (err) { toast(err.message, "danger"); }
  };
}

function ruler(criteria, withScale = false) {
  const segs = criteria.map(c => `<span title="${esc(c.title)}: ${num(c.points)} б." style="width:${c.points}%;background:${CRIT_COLORS[c.criterion]}"></span>`).join("");
  const label = "Вклад критериев: " + criteria.map(c => `${c.title} ${num(c.points)}`).join(", ");
  return `<div class="ruler" role="img" aria-label="${esc(label)}">${segs}</div>` +
    (withScale ? `<div class="ruler-scale"><span>0</span><span>25</span><span>50</span><span>75</span><span>100</span></div>` : "");
}
function breakdown(criteria, stype) {
  return `<div class="breakdown">${criteria.map(c => `<span><i class="swatch" style="background:${CRIT_COLORS[c.criterion]}"></i>${critName(c.criterion, stype)} <b>${num(c.points)}</b></span>`).join("")}</div>`;
}
const scoreBar = (criteria) => ruler(criteria);

const formatBadge = (f) => `<span class="fmt-badge fmt-${f}">${MEETING_FORMATS[f] || f}</span>`;

// Состояние встречи после принятия заявки: оплата -> ссылка (онлайн) или адрес (очно)
function meetingState(a, role) {
  if (a.status !== "accepted") return "";
  if (a.payment_status !== "paid_demo")
    return role === "client" ? `<button class="btn btn-sm btn-primary mb-1" onclick="openPay(${a.id})">Подтвердить статус оплаты</button><br>`
                             : `<div class="small-muted mb-1">Ожидается подтверждение статуса оплаты</div>`;
  const paymentStatus = `<div class="small text-success mb-1">Статус оплаты подтвержден</div>`;
  if (a.meeting_format === "online")
    return `${paymentStatus}<a class="btn btn-sm btn-primary mb-1" href="${esc(a.meeting_link)}">Открыть встречу</a><br>`;
  if (a.meeting_address)
    return `${paymentStatus}<div class="address-box mb-2"><span class="small-muted">Адрес встречи</span><b>${esc(a.meeting_address)}</b>
      ${role === "specialist" ? `<button type="button" class="btn btn-sm btn-link p-0" onclick="openAddress(${a.id})">Изменить адрес</button>` : ""}</div>`;
  return paymentStatus + (role === "client" ? `<span class="status st-waiting mb-1">Ожидается адрес</span><br>`
                                            : `<button class="btn btn-sm btn-primary mb-1" onclick="openAddress(${a.id})">Указать адрес</button><br>`);
}
