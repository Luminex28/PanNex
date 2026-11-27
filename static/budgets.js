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

api("/api/budgets").then((b) => { budgets = b; draw(); });

// ---------- savings goals ----------
function goalHtml(g) {
  const sub = g.done ? "Goal reached" : `${inr(g.remaining)} to go${g.monthly_needed ? ` · about ${inr(g.monthly_needed)}/month` : ""}${g.days_left != null && g.days_left > 0 ? ` · ${g.days_left} days left` : ""}`;
  return `<div class="goal" data-g="${g.id}"><div class="top"><b>${esc(g.name)}</b><span class="amt">${inr(g.saved)} / ${inr(g.target)}</span></div>
    <div class="track"><div class="fill" style="width:${g.pct}%"></div></div>
    <div class="muted small">${sub}</div>
    <div class="plan-out" hidden></div>
    <div class="top" style="justify-content:flex-end"><button class="btn small primary" data-plan>Savings plan</button><button class="btn small" data-add>+ Add savings</button><button class="btn small danger" data-del aria-label="Delete goal">Delete</button></div></div>`;
}
async function loadGoals() {
  const gs = await api("/api/goals");
  $("#goals").innerHTML = gs.map(goalHtml).join("") || `<div class="empty">No goals yet. Add one below.</div>`;
}
$("#goals").addEventListener("click", async (e) => {
  const card = e.target.closest("[data-g]"); if (!card) return;
  const id = card.dataset.g;
  try {
    if (e.target.closest("[data-plan]")) { return showPlan(card, id); }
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
    <button class="btn small danger" data-del aria-label="Delete ${esc(r.description)}">${ico("x")}</button></div>`).join("") || `<div class="empty">No recurring bills yet.</div>`;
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

// ---------- custom categories ----------
let pickIcon = null, pickColor = null;
async function loadCategories() {
  const d = await api("/api/categories");
  $("#custom-cats").innerHTML = d.custom.map((c) => `<div class="li" data-name="${esc(c.name)}">${catIcon(c.name)}
    <span class="txt"><span class="t">${esc(c.name)}</span><span class="s">Custom category</span></span>
    <button class="btn small danger" data-del aria-label="Delete ${esc(c.name)}">Delete</button></div>`).join("")
    || `<div class="empty">No custom categories yet. The nine built-in ones are always available.</div>`;
  $("#icon-grid").innerHTML = d.icons.map((i) => `<button type="button" class="pick" aria-pressed="false" data-i="${i}" aria-label="Icon ${i}">${ico(i)}</button>`).join("");
  $("#color-grid").innerHTML = d.colors.map((c) => `<button type="button" class="swatch" aria-pressed="false" data-c="${c}" style="background:${c}" aria-label="Colour ${c}"></button>`).join("");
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
$("#income").addEventListener("change", () => saveIncome().catch((e) => toast(e.message, { kind: "bad" })));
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
