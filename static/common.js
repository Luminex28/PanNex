const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const inr = (n) => "₹" + Math.round(n).toLocaleString("en-IN");
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const inrx = (n) => "₹" + Number(n).toLocaleString("en-IN", { maximumFractionDigits: 2 });
const engineLabel = (e) => (e === "gemini" ? "Gemini AI" : "Built-in rules");

// Line icons from the sprite in _icons.html
const ico = (name, cls = "ico") => `<svg class="${cls}" aria-hidden="true"><use href="#i-${name}"/></svg>`;

// Category look: one line icon each. Icons share one quiet style (see .cat-ico); the colour is only used in charts.
const CAT = {
  "Food & Dining": ["utensils", "#B8964A"], "Groceries": ["cart", "#004225"], "Transport": ["car", "#5B6770"],
  "Shopping": ["bag", "#7A2E2A"], "Bills & Utilities": ["zap", "#4A4A4A"], "Entertainment": ["film", "#8A6A1F"],
  "Education": ["book-open", "#5E8B6E"], "Health": ["pill", "#6B7B2E"], "Other": ["dots", "#A08C6A"],
};
Object.assign(CAT, window.CATEGORY_META || {});   // the user's own categories: [icon name, colour]
const catIcon = (name, cls = "icon") => `<span class="${cls} cat-ico" aria-hidden="true">${ico((CAT[name] || CAT.Other)[0])}</span>`;
const COLOR_NAMES = { "#004225": "Racing green", "#5E8B6E": "Sage", "#6B7B2E": "Olive", "#B8964A": "Champagne gold", "#8A6A1F": "Bronze",
  "#A08C6A": "Taupe", "#4A4A4A": "Graphite", "#7D8076": "Pewter", "#5B6770": "Slate", "#7A2E2A": "Oxblood" };
const colorName = (c) => COLOR_NAMES[String(c).toUpperCase()] || c;
const catColor = (name) => (CAT[name] || CAT.Other)[1];

async function api(path, opts = {}) {
  const res = await fetch(path, { ...opts, headers: { "Content-Type": "application/json", "X-BB": "1" } });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && data.auth_required) {
    location.href = "/app/login?next=" + encodeURIComponent(location.pathname);
    throw new Error("Please sign in.");
  }
  if (!res.ok) throw new Error(data.error || "Something went wrong");
  return data;
}

let toastTimer;
function toast(title, { sub = "", kind = "", action = null, ms } = {}) {
  ms = ms ?? (action ? 8000 : kind === "bad" ? 6000 : 4200);   // an Undo needs time to reach; errors need time to read
  const t = $("#toast"), btn = $("button", t);
  t.className = kind; $(".msg", t).innerHTML = `${esc(title)}${sub ? `<small>${esc(sub)}</small>` : ""}`;
  $(".dot", t).innerHTML = ico(kind === "bad" || kind === "warn" ? "alert" : "check");
  btn.hidden = !action;
  if (action) { btn.textContent = action.label; btn.onclick = () => { clearTimeout(toastTimer); t.classList.remove("show"); action.run(); }; }
  void t.offsetWidth; t.classList.add("show");
  const hide = () => { clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove("show"), ms); };
  hide();
  // hovering or focusing the toast keeps it open (the Undo button must not vanish under the pointer)
  t.onmouseenter = t.onfocusin = () => clearTimeout(toastTimer);
  t.onmouseleave = t.onfocusout = hide;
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

// Voice input. Chrome/Edge use their built-in speech recognition. Elsewhere (the desktop app, Firefox, Safari)
// the mic records a short clip, tap again to stop, and the server transcribes it with Gemini.
// onText(text, review): review is true for recorded clips, which should be shown for checking, not submitted straight away.
function setupMic(btn, onText, onFail) {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (SR && !window.DESKTOP) {
    const rec = new SR(); rec.lang = "en-IN"; rec.interimResults = false;
    rec.onresult = (e) => onText(e.results[0][0].transcript);
    rec.onend = () => btn.classList.remove("recording");
    rec.onerror = () => { btn.classList.remove("recording"); onFail && onFail(); };
    btn.onclick = () => { btn.classList.add("recording"); try { rec.start(); } catch (_) {} };
    return;
  }
  if (!window.MediaRecorder || !navigator.mediaDevices?.getUserMedia) { btn.hidden = true; return; }
  let rec = null, timer = null;
  const stop = () => { clearTimeout(timer); if (rec && rec.state !== "inactive") rec.stop(); };
  btn.onclick = async () => {
    if (rec && rec.state === "recording") return stop();
    if (!window.AI_LIVE) return toast("Voice input needs a Gemini API key", { kind: "warn", sub: window.DESKTOP ? "Add your key on the Account page." : "Type it instead." });
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
    catch (_) { return toast("Microphone not available", { kind: "bad", sub: "Check that a mic is connected and allowed." }); }
    const chunks = [];
    rec = new MediaRecorder(stream);
    rec.ondataavailable = (e) => e.data.size && chunks.push(e.data);
    rec.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());
      btn.classList.remove("recording"); btn.disabled = true;
      try {
        const blob = new Blob(chunks, { type: (rec.mimeType || "audio/webm").split(";")[0] });
        const res = await fetch("/api/transcribe", { method: "POST", body: blob, headers: { "Content-Type": blob.type, "X-BB": "1" } });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || "");
        onText(data.text, true);  // recorded: the caller shows the text for checking instead of acting on it
      } catch (e) { e.message ? toast(e.message, { kind: "bad" }) : onFail && onFail(); }
      finally { btn.disabled = false; rec = null; }
    };
    rec.start(); btn.classList.add("recording");
    toast("Listening… tap the mic again when you're done", { ms: 3000 });
    timer = setTimeout(stop, 30000);
  };
}

if ("serviceWorker" in navigator) window.addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => {}));

// Show / hide button (eye) on every password field, so people can check what they typed
function addPasswordToggles(root = document) {
  for (const input of root.querySelectorAll("input[type=password]:not([data-eye])")) {
    input.dataset.eye = "1";
    const wrap = document.createElement("div");
    wrap.className = "pw-wrap";
    input.replaceWith(wrap);
    const btn = document.createElement("button");
    btn.type = "button"; btn.className = "pw-eye";
    btn.setAttribute("aria-label", "Show password"); btn.setAttribute("aria-pressed", "false");
    btn.innerHTML = ico("eye");
    btn.onclick = () => {
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      btn.innerHTML = ico(show ? "eye-off" : "eye");
      btn.setAttribute("aria-label", show ? "Hide password" : "Show password");
      btn.setAttribute("aria-pressed", String(show));
      input.focus({ preventScroll: true });
      const end = input.value.length; try { input.setSelectionRange(end, end); } catch (_) {}
    };
    wrap.append(input, btn);
    input.form?.addEventListener("submit", () => { if (input.type === "text") btn.click(); });  // never submit while shown
  }
}
addPasswordToggles();

// "Get the desktop app": only in the browser on Windows or Linux, the systems PanNex ships for. Points at the right file
// from the latest GitHub release (looked up once per tab), else at the download page.
(function desktopDownload() {
  const links = $$(".get-desktop");
  if (!links.length || window.DESKTOP || matchMedia("(display-mode: standalone)").matches) return;
  const ua = navigator.userAgent;
  if (/Android|iPhone|iPad|CrOS/i.test(ua)) return;
  const os = /Windows/i.test(ua) ? "windows" : /Linux|X11/i.test(ua) ? "linux" : "";
  if (!os) return;
  const label = os === "windows" ? "Download for Windows" : "Download for Linux";
  const show = (href) => links.forEach((a) => {
    if (href) a.href = href;
    a.hidden = false;
    a.title = label;
    a.setAttribute("aria-label", label);
    const span = $("[data-dl-label]", a);
    if (span) span.textContent = label;
  });
  show();
  if (os !== "windows") return;   // Linux has three formats (.pacman, .deb, AppImage): the download page helps pick one
  const KEY = "pannex-dl-win";
  const cached = sessionStorage.getItem(KEY);
  if (cached) return show(cached);
  fetch("https://api.github.com/repos/Luminex28/PanNex/releases/latest")
    .then((r) => (r.ok ? r.json() : Promise.reject()))
    .then((rel) => {
      const asset = rel.assets.find((x) => /^PanNex-Portable-.*\.exe$/.test(x.name));
      if (asset) { sessionStorage.setItem(KEY, asset.browser_download_url); show(asset.browser_download_url); }
    })
    .catch(() => {});
})();

// Demo accounts: "Reset sample data" in the banner
$("#demo-reset")?.addEventListener("click", async () => {
  if (!confirm("Reset the demo? Everything you changed is replaced with fresh sample data.")) return;
  try { await api("/api/reset-demo", { method: "POST" }); location.reload(); } catch (e) { toast(e.message, { kind: "bad" }); }
});
