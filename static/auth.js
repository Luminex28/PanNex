let mode = new URLSearchParams(location.search).get("mode") === "signup" ? "signup" : "login";
const form = $("#auth-form"), errEl = $("#auth-err"), okEl = $("#auth-ok");
// Only ever go back to a page on this site: "/\evil.com" and similar tricks resolve to another origin and are dropped.
const next = (() => {
  const n = new URLSearchParams(location.search).get("next") || "/app";
  try { const u = new URL(n, location.origin); return n.startsWith("/") && u.origin === location.origin ? u.pathname + u.search + u.hash : "/app"; }
  catch (_) { return "/app"; }
})();

const COPY = {
  login: ["Welcome back", "Sign in to see your budgets and spending.", "Sign in"],
  signup: ["Create your account", "Free. Just your name, email and a password.", "Create account"],
  forgot: ["Reset your password", window.GOOGLE_CLIENT_ID ? "We'll email you a link to choose a new one. If your account uses a Google email, you can also just continue with Google below." : "We'll email you a link to choose a new one.", "Send reset link"],
};
function setMode(m) {
  mode = m;
  const tab = m === "forgot" ? "login" : m;
  $$("#mode [role=tab]").forEach((b) => { const on = b.dataset.m === tab; b.setAttribute("aria-selected", on); b.tabIndex = on ? 0 : -1; });
  $("#auth-card").dataset.mode = m;
  form.setAttribute("aria-labelledby", "tab-" + tab);
  const [title, sub, go] = COPY[m];
  $("#auth-title").textContent = title; $("#auth-sub").textContent = sub; $("#auth-go").textContent = go;
  $("#auth-perks").hidden = m !== "signup";
  form.name.hidden = m !== "signup"; form.name.required = m === "signup";
  form.password.autocomplete = m === "login" ? "current-password" : "new-password";
  form.password.closest(".pw-wrap").hidden = m === "forgot"; form.password.required = m !== "forgot";
  if (form.password.type === "text") form.password.parentElement.querySelector(".pw-eye").click();  // hide again when switching
  $("#pw-hint").hidden = m !== "signup"; $("#forgot-link").hidden = m !== "login" || !window.CAN_RESET; $("#back-login").hidden = m !== "forgot";
  errEl.hidden = true; okEl.hidden = true;
}
$("#back-login").onclick = () => setMode("login");
// Arrow keys move between the two tabs (standard tab-list keyboard behaviour)
$("#mode").addEventListener("keydown", (e) => {
  if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
  const next = mode === "signup" ? "login" : "signup"; setMode(next); $(`#tab-${next}`).focus();
});
$("#forgot-link").onclick = () => setMode("forgot");
$("#mode").addEventListener("click", (e) => { const b = e.target.closest("[data-m]"); if (b) setMode(b.dataset.m); });

async function go(path, body) {
  errEl.hidden = true;
  try { const r = await api(path, { method: "POST", body: JSON.stringify(body || {}) }); location.href = r && r.password_cleared ? "/app/account?pw=cleared" : next; }
  catch (e) { errEl.textContent = e.message; errEl.hidden = false; }
}
form.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (mode === "forgot") {
    errEl.hidden = true;
    try {
      const r = await api("/api/auth/forgot", { method: "POST", body: JSON.stringify({ email: form.email.value }) });
      okEl.textContent = r.message; okEl.hidden = false;
    } catch (err) { errEl.textContent = err.message; errEl.hidden = false; }
    return;
  }
  go(mode === "login" ? "/api/auth/login" : "/api/auth/signup",
     { email: form.email.value, password: form.password.value, ...(mode === "signup" ? { name: form.name.value } : {}) });
});
$("#guest").onclick = () => go("/api/auth/guest");

// "Continue with Google" (website only, when GOOGLE_CLIENT_ID is set). Google's verified email signs you in to the
// account with that email, so it also recovers an account whose password you forgot.
if (window.GOOGLE_CLIENT_ID) {
  const s = document.createElement("script");
  s.src = "https://accounts.google.com/gsi/client"; s.async = true;
  s.onload = () => {
    google.accounts.id.initialize({ client_id: window.GOOGLE_CLIENT_ID, ux_mode: "popup",
      callback: (r) => go("/api/auth/google", { credential: r.credential }) });
    const w = Math.min(400, $("#g-wrap").parentElement.clientWidth);
    $("#g-wrap").hidden = false;
    google.accounts.id.renderButton($("#g-btn"), { type: "standard", theme: matchMedia("(prefers-color-scheme: dark)").matches ? "filled_black" : "outline",
      size: "large", text: "continue_with", shape: "pill", width: w, logo_alignment: "center" });
  };
  document.head.appendChild(s);
}
setMode(mode);
