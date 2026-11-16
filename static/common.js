const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const inr = (n) => "₹" + Math.round(n).toLocaleString("en-IN");
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const inrx = (n) => "₹" + Number(n).toLocaleString("en-IN", { maximumFractionDigits: 2 });
const engineLabel = (e) => (e === "gemini" ? "Gemini" : "Rule-based");

// Category look: SF-style system colours + emoji glyphs
const CAT = {
  "Food & Dining": ["🍜", "#ff9500"], "Groceries": ["🛒", "#34c759"], "Transport": ["🚕", "#007aff"],
  "Shopping": ["🛍️", "#ff2d55"], "Bills & Utilities": ["💡", "#ffb400"], "Entertainment": ["🎬", "#af52de"],
  "Education": ["📚", "#5856d6"], "Health": ["💊", "#ff3b30"], "Other": ["✨", "#8e8e93"],
};
Object.assign(CAT, window.CATEGORY_META || {});   // the user's own categories: [icon, colour]
const catIcon = (name, cls = "icon") => {
  const [g, c] = CAT[name] || CAT.Other;
  return `<span class="${cls}" style="background:color-mix(in srgb, ${c} 18%, transparent)" aria-hidden="true">${g}</span>`;
};
const catColor = (name) => (CAT[name] || CAT.Other)[1];

async function api(path, opts = {}) {
  const res = await fetch(path, { ...opts, headers: { "Content-Type": "application/json", "X-BB": "1" } });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && data.auth_required) {
    location.href = "/login?next=" + encodeURIComponent(location.pathname);
    throw new Error("Please sign in.");
  }
  if (!res.ok) throw new Error(data.error || "Something went wrong");
  return data;
}

let toastTimer;
function toast(title, { sub = "", kind = "", action = null, ms = 4200 } = {}) {
  const t = $("#toast"), btn = $("button", t);
  t.className = kind; $(".msg", t).innerHTML = `${esc(title)}${sub ? `<small>${esc(sub)}</small>` : ""}`;
  $(".dot", t).textContent = kind === "bad" ? "!" : kind === "warn" ? "!" : "✓";
  btn.hidden = !action;
  if (action) { btn.textContent = action.label; btn.onclick = () => { clearTimeout(toastTimer); t.classList.remove("show"); action.run(); }; }
  void t.offsetWidth; t.classList.add("show");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove("show"), ms);
  if (navigator.vibrate) navigator.vibrate(kind === "bad" ? [20, 40, 20] : 12);
}

function ring(pct, status, size = 148, sw = 14) {
  const r = (size - sw) / 2, c = 2 * Math.PI * r, p = Math.min(Math.max(pct, 0), 100) / 100;
  return `<svg viewBox="0 0 ${size} ${size}"><circle class="bg" cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke-width="${sw}"/>
    <circle class="fg ${status}" cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke-width="${sw}" stroke-linecap="round"
      stroke-dasharray="${c}" stroke-dashoffset="${c * (1 - p)}"/></svg>`;
}

const monthLabel = (m) => new Date(m + "-01T00:00:00").toLocaleDateString("en-IN", { month: "long", year: "numeric" });
function shiftMonth(m, d) { const [y, mo] = m.split("-").map(Number); const dt = new Date(y, mo - 1 + d, 1); return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}`; }
const curMonth = () => new Date().toLocaleDateString("en-CA").slice(0, 7);
function monthNav(el, state, onChange) {
  const draw = () => {
    el.innerHTML = `<button aria-label="Previous month">‹</button><span>${monthLabel(state.month)}</span><button aria-label="Next month" ${state.month >= curMonth() ? "disabled" : ""}>›</button>`;
    const [prev, next] = $$("button", el);
    prev.onclick = () => { state.month = shiftMonth(state.month, -1); draw(); onChange(); };
    next.onclick = () => { state.month = shiftMonth(state.month, 1); draw(); onChange(); };
  };
  draw();
}

// Browser speech-to-text (Chrome/Edge). onText receives the transcript.
function setupMic(btn, onText, onFail) {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) { btn.hidden = true; return; }
  const rec = new SR(); rec.lang = "en-IN"; rec.interimResults = false;
  rec.onresult = (e) => onText(e.results[0][0].transcript);
  rec.onend = () => btn.classList.remove("recording");
  rec.onerror = () => { btn.classList.remove("recording"); onFail && onFail(); };
  btn.onclick = () => { btn.classList.add("recording"); try { rec.start(); } catch (_) {} };
}

if ("serviceWorker" in navigator) window.addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => {}));
