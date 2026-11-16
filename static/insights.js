const state = { month: curMonth() };
monthNav($("#mn"), state, load);

function donut(cats, total) {
  const r = 70, c = 2 * Math.PI * r; let off = 0;
  const arcs = cats.filter((x) => x.spent > 0).map((x) => {
    const len = (x.spent / total) * c, seg = `<circle cx="90" cy="90" r="${r}" fill="none" stroke="${catColor(x.category)}" stroke-width="22"
      stroke-dasharray="${Math.max(len - 2, 0)} ${c}" stroke-dashoffset="${-off}"><title>${esc(x.category)} ${inr(x.spent)}</title></circle>`;
    off += len; return seg;
  }).join("");
  return `<svg viewBox="0 0 180 180"><circle cx="90" cy="90" r="${r}" fill="none" stroke="var(--fill)" stroke-width="22"/>${arcs}</svg>
    <div class="mid"><b>${inr(total)}</b><span>total spent</span></div>`;
}

async function load() {
  const s = await api("/api/summary?month=" + state.month);
  $("#sub").textContent = `${s.txn_count} expenses`;
  const empty = s.total_spent === 0;
  $("#empty-ins").hidden = !empty;
  $("#empty-ins-text").textContent = s.is_current ? "Add a few expenses and your spending patterns will appear here." : "No expenses were logged in this month.";
  for (const id of ["charts", "trend-card", "whatif-card"]) $("#" + id).hidden = empty;
  if (empty) { $("#ai-card").hidden = true; return; }
  const cats = s.categories.filter((c) => c.spent > 0);
  $("#donut").innerHTML = s.total_spent ? donut(cats, s.total_spent) : "";
  $("#legend").innerHTML = cats.length ? cats.map((c) =>
    `<div><i style="background:${catColor(c.category)}"></i>${esc(c.category)}<b>${inr(c.spent)}</b></div>`).join("") : `<p class="muted">No spending this month.</p>`;

  const max = Math.max(...s.daily.map((d) => d.amount), 1);
  $("#bars").innerHTML = s.daily.map((d) =>
    `<div class="b ${d.amount ? "" : "zero"} ${d.date === s.today ? "today" : ""}" data-d="${d.date}" data-a="${d.amount}" style="height:${Math.max(3, (d.amount / max) * 100)}%"></div>`).join("");
  $("#readout").textContent = `Peak day ${inr(max)}`;

  const ch = s.change_vs_last_month_pct;
  $("#trend").innerHTML = s.prev_month_total
    ? `<div style="display:flex;gap:28px;flex-wrap:wrap">
        <div class="metric"><div class="k">This month</div><div class="v">${inr(s.total_spent)}</div></div>
        <div class="metric"><div class="k">Last month (full)</div><div class="v">${inr(s.prev_month_total)}</div></div>
        <div class="metric"><div class="k">Same point last month</div><div class="v ${ch > 0 ? "over" : ""}">${ch == null ? "–" : (ch > 0 ? "↑ " : "↓ ") + Math.abs(ch) + "%"}</div></div></div>`
    : `<p class="muted">No data for the previous month.</p>`;

  $("#ai-card").hidden = !s.is_current;
  if (s.is_current) loadInsights(false);
}

async function loadInsights(force) {
  $("#insights").innerHTML = `<p class="muted">Analysing your spending…</p>`;
  try {
    const r = await api("/api/insights" + (force ? "?refresh=1" : ""));
    $("#engine").textContent = engineLabel(r.engine);
    $("#insights").innerHTML = `<h3>Spending patterns</h3><ul>${r.insights.map((i) => `<li>${esc(i)}</li>`).join("")}</ul>
      <h3>Savings suggestions</h3><ul>${r.tips.map((i) => `<li>${esc(i)}</li>`).join("")}</ul>`;
  } catch (e) { $("#insights").innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
}
$("#refresh").onclick = () => loadInsights(true);
$("#bars").addEventListener("click", (e) => {
  const b = e.target.closest(".b"); if (!b) return;
  $$("#bars .b").forEach((x) => x.classList.toggle("sel", x === b));
  $("#readout").textContent = `${new Date(b.dataset.d + "T00:00:00").toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" })} · ${inr(b.dataset.a)}`;
});
load();

// ---- what-if ----
let wiTimer;
async function whatIf() {
  const cat = $("#wi-cat").value, pct = $("#wi-pct").value; $("#wi-val").textContent = pct;
  try {
    const r = await api(`/api/what-if?category=${encodeURIComponent(cat)}&pct=${pct}`);
    const within = r.new_projected <= r.budget_total;
    $("#wi-out").innerHTML = `<div class="big">${inr(r.monthly_saving)} <span class="muted small" style="font-weight:400">saved per month at your pace</span></div>
      <div>${inr(r.rest_of_month_saving)} for the rest of this month</div>
      <div class="muted">Projected month-end ${inr(r.projected)} → <b style="color:var(--label)">${inr(r.new_projected)}</b> · ${within ? "within" : "still over"} your ${inr(r.budget_total)} budget</div>`;
  } catch (e) { $("#wi-out").textContent = e.message; }
}
$("#wi-cat").onchange = whatIf; $("#wi-pct").oninput = () => { clearTimeout(wiTimer); wiTimer = setTimeout(whatIf, 120); };
whatIf();
