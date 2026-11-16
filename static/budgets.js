let budgets = {}; const timers = {};
const STEP = 500;
function total() { $("#total").textContent = `${inr(Object.values(budgets).reduce((a, b) => a + b, 0))} per month in total`; }
function draw() {
  $("#rows").innerHTML = window.CATEGORIES.map((c) => `<div class="li">${catIcon(c)}<span class="txt"><span class="t">${esc(c)}</span></span>
    <span class="stepper" data-c="${esc(c)}"><button data-s="-1" aria-label="Decrease ${esc(c)}">−</button>
    <input type="number" inputmode="numeric" min="0" step="100" value="${Math.round(budgets[c] || 0)}" aria-label="${esc(c)} budget">
    <button data-s="1" aria-label="Increase ${esc(c)}">+</button></span></div>`).join("");
  total();
}
function save(c, v) {
  budgets[c] = v; total(); clearTimeout(timers[c]);
  timers[c] = setTimeout(async () => {
    try { await api("/api/budgets", { method: "PUT", body: JSON.stringify({ [c]: v }) }); toast("Saved", { ms: 1200 }); }
    catch (e) { toast(e.message, { kind: "bad" }); }
  }, 500);
}
$("#rows").addEventListener("click", (e) => {
  const b = e.target.closest("[data-s]"); if (!b) return;
  const wrap = b.closest(".stepper"), input = $("input", wrap);
  const v = Math.max(0, (Number(input.value) || 0) + Number(b.dataset.s) * STEP); input.value = v; save(wrap.dataset.c, v);
});
$("#rows").addEventListener("change", (e) => { if (e.target.matches("input")) { const v = Math.max(0, Number(e.target.value) || 0); e.target.value = v; save(e.target.closest(".stepper").dataset.c, v); } });

// ---------- account + voice ----------
let me = null;
function voiceUrls() { const o = location.origin + "/api/voice/"; return [`${o}log?token=${me.voice_token}`, `${o}query?token=${me.voice_token}`]; }
async function loadMe() {
  me = await api("/api/me");
  const [log, query] = voiceUrls(); $("#url-log").textContent = log; $("#url-query").textContent = query;
  const row = (t, s, id, cls = "") => `<button class="li ${cls}" id="${id}" style="width:100%;text-align:left"><span class="txt"><span class="t">${t}</span>${s ? `<span class="s">${s}</span>` : ""}</span></button>`;
  $("#acct").innerHTML = (me.is_guest
    ? `<div class="li"><span class="txt"><span class="t">Demo account</span><span class="s">Sample data. Create an account to keep your changes.</span></span></div>`
      + row("Create account", "Keeps your current data", "signup") + row("Reload sample data", "Replaces everything in this demo", "reset", "danger-row") + row("Sign out and delete demo", "", "logout")
    : `<div class="li"><span class="txt"><span class="t">${esc(me.email)}</span><span class="s">Signed in</span></span></div>`
      + row("Sign out", "", "logout") + row("Delete account", "Permanently removes your data", "delete", "danger-row"));
}
$("#acct").addEventListener("click", async (e) => {
  const id = e.target.closest("button.li")?.id; if (!id) return;
  try {
    if (id === "signup") location.href = "/login?mode=signup";
    else if (id === "logout") { if (!me.is_guest || confirm("Signing out deletes this demo account and its data. Continue?")) { await api("/api/auth/logout", { method: "POST" }); location.href = "/login"; } }
    else if (id === "reset") {
      if (!confirm("Reload the sample data? Your changes will be replaced.")) return;
      await api("/api/reset-demo", { method: "POST" }); budgets = await api("/api/budgets"); draw(); loadGoals(); loadRecurring(); toast("Sample data reloaded");
    } else if (id === "delete") {
      const pw = prompt("Enter your password to permanently delete your account and all its data:");
      if (pw === null) return;
      await api("/api/me", { method: "DELETE", body: JSON.stringify({ password: pw }) }); location.href = "/login";
    }
  } catch (err) { toast(err.message, { kind: "bad" }); }
});
$("#copy-log").onclick = () => navigator.clipboard?.writeText(voiceUrls()[0]).then(() => toast("Copied", { ms: 1200 }));
$("#copy-query").onclick = () => navigator.clipboard?.writeText(voiceUrls()[1]).then(() => toast("Copied", { ms: 1200 }));
$("#new-token").onclick = async () => {
  if (!confirm("Create a new token? Your Bolna tools will stop working until you paste the new URLs.")) return;
  await api("/api/me/voice-token", { method: "POST" }); loadMe(); toast("New token created");
};
loadMe();
api("/api/budgets").then((b) => { budgets = b; draw(); });

// ---------- savings goals ----------
function goalHtml(g) {
  const sub = g.done ? "Goal reached 🎉" : `${inr(g.remaining)} to go${g.monthly_needed ? ` · about ${inr(g.monthly_needed)}/month` : ""}${g.days_left != null && g.days_left > 0 ? ` · ${g.days_left} days left` : ""}`;
  return `<div class="goal" data-g="${g.id}"><div class="top"><b>${esc(g.name)}</b><span class="amt">${inr(g.saved)} / ${inr(g.target)}</span></div>
    <div class="track"><div class="fill" style="width:${g.pct}%"></div></div>
    <div class="muted small">${sub}</div>
    <div class="top" style="justify-content:flex-end"><button class="btn small" data-add>+ Add savings</button><button class="btn small danger" data-del aria-label="Delete goal">Delete</button></div></div>`;
}
async function loadGoals() {
  const gs = await api("/api/goals");
  $("#goals").innerHTML = gs.map(goalHtml).join("") || `<div class="empty">No goals yet. Add one below.</div>`;
}
$("#goals").addEventListener("click", async (e) => {
  const card = e.target.closest("[data-g]"); if (!card) return;
  const id = card.dataset.g;
  try {
    if (e.target.closest("[data-add]")) {
      const v = Number(prompt("How much did you put aside? (₹)"));
      if (v) { await api(`/api/goals/${id}/contribute`, { method: "POST", body: JSON.stringify({ amount: v }) }); toast("Savings added", { ms: 1500 }); }
    } else if (e.target.closest("[data-del]")) {
      if (!confirm("Delete this goal?")) return;
      await api("/api/goals/" + id, { method: "DELETE" });
    } else return;
    loadGoals();
  } catch (err) { toast(err.message, { kind: "bad" }); }
});
$("#goal-form").addEventListener("submit", async (e) => {
  e.preventDefault(); const f = e.target;
  try {
    await api("/api/goals", { method: "POST", body: JSON.stringify({ name: f.name.value, target: Number(f.target.value), deadline: f.deadline.value || null }) });
    f.reset(); toast("Goal added", { ms: 1500 }); loadGoals();
  } catch (err) { toast(err.message, { kind: "bad" }); }
});
$("#goal-form [name=deadline]").min = new Date(Date.now() + 864e5).toLocaleDateString("en-CA");

// ---------- recurring bills ----------
async function loadRecurring() {
  const rs = await api("/api/recurring");
  $("#recurring").innerHTML = rs.map((r) => `<div class="li" data-r="${r.id}">${catIcon(r.category)}
    <span class="txt"><span class="t">${esc(r.description)}</span><span class="s">${inr(r.amount)} · day ${r.day} of every month</span></span>
    <button class="switch" role="switch" aria-checked="${!!r.active}" aria-label="Active" data-toggle></button>
    <button class="btn small danger" data-del aria-label="Delete ${esc(r.description)}">✕</button></div>`).join("") || `<div class="empty">No recurring bills yet.</div>`;
}
$("#recurring").addEventListener("click", async (e) => {
  const row = e.target.closest("[data-r]"); if (!row) return;
  try {
    if (e.target.closest("[data-toggle]")) {
      const on = e.target.closest("[data-toggle]").getAttribute("aria-checked") !== "true";
      await api("/api/recurring/" + row.dataset.r, { method: "PUT", body: JSON.stringify({ active: on }) });
    } else if (e.target.closest("[data-del]")) { await api("/api/recurring/" + row.dataset.r, { method: "DELETE" }); }
    else return;
    loadRecurring();
  } catch (err) { toast(err.message, { kind: "bad" }); }
});
$("#rec-form").addEventListener("submit", async (e) => {
  e.preventDefault(); const f = e.target;
  try {
    await api("/api/recurring", { method: "POST", body: JSON.stringify({ description: f.description.value, amount: Number(f.amount.value), day: Number(f.day.value), category: f.category.value }) });
    f.reset(); toast("Recurring bill added", { ms: 1500 }); loadRecurring();
  } catch (err) { toast(err.message, { kind: "bad" }); }
});
loadGoals(); loadRecurring();
