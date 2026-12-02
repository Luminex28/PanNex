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
        <div class="metric"><div class="k">Same point last month</div><div class="v ${ch > 0 ? "over" : ""}">${ch == null ? (s.is_current && s.days_elapsed < 7 ? `<span class="muted small" style="font-weight:400">Shown after the first week</span>` : "–") : (ch > 0 ? "↑ " : "↓ ") + Math.abs(ch) + "%"}</div></div></div>`
    : `<p class="muted">No data for the previous month.</p>`;

  $("#ai-card").hidden = !s.is_current;
  $("#report-link").href = "/report?month=" + state.month;
  $("#flags-card").hidden = $("#nw-row").hidden = $("#health-card").hidden = !s.is_current;
  if (s.is_current) { loadInsights(false); loadFlags(); loadHealth(); }
}

const FLAG_ICON = { outlier: "trending", category_spike: "chart", duplicate: "copy", subscription: "repeat", leak: "droplet" };
const FLAG_LABEL = { outlier: "Unusually large", category_spike: "Running high", duplicate: "Possible duplicate", subscription: "Subscription", leak: "Small leak" };
async function loadFlags() {
  try {
    const r = await api("/api/flags");
    $("#flag-count").textContent = r.flags.length ? `${r.flags.length} to review${r.flags.filter((f) => f.severity !== "low").length ? `, ${r.flags.filter((f) => f.severity !== "low").length} serious` : ""}` : "All clear";
    $("#flag-count").className = "pill" + (r.flags.some((f) => f.severity === "high") ? " over" : r.flags.length ? " warn" : " live");
    $("#flag-top").textContent = r.flags.length ? (r.flags.find((f) => f.severity !== "low") || r.flags[0]).title : "Nothing unusual in the last 30 days";
    $("#flags").innerHTML = r.flags.map((f) => `<div class="flag"><div class="top"><span class="sev ${f.severity}" title="${f.severity}"></span>
        <b>${FLAG_ICON[f.type] ? `<span class="flag-ic">${ico(FLAG_ICON[f.type])}</span>` : ""}${esc(f.title)}</b><span class="pill">${FLAG_LABEL[f.type] || ""}</span></div>
        <details><summary>Why was this flagged?</summary><p>${esc(f.why)}</p></details></div>`).join("")
      || `<div class="empty" style="padding:24px">Nothing unusual in the last 30 days.</div>`;
    const nw = r.needs_wants, t = nw.total || 1;
    $("#nw").innerHTML = nw.total ? `
      <div class="split" role="img" aria-label="Needs ${Math.round(nw.needs / t * 100)}%, wants ${nw.wants_pct}%">
        <div class="need" style="width:${nw.needs / t * 100}%"></div><div class="want" style="width:${nw.wants / t * 100}%"></div></div>
      <div class="split-legend"><span><i style="background:var(--seg-n)"></i>Needs <b>${inr(nw.needs)}</b></span>
        <span><i style="background:var(--want)"></i>Wants <b>${inr(nw.wants)}</b> (${nw.wants_pct}%)</span></div>
      <p class="muted small" style="margin-top:10px">${nw.guideline
        ? `50/30/20 guide for your ${inr(nw.income)} income: needs up to ${inr(nw.guideline.needs)}, wants up to ${inr(nw.guideline.wants)}, save ${inr(nw.guideline.savings)}. Wants are ${nw.wants_pct}% of what you've spent; the guide keeps them to about a third.`
        : `Needs are essentials (groceries, bills, transport, health, education); wants are the rest. Change how any category counts on the Plan page. <a href="/budgets">Add your income</a> to compare with the 50/30/20 guide.`}</p>
      <div class="muted small" style="margin-top:8px">${nw.categories.map((c) => `${esc(c.category)}: ${c.kind}`).join(" · ")}</div>`
      : `<p class="muted">No spending this month yet.</p>`;
  } catch (e) { $("#flags").innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
}
async function loadHealth() {
  try {
    const h = await api("/api/health-score");
    const st = h.score >= 70 ? "" : h.score >= 50 ? "warn" : "over";
    $("#health").innerHTML = `<div class="score"><div class="ring">${ring(h.score, st, 120, 12)}<div class="mid"><b>${h.score}</b><span>of 100</span></div></div>
      <div style="flex:1;min-width:160px"><div style="font-size:22px;font-weight:700">${esc(h.grade)}</div><p class="muted small" style="margin-top:4px">${esc(h.focus)}</p></div></div>
      <div class="parts">${h.parts.map((p) => `<div class="p"><div class="row"><span>${esc(p.name)}</span><span>${p.points}/${p.max}</span></div>
        <div class="track" style="margin-top:4px"><div class="fill ${p.points / p.max < .5 ? "over" : p.points / p.max < .8 ? "warn" : ""}" style="width:${p.points / p.max * 100}%"></div></div>
        <div class="s">${esc(p.why)}</div></div>`).join("")}</div>`;
  } catch (e) { $("#health").innerHTML = `<p class="muted">${esc(e.message)}</p>`; }
}

async function loadInsights(force) {
  $("#insights").innerHTML = `<p class="muted">Analysing your spending…</p>`;
  try {
    const [r, w] = await Promise.all([api("/api/insights" + (force ? "?refresh=1" : "")), api("/api/weekly").catch(() => null)]);
    $("#engine").textContent = engineLabel(r.engine);
    $("#insights").innerHTML = (w && w.text ? `<h2>This week</h2><p>${esc(w.text)}</p>` : "") + `<h2>Spending patterns</h2><ul>${r.insights.map((i) => `<li>${esc(i)}</li>`).join("")}</ul>
      <h2>Savings suggestions</h2><ul>${r.tips.map((i) => `<li>${esc(i)}</li>`).join("")}</ul>`;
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
    if (r.early) { $("#wi-out").innerHTML = `<div class="muted">The what-if works from this month's pace, which settles after the first week. Try it again in a few days.</div>`; return; }
    $("#wi-out").innerHTML = `<div class="big">${inr(r.monthly_saving)} <span class="muted small" style="font-weight:400">saved per month at your pace</span></div>
      <div>${inr(r.rest_of_month_saving)} for the rest of this month</div>
      <div class="muted">Projected month-end ${inr(r.projected)} → <b style="color:var(--label)">${inr(r.new_projected)}</b> · ${within ? "within" : "still over"} your ${inr(r.budget_total)} budget</div>`;
  } catch (e) { $("#wi-out").textContent = e.message; }
}
$("#wi-cat").onchange = whatIf; $("#wi-pct").oninput = () => { clearTimeout(wiTimer); wiTimer = setTimeout(whatIf, 120); };
whatIf();

// Unusual spending starts minimised; it opens when linked to directly (#flags-card) or if the user left it open
{
  const card = $("#flags-card");
  let open = location.hash === "#flags-card";
  try { open = open || localStorage.getItem("fx-unusual-open") === "1"; } catch (_) {}
  card.open = open;
  card.addEventListener("toggle", () => { try { localStorage.setItem("fx-unusual-open", card.open ? "1" : "0"); } catch (_) {} });
}
