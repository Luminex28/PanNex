$("#today").textContent = new Date().toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "long" });

function row(r) {
  return `<div class="li">${catIcon(r.category)}<span class="txt"><span class="t">${esc(r.description)}</span><span class="s">${esc(r.category)} · ${esc(r.date)}</span></span><span class="amt">${inr(r.amount)}</span></div>`;
}

async function load() {
  const [s, rows] = await Promise.all([api("/api/summary"), api("/api/expenses?limit=5")]);
  const fresh = s.txn_count === 0 && !s.prev_month_total;  // brand-new account: show onboarding instead of empty charts
  $("#welcome").hidden = !fresh;
  for (const id of ["hero", "top-sec", "recent-sec"]) $("#" + id).hidden = fresh;
  if (fresh) return false;
  const pct = s.budget_total ? Math.round((s.total_spent / s.budget_total) * 100) : 0;
  const status = pct > 100 ? "over" : pct >= 80 ? "warn" : "";
  const overPace = s.projected > s.budget_total;
  const ch = s.change_vs_last_month_pct;
  $("#hero").innerHTML = `
    <div class="ring">${ring(pct, status)}<div class="mid"><b>${pct}%</b><span>of budget used</span></div></div>
    <div class="metrics">
      <div class="metric"><div class="k">Spent this month</div><div class="v">${inr(s.total_spent)}</div>
        <div class="k">${ch == null ? "No data for last month" : `${ch > 0 ? "↑" : "↓"} ${Math.abs(ch)}% vs same point last month`}</div></div>
      <div class="metric"><div class="k">${s.remaining < 0 ? "Over budget by" : "Left to spend"}</div><div class="v ${s.remaining < 0 ? "over" : ""}">${inr(Math.abs(s.remaining))}</div></div>
      <div class="metric"><div class="k">Projected month-end</div><div class="v ${overPace ? "over" : ""}" style="font-size:20px">${inr(s.projected)}</div></div>
    </div>`;
  $("#alerts").innerHTML = s.alerts.map((a) => `<div class="alert ${a.level}" role="alert"><span>${a.level === "over" ? "⛔️" : "⚠️"}</span><span>${esc(a.message)}</span></div>`).join("");
  const top = s.categories.filter((c) => c.spent > 0).slice(0, 3);
  $("#top").innerHTML = top.map((c) => `<div class="li">${catIcon(c.category)}<span class="txt"><span class="t">${esc(c.category)}</span>
      <div class="track" style="margin-top:6px"><div class="fill ${c.status === "over" ? "over" : c.status === "warn" ? "warn" : ""}" style="width:${Math.min(100, c.pct || 0)}%"></div></div></span>
      <span class="amt">${inr(c.spent)}</span></div>`).join("") || `<div class="empty">No spending yet this month.</div>`;
  $("#recent").innerHTML = rows.map(row).join("") || `<div class="empty">Nothing logged yet.</div>`;
  return true;
}
load().then((hasData) => { if (hasData) loadExtras(); else loadGoalsOnly(); });

async function loadExtras() {
  try {
    const [w, goals] = await Promise.all([api("/api/weekly"), api("/api/goals")]);
    $("#weekly-text").textContent = w.text; $("#weekly-engine").textContent = engineLabel(w.engine); $("#weekly").hidden = false;
    $("#goals").innerHTML = goals.map((g) => `<div class="goal"><div class="top"><b>${esc(g.name)}</b><span class="amt">${inr(g.saved)} / ${inr(g.target)}</span></div>
      <div class="track"><div class="fill" style="width:${g.pct}%"></div></div>
      <span class="muted small">${g.done ? "Goal reached 🎉" : `${inr(g.remaining)} to go${g.monthly_needed ? ` · about ${inr(g.monthly_needed)}/month` : ""}`}</span></div>`).join("");
    $("#goals-sec").hidden = !goals.length;
  } catch (_) { /* optional cards: ignore failures */ }
}
async function loadGoalsOnly() {
  try {
    const goals = await api("/api/goals");
    $("#goals").innerHTML = goals.map((g) => `<div class="goal"><div class="top"><b>${esc(g.name)}</b><span class="amt">${inr(g.saved)} / ${inr(g.target)}</span></div>
      <div class="track"><div class="fill" style="width:${g.pct}%"></div></div></div>`).join("");
    $("#goals-sec").hidden = !goals.length;
  } catch (_) {}
}

api("/api/flags").then((r) => {
  const serious = r.flags.filter((f) => f.severity !== "low");
  if (!serious.length) return;
  const a = $("#flag-alert"); a.hidden = false;
  a.innerHTML = `<span>🔎</span><span><b>${serious.length} unusual item${serious.length > 1 ? "s" : ""} to review</b><br><span class="small">${esc(serious[0].title)}</span></span>`;
}).catch(() => {});
