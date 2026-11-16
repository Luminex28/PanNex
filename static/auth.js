let mode = new URLSearchParams(location.search).get("mode") === "signup" ? "signup" : "login";
const form = $("#auth-form"), errEl = $("#auth-err"), okEl = $("#auth-ok");
const next = (() => { const n = new URLSearchParams(location.search).get("next") || "/"; return n.startsWith("/") && !n.startsWith("//") ? n : "/"; })();

function setMode(m) {
  mode = m;
  $$("#mode button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.m === (m === "forgot" ? "login" : m)));
  $("#auth-go").textContent = { login: "Sign in", signup: "Create account", forgot: "Send reset link" }[m];
  form.password.autocomplete = m === "login" ? "current-password" : "new-password";
  form.password.hidden = m === "forgot"; form.password.required = m !== "forgot";
  $("#pw-hint").hidden = m !== "signup"; $("#forgot-link").hidden = m !== "login";
  errEl.hidden = true; okEl.hidden = true;
}
$("#forgot-link").onclick = () => setMode("forgot");
$("#mode").addEventListener("click", (e) => { const b = e.target.closest("[data-m]"); if (b) setMode(b.dataset.m); });

async function go(path, body) {
  errEl.hidden = true;
  try { await api(path, { method: "POST", body: JSON.stringify(body || {}) }); location.href = next; }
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
  go(mode === "login" ? "/api/auth/login" : "/api/auth/signup", { email: form.email.value, password: form.password.value });
});
$("#guest").onclick = () => go("/api/auth/guest");
setMode(mode);
