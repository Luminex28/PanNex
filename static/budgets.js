let budgets = {}; const timers = {};
const digits = (s) => Number(String(s).replace(/[^\d]/g, "")) || 0;   // "6,000" -> 6000
const STEP = 500;
function total() { $("#total").textContent = `· ${inr(Object.values(budgets).reduce((a, b) => a + b, 0))} a month in total`; }
function draw() {
  $("#rows").innerHTML = window.CATEGORIES.map((c) => `<div class="li">${catIcon(c)}<span class="txt"><span class="t">${esc(c)}</span>${spentLine(c)}</span>
    <span class="stepper" data-c="${esc(c)}"><button data-s="-1" aria-label="Decrease ${esc(c)}">−</button>
    <span class="cur" aria-hidden="true">₹</span><input type="text" inputmode="numeric" value="${Math.round(budgets[c] || 0).toLocaleString("en-IN")}" aria-label="${esc(c)} budget in rupees">
    <button data-s="1" aria-label="Increase ${esc(c)}">+</button></span></div>`).join("");
  total();
}
function save(c, v) {
  budgets[c] = v; total(); clearTimeout(timers[c]);
  const row = $(`.stepper[data-c="${CSS.escape(c)}"]`)?.closest(".li"), line = row && $(".limit-spent", row);
  if (line) line.outerHTML = spentLine(c);   // the over / close-to-limit note follows the new limit
  timers[c] = setTimeout(async () => {
    try { await api("/api/budgets", { method: "PUT", body: JSON.stringify({ [c]: v }) }); toast("Saved", { ms: 1200 }); }
    catch (e) { toast(e.message, { kind: "bad" }); }
  }, 500);
}
$("#rows").addEventListener("click", (e) => {
  const b = e.target.closest("[data-s]"); if (!b) return;
  const wrap = b.closest(".stepper"), input = $("input", wrap);
  const v = Math.max(0, digits(input.value) + Number(b.dataset.s) * STEP); input.value = v.toLocaleString("en-IN"); save(wrap.dataset.c, v);
});
$("#rows").addEventListener("change", (e) => { if (e.target.matches("input")) { const v = Math.max(0, digits(e.target.value)); e.target.value = v.toLocaleString("en-IN"); save(e.target.closest(".stepper").dataset.c, v); } });

// what has gone out this month, so a limit is never set blind
let spent = {};
function spentLine(c) {
  const x = spent[c]; if (!x || !x.spent) return `<span class="limit-spent">₹0 spent</span>`;
  const lim = budgets[c] || 0, cls = lim && x.spent > lim ? "over" : lim && x.spent >= lim * 0.8 ? "near" : "";
  return `<span class="limit-spent ${cls}">${inr(x.spent)} spent${cls === "over" ? `, ${inr(x.spent - lim)} over` : ""}</span>`;
}
Promise.all([api("/api/budgets"), api("/api/summary").catch(() => ({ categories: [] }))]).then(([b, s]) => {
  budgets = b; spent = Object.fromEntries(s.categories.map((x) => [x.category, x])); draw(); });

// ---------- savings goals ----------
function goalHtml(g) {
  const sub = g.done ? "Goal reached" : `${inr(g.remaining)} to go${g.monthly_needed ? ` · about ${inr(g.monthly_needed)}/month` : ""}${g.days_left != null && g.days_left > 0 ? ` · ${g.days_left} days left` : ""}`;
  return `<div class="goal" data-g="${g.id}"><div class="top"><b>${esc(g.name)}</b><span class="amt">${inr(g.saved)} / ${inr(g.target)}</span></div>
    <div class="track"><div class="fill" style="width:${g.pct}%"></div></div>
    <div class="muted small">${sub}</div>
    <div class="plan-out" hidden></div>
    <form class="goal-add" data-add-form hidden><input class="field" name="amount" type="number" inputmode="numeric" min="1" placeholder="Amount put aside ₹" aria-label="Amount put aside" required><button class="btn">Add</button></form>
    <div class="top goal-actions"><button class="btn small primary" data-add>+ Add savings</button><button class="btn small" data-plan>Savings plan</button><button class="btn small ghost-danger" data-del aria-label="Delete goal ${esc(g.name)}">Delete</button></div></div>`;
}
async function loadGoals() {
  const gs = await api("/api/goals");
  $("#goals").innerHTML = gs.map(goalHtml).join("") || `<div class="empty">No goals yet.</div>`;
}
$("#goals").addEventListener("click", async (e) => {
  const card = e.target.closest("[data-g]"); if (!card) return;
  const id = card.dataset.g;
  try {
    if (e.target.closest("[data-plan]")) { return showPlan(card, id); }
    if (e.target.closest("[data-add]")) {
      const f = $("[data-add-form]", card); f.hidden = !f.hidden; if (!f.hidden) f.amount.focus(); return;
    } else if (e.target.closest("[data-del]")) {
      if (!confirm("Delete this goal?")) return;
      await api("/api/goals/" + id, { method: "DELETE" });
    } else return;
    loadGoals(); loadSavings();
  } catch (err) { toast(err.message, { kind: "bad" }); }
});
$("#goals").addEventListener("submit", async (e) => {
  const f = e.target.closest("[data-add-form]"); if (!f) return;
  e.preventDefault();
  try {
    await api(`/api/goals/${f.closest("[data-g]").dataset.g}/contribute`, { method: "POST", body: JSON.stringify({ amount: Number(f.amount.value) }) });
    toast("Savings added", { sub: `${inr(Number(f.amount.value))} put towards this goal` }); loadGoals(); loadSavings();
  } catch (err) { toast(err.message, { kind: "bad" }); }
});
$("#goal-form").addEventListener("submit", async (e) => {
  e.preventDefault(); const f = e.target;
  try {
    await api("/api/goals", { method: "POST", body: JSON.stringify({ name: f.name.value, target: Number(f.target.value), deadline: f.deadline.value || null }) });
    f.reset(); $("#goal-add").open = false; toast("Goal added", { ms: 1500 }); loadGoals(); loadSavings();
  } catch (err) { toast(err.message, { kind: "bad" }); }
});
$("#goal-form [name=deadline]").min = new Date(Date.now() + 864e5).toLocaleDateString("en-CA");

// ---------- recurring bills ----------
async function loadRecurring() {
  const rs = await api("/api/recurring");
  $("#recurring").innerHTML = rs.map((r) => `<div class="li" data-r="${r.id}">${catIcon(r.category)}
    <span class="txt"><span class="t">${esc(r.description)}</span><span class="s">${inr(r.amount)} · day ${r.day} of every month</span></span>
    <button class="switch" role="switch" aria-checked="${!!r.active}" aria-label="Active" data-toggle></button>
    <button class="btn small danger" data-del aria-label="Delete ${esc(r.description)}">${ico("x")}</button></div>`).join("") || `<div class="empty">None yet. Rent, phone or subscriptions post themselves each month.</div>`;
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
    f.reset(); $("#rec-add").open = false; toast("Recurring bill added", { ms: 1500 }); loadRecurring();
  } catch (err) { toast(err.message, { kind: "bad" }); }
});
loadGoals(); loadRecurring();

// ---------- custom categories ----------
let pickIcon = null, pickColor = null;
async function loadCategories() {
  const d = await api("/api/categories");
  $("#custom-cats").innerHTML = d.custom.map((c) => `<div class="li" data-name="${esc(c.name)}">${catIcon(c.name)}
    <span class="txt"><span class="t">${esc(c.name)}</span><span class="s">Custom category</span></span>
    <button class="btn small danger" data-del aria-label="Delete ${esc(c.name)}">Delete</button></div>`).join("")
    || `<div class="empty">None yet. The nine built-in categories are always there.</div>`;
  $("#icon-grid").innerHTML = d.icons.map((i) => `<button type="button" class="pick" aria-pressed="false" data-i="${i}" aria-label="${i.replace(/-/g, " ")} icon">${ico(i)}</button>`).join("");
  $("#color-grid").innerHTML = d.colors.map((c) => `<button type="button" class="swatch" aria-pressed="false" data-c="${c}" style="background:${c}" aria-label="${esc(colorName(c))}" title="${esc(colorName(c))}"></button>`).join("");
  pickIcon = d.icons[0]; pickColor = d.colors[0];
  $("#icon-grid .pick").setAttribute("aria-pressed", "true"); $("#color-grid .swatch").setAttribute("aria-pressed", "true");
}
$("#icon-grid").addEventListener("click", (e) => { const b = e.target.closest("[data-i]"); if (!b) return; pickIcon = b.dataset.i; $$("#icon-grid .pick").forEach((x) => x.setAttribute("aria-pressed", x === b)); });
$("#color-grid").addEventListener("click", (e) => { const b = e.target.closest("[data-c]"); if (!b) return; pickColor = b.dataset.c; $$("#color-grid .swatch").forEach((x) => x.setAttribute("aria-pressed", x === b)); });
$("#cat-form").addEventListener("submit", async (e) => {
  e.preventDefault(); const f = e.target;
  try {
    await api("/api/categories", { method: "POST", body: JSON.stringify({ name: f.name.value, budget: Number(f.budget.value) || 0, icon: pickIcon, color: pickColor }) });
    toast("Category added", { ms: 1200 }); setTimeout(() => location.reload(), 400);   // reload so every picker on the page shows it
  } catch (err) { toast(err.message, { kind: "bad" }); }
});
$("#custom-cats").addEventListener("click", async (e) => {
  const row = e.target.closest("[data-name]"); if (!row || !e.target.closest("[data-del]")) return;
  if (!confirm(`Delete “${row.dataset.name}”? Its expenses move to Other.`)) return;
  try { await api("/api/categories/" + encodeURIComponent(row.dataset.name), { method: "DELETE" }); location.reload(); }
  catch (err) { toast(err.message, { kind: "bad" }); }
});
loadCategories();

// ---------- AI: suggested budget ----------
let suggestion = null;
api("/api/income").then((r) => { if (r.income) $("#income").value = Math.round(r.income); });
async function saveIncome() {
  const v = Number($("#income").value) || 0;
  await api("/api/income", { method: "PUT", body: JSON.stringify({ income: v }) });
}
$("#income").addEventListener("change", () => saveIncome().then(loadSavings).catch((e) => toast(e.message, { kind: "bad" })));

// ---------- savings: income minus spending, worked out for you ----------
const svMonth = (k) => new Date(k + "-01T00:00:00").toLocaleDateString("en-IN", { month: "short", year: "numeric" });
const signed = (n) => (n < 0 ? "−" : "") + inr(Math.abs(n));
function svRow(label, saved, rate, sub, est) {
  const w = Math.max(0, Math.min(rate, 40)) / 40 * 100;  // the track runs 0–40% of income; the marker sits at 20%
  return `<div class="sv-row${est ? " est" : ""}"><span class="sv-m">${esc(label)}<small>${esc(sub)}</small></span>
    <span class="sv-track" aria-hidden="true"><i style="width:${w}%"></i><b></b></span>
    <span class="sv-v ${saved < 0 ? "neg" : ""}">${signed(saved)}<small>${rate}% of income</small></span></div>`;
}
async function loadSavings() {
  let v; try { v = await api("/api/savings"); } catch (e) { $("#sv").innerHTML = `<p class="muted">${esc(e.message)}</p>`; return; }
  // Goal money is entered by the user, so it is shown apart from savings (which are worked out)
  const goals = v.goals_target ? `<a href="#goals-title" class="sv-goals">${ico("target")}<span><span><b>${inr(v.goals_saved)}</b> set aside in your goals</span><small>Added by you, separate from income − spending</small></span></a>` : "";
  if (!v.income) {
    $("#sv").innerHTML = `<div class="sv-empty">${ico("piggy")}<div><b>See your savings without doing the maths</b>
      <p class="muted small">Add your monthly take-home income and FinNex subtracts what you spend, every month.</p>
      <form class="formrow" id="sv-income" style="margin-top:10px"><input class="field" name="income" type="number" inputmode="numeric" min="1000" step="500" placeholder="Monthly take-home ₹" aria-label="Monthly take-home income" required>
      <button class="btn primary">Show my savings</button></form></div></div>${goals}`;
    $("#sv-income").onsubmit = async (e) => {
      e.preventDefault(); const n = Number(e.target.income.value);
      try { await api("/api/income", { method: "PUT", body: JSON.stringify({ income: n }) }); $("#income").value = n; loadSavings(); }
      catch (err) { toast(err.message, { kind: "bad" }); }
    };
    return;
  }
  const hit = v.this_month >= v.target, h = v.history;
  const basis = v.basis === "pace" ? "at your current pace" : `if ${svMonth(v.month).split(" ")[0]} is like a usual month`;
  const months = h.length >= 2 ? `<div class="sv-rows">${h.map((x) => svRow(svMonth(x.month), x.saved, x.rate, `Spent ${inr(x.spent)}`)).join("")}</div>
    <p class="muted small sv-note">Saved ${signed(v.total)} over ${h.length} months, about ${signed(v.average)} a month. The dashed line is 20% of income.</p>` : "";
  $("#sv").innerHTML = `
    <div class="sv-top">
      <div><span class="k">This month, estimated</span><b class="sv-big ${v.this_month < 0 ? "neg" : ""}">${v.this_month < 0 ? "−" : "~"}${inr(Math.abs(v.this_month))}</b>
        <span class="muted small">${v.rate}% of your ${inr(v.income)} income, ${basis}</span></div>
      <span class="badge ${hit ? "good" : "gold"}">${hit ? "On target" : `Aim: ${inr(v.target)}`}</span>
    </div>
    <div class="sv-stats">
      <div><span class="k">Spent so far</span><b>${inr(v.spent)}</b><span class="muted small">of ${inr(v.income)} income</span></div>
      <div><span class="k">Last month</span><b class="${(v.last_month ?? 0) < 0 ? "neg" : ""}">${v.last_month == null ? "–" : signed(v.last_month)}</b><span class="muted small">${v.last_month == null ? "No full month yet" : "Actually saved"}</span></div>
    </div>
    ${months}
    ${goals}`;
}
loadSavings();
// links such as /budgets#rec-form open the folded form they point at
{ const t = location.hash && document.querySelector(location.hash);
  if (t) { const d = t.closest("details"); if (d) d.open = true; setTimeout(() => t.scrollIntoView({ block: "start" }), 300); } }
$("#suggest").onclick = async () => {
  const b = $("#suggest"); b.disabled = true; b.textContent = "Thinking…";
  try {
    await saveIncome();
    suggestion = await api("/api/budget/suggest");
    $("#sg-engine").hidden = false; $("#sg-engine").textContent = engineLabel(suggestion.engine);
    $("#sg-engine").className = "pill" + (suggestion.engine === "gemini" ? " live" : "");
    $("#sg-summary").textContent = suggestion.summary;
    $("#sg-rows").innerHTML = suggestion.categories.map((c) => {
      const ch = c.change_pct, cur = budgets[c.category] || 0;
      return `<tr><td class="nowrap">${catIcon(c.category, "icon mini")}${esc(c.category)}<div class="muted small">${c.kind === "need" ? "Need" : "Want"} · now ${inr(cur)}</div></td>
        <td class="num" style="font-weight:400">${inr(c.avg)}</td>
        <td class="num">${inr(c.limit)}${ch != null && ch !== 0 ? `<div class="muted small" style="font-weight:400">${ch > 0 ? "+" : ""}${ch}%</div>` : ""}</td>
        <td class="reason">${esc(c.reason)}</td></tr>`;
    }).join("") + `<tr><td><b>Total</b></td><td class="num">${inr(suggestion.avg_total)}</td><td class="num">${inr(suggestion.total)}</td>
        <td class="reason">${suggestion.income ? `Leaves ${inr(Math.max(suggestion.savings, 0))} (${Math.max(suggestion.savings_pct, 0)}%) of your income to save.` : "Add your income above to aim for 20% savings."}</td></tr>`;
    $("#sg-out").hidden = false;
  } catch (e) { toast(e.message, { kind: "bad", ms: 5000 }); }
  finally { b.disabled = false; b.innerHTML = ico("sparkles") + " Suggest my budget"; }
};
$("#sg-close").onclick = () => { $("#sg-out").hidden = true; };
$("#sg-apply").onclick = async () => {
  if (!suggestion) return;
  const body = Object.fromEntries(suggestion.categories.map((c) => [c.category, c.limit]));
  try { budgets = await api("/api/budgets", { method: "PUT", body: JSON.stringify(body) }); draw(); $("#sg-out").hidden = true; toast("Budget updated", { sub: `${inr(suggestion.total)} a month in total` }); }
  catch (e) { toast(e.message, { kind: "bad" }); }
};

// ---------- AI: savings plan for a goal ----------
async function showPlan(card, id) {
  const out = $(".plan-out", card);
  if (!out.hidden) { out.hidden = true; return; }
  out.hidden = false; out.innerHTML = `<p class="muted small">Working out a plan…</p>`;
  try {
    const p = await api(`/api/goals/${id}/plan`);
    out.innerHTML = `<div class="plan-box"><p>${esc(p.text)}</p>
      ${p.cuts.length ? `<ul class="plan-cuts">${p.cuts.map((c) => `<li>${catIcon(c.category)}<span><b>${esc(c.category)}</b>: cut ${inr(c.cut)}/month · ${inr(c.avg)} → ${inr(c.new_limit)}</span></li>`).join("")}</ul>
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><button class="btn small primary" data-apply-plan>Set these as my budgets</button><span class="pill">${engineLabel(p.engine)}</span></div>` : ""}</div>`;
    const apply = $("[data-apply-plan]", out);
    if (apply) apply.onclick = async (ev) => {
      ev.stopPropagation();
      const body = Object.fromEntries(p.cuts.map((c) => [c.category, c.new_limit]));
      try { budgets = await api("/api/budgets", { method: "PUT", body: JSON.stringify(body) }); draw(); toast("Budgets updated for your goal"); }
      catch (err) { toast(err.message, { kind: "bad" }); }
    };
  } catch (e) { out.innerHTML = `<p class="muted small">${esc(e.message)}</p>`; }
}
