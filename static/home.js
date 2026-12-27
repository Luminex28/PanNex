// PanNex Dashboard: KPI cards (balance, expenses, savings), spending pace chart, recent activity, pacing, unusual spending, bills.
const now = new Date();
$("#today").textContent = now.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
{
  const h = now.getHours(), name = $("#greet").dataset.name;
  const part = h < 5 ? "Good evening" : h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
  $("#greet").textContent = part + (name ? `, ${name}` : "");
}

const iso = (d) => d.toLocaleDateString("en-CA");
const dayShort = (s) => new Date(s + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short" });

let S = null, RECENT = [], prevDaily = [], range = "week", txCat = "All";

// ---------- spending pace chart ----------
function chartDays() {   // day-to-day spending only: rent and other fixed costs would dwarf every other day
  const daily = Object.fromEntries([...prevDaily, ...S.daily].map((d) => [d.date, d.variable ?? d.amount]));
  const today = new Date(S.today + "T00:00:00");
  if (range === "week") {  // Monday to Sunday of this week
    const mon = new Date(today); mon.setDate(today.getDate() - ((today.getDay() + 6) % 7));
    return Array.from({ length: 7 }, (_, i) => {
      const d = new Date(mon); d.setDate(mon.getDate() + i); const k = iso(d);
      return { date: k, label: d.toLocaleDateString("en-IN", { weekday: "short" }), amount: daily[k] ?? 0, future: d > today };
    });
  }
  const [y, m] = S.month.split("-").map(Number);
  return Array.from({ length: S.days_in_month }, (_, i) => {
    const d = new Date(y, m - 1, i + 1), k = iso(d);
    return { date: k, label: String(i + 1), amount: daily[k] ?? 0, future: d > today };
  });
}
function drawChart() {
  const days = chartDays(), cap = S.variable_budget ? S.variable_budget / S.days_in_month : 0;
  const max = Math.max(cap * 1.35, ...days.map((d) => d.amount), 1);
  $("#chart").innerHTML = days.map((d) => {
    const isToday = d.date === S.today;
    const cls = d.future ? "fut" : isToday ? "today" : cap && d.amount > cap ? "hot" : "";
    const h = d.future ? 8 : Math.max((d.amount / max) * 100, d.amount ? 2 : 1);
    return `<div class="col" title="${esc(dayShort(d.date))}: ${d.future ? "ahead" : inr(d.amount)}">${isToday && range === "week" ? `<span class="tip" style="bottom:calc(${h}% + 4px)">${inr(d.amount)}</span>` : ""}<div class="b ${cls}" style="height:${h}%"></div></div>`;
  }).join("") + (cap ? `<div class="cap" style="bottom:${(cap / max) * 100}%"><span>${inr(cap)}/day</span></div>` : "");
  $("#chart").style.gap = range === "week" ? "6%" : "3px";
  $("#chart-x").style.gap = range === "week" ? "6%" : "3px";
  $("#chart-x").innerHTML = days.map((d, i) => {
    const on = d.date === S.today;
    if (range === "month") return `<span class="${on ? "on" : ""}">${i === 0 || (i + 1) % 7 === 0 || on ? esc(d.label) : ""}</span>`;
    return `<span class="${on ? "on" : ""}">${esc(d.label)}<small>${d.future ? "&nbsp;" : inr(d.amount)}</small></span>`;
  }).join("");
  $("#chart").setAttribute("aria-label", `Daily spending ${range === "week" ? "this week" : "this month"}${cap ? `, against a daily budget of ${inr(cap)}` : ""}.`);
}
$("#range").addEventListener("click", (e) => {
  const b = e.target.closest("[data-r]"); if (!b || !S) return;
  range = b.dataset.r; $$("#range button").forEach((x) => x.setAttribute("aria-pressed", x === b)); drawChart();
});

// ---------- recent activity ----------
function drawRecent() {
  const rows = RECENT.filter((r) => txCat === "All" || r.category === txCat).slice(0, 6);
  $("#recent").innerHTML = rows.map((r) => `<div class="tx">${catIcon(r.category)}
      <div class="txt"><span class="t">${esc(r.description)}</span>
        <span class="m"><span>${esc(r.date === S.today ? "Today" : dayShort(r.date))}</span></span></div>
      <div class="r"><span class="amt">−${inr(r.amount)}</span></div></div>`).join("")
    || `<div class="empty" style="padding:28px 0">Nothing yet. <a href="/app/add">Add your first expense</a></div>`;
  $("#recent-count").textContent = `${S.txn_count} this month`;
}
$("#tx-filter").addEventListener("click", (e) => {
  const b = e.target.closest("[data-c]"); if (!b) return;
  txCat = b.dataset.c; $$("#tx-filter button").forEach((x) => x.setAttribute("aria-pressed", x === b)); drawRecent();
});

// ---------- main load ----------
async function load() {
  const [s, rows] = await Promise.all([api("/api/summary"), api("/api/expenses?limit=40")]);
  S = s; RECENT = rows;

  const daysLeft = s.days_in_month - s.days_elapsed;
  const ch = s.change_vs_last_month_pct;

  // KPI 1: balance = income minus what has gone out this month
  const cap = s.cap || s.budget_total;
  const pct = cap ? Math.round((s.total_spent / cap) * 100) : 0;
  const early = s.is_current && s.days_elapsed < 7;
  if (s.income) {
    const bal = s.income - s.total_spent;
    $("#k1-v").textContent = (bal < 0 ? "−" : "") + inr(Math.abs(bal));
    $("#k1-v").className = "kv " + (bal < 0 ? "neg" : "pos");
    $("#k1-badge").textContent = `${daysLeft} day${daysLeft === 1 ? "" : "s"} left`;
    const perDay = s.variable_budget ? Math.max(s.variable_budget - s.variable_spent, 0) / Math.max(daysLeft, 1) : 0;
    $("#k1-s").textContent = bal < 0 ? "Over your income" : s.fixed_due ? `${inr(s.fixed_due)} of bills still due` : perDay ? `${inr(perDay)} a day` : `of ${inr(s.income)}`;
  } else {
    $("#k1-v").innerHTML = `<small>Add your income</small>`;
    $("#k1-s").textContent = "On the Plan page";
    $("#k1-badge").hidden = true;
  }

  // KPI 2: expenses so far, against the spending cap
  $("#k2-v").textContent = inr(s.total_spent);
  if (cap) { const b = $("#k2-badge"); b.hidden = false; b.textContent = `${pct}% of cap`; b.className = "badge " + (pct > 100 ? "bad" : pct >= 80 ? "gold" : "good"); }
  $("#k2-s").innerHTML = early || ch == null ? "" : `<span class="badge ${ch > 0 ? "bad" : "good"}">${ch > 0 ? "↑" : "↓"} ${Math.abs(ch)}%</span> vs last month`;
  $("#k2-bar").style.width = Math.min(pct, 100) + "%";

  // chart
  const diff = s.projected - cap;
  const mon = new Date(s.today + "T00:00:00"); mon.setDate(mon.getDate() - ((mon.getDay() + 6) % 7));
  if (iso(mon).slice(0, 7) !== s.month) {  // this week started last month: fetch those days too
    try { const [y, m] = s.month.split("-").map(Number); const pm = `${m === 1 ? y - 1 : y}-${String(m === 1 ? 12 : m - 1).padStart(2, "0")}`; prevDaily = (await api(`/api/summary?month=${pm}`)).daily; } catch (_) {}
  }
  drawChart();
  const top = s.categories.filter((c) => c.spent > 0).slice(0, 3);

  // recent + filter tabs (All + the three biggest categories)
  $("#tx-filter").innerHTML = ["All", ...top.map((c) => c.category)].map((c) =>
    `<button aria-pressed="${c === "All"}" data-c="${esc(c)}">${esc(c === "All" ? "All" : c.split(" ")[0])}</button>`).join("");
  drawRecent();

  // pacing
  const note = $("#pace-note");
  // a few days in the pace says little yet; with nothing spent and the plan as the estimate there is nothing to say either
  note.hidden = (s.is_current && s.days_elapsed < 7) || Math.abs(diff) < 1 || !s.total_spent;
  note.className = "note " + (diff > 0 ? "bad" : "good");
  note.innerHTML = diff > 0 ? `${ico("alert")}<div><b class="t">Heading ${inr(diff)} over budget</b></div>`
    : `${ico("check-circle")}<div><b class="t">On track, about ${inr(-diff)} under budget</b></div>`;
  const overCats = s.categories.filter((c) => c.status === "over");   // same list as the alerts where a.level === "over"
  $("#alerts").innerHTML = s.alerts.filter((a) => a.level === "over").length && overCats.length
    ? overCats.slice(0, 2).map((c) => `<div class="alert over" role="alert">${ico("stop")}<span>${esc(c.category)}: ${inr(c.spent - c.budget)} over</span></div>`).join("") : "";
  return true;
}

// needs / wants split of what has been spent, drawn into the pacing bar
async function loadPacingSplit() {
  try {
    const r = await api("/api/flags");
    const nw = r.needs_wants, limit = S.cap || S.budget_total || 1, spent = S.total_spent;
    const scale = Math.max(limit, spent);
    const needs = nw.needs, wants = Math.max(spent - needs, 0);
    const within = Math.min(spent, limit), overAmt = Math.max(spent - limit, 0);
    const nIn = Math.min(needs, within), wIn = Math.max(within - nIn, 0);
    $("#pace-bar").innerHTML = `<i class="n" style="width:${(nIn / scale) * 100}%" title="Needs ${inr(needs)}"></i><i class="w" style="width:${(wIn / scale) * 100}%" title="Wants ${inr(wants)}"></i>${overAmt ? `<i class="o" style="width:${(overAmt / scale) * 100}%" title="Over budget ${inr(overAmt)}"></i>` : ""}`;
    drawUnusual(r.flags);
  } catch (_) { drawUnusual(null); }
}

// ---------- unusual spending: collapsed, opens in place, remembers the choice ----------
const FLAG_LABEL = { outlier: "Unusually large", category_spike: "Running high", duplicate: "Possible duplicate", subscription: "Subscription", leak: "Small leak" };
function drawUnusual(flags) {
  if (!flags) { $("#un-count").textContent = "–"; $("#un-top").textContent = "Not available right now"; return; }
  const serious = flags.filter((f) => f.severity !== "low");
  $("#un-count").textContent = flags.length ? `${flags.length}` : "0";
  $("#un-count").className = "badge " + (serious.length ? "bad" : "good");
  $("#un-top").textContent = flags.length ? (serious[0] || flags[0]).title : "Nothing unusual";
  $("#un-body").innerHTML = flags.slice(0, 5).map((f) => `<div class="uflag"><div class="row"><b>${esc(f.title)}</b><span class="badge ${f.severity === "high" ? "bad" : ""}">${FLAG_LABEL[f.type] || "Flag"}</span></div><p>${esc(f.why)}</p></div>`).join("")
    + (flags.length ? `<a class="more" href="/app/insights#flags-card">See all ${flags.length} on Insights ${ico("arrow-right")}</a>` : ``);
}
try { if (localStorage.getItem("fx-unusual-open") === "1") $("#unusual").open = true; } catch (_) {}
$("#unusual").addEventListener("toggle", (e) => { try { localStorage.setItem("fx-unusual-open", e.target.open ? "1" : "0"); } catch (_) {} });

// ---------- right column extras ----------
async function loadBills() {
  try {
    const bills = await api("/api/recurring"), t = new Date(S ? S.today + "T00:00:00" : Date.now());
    const next = (day) => {  // next date this bill posts, clamped to short months
      const make = (y, m) => new Date(y, m, Math.min(day, new Date(y, m + 1, 0).getDate()));
      const d = make(t.getFullYear(), t.getMonth());
      return d >= t ? d : make(t.getFullYear(), t.getMonth() + 1);
    };
    const up = bills.filter((b) => b.active !== 0).map((b) => ({ ...b, due: next(b.day) })).sort((a, b) => a.due - b.due).slice(0, 3);
    $("#bills").innerHTML = up.map((b) => `<div class="bill">${catIcon(b.category)}
        <div class="txt"><b>${esc(b.description)}</b><span>${b.due.toLocaleDateString("en-IN", { day: "numeric", month: "short" })}</span></div>
        <div class="r"><b>−${inr(b.amount)}</b></div></div>`).join("")
      || `<p class="bills-empty">None yet.</p>`;
  } catch (_) { $("#bills").innerHTML = `<p class="bills-empty">Not available right now.</p>`; }
}

// KPI 3: savings, worked out from income minus spending (details on the Plan page)
async function loadSavings() {
  try {
    const v = await api("/api/savings");
    const goal = v.goals_target ? `${inr(v.goals_saved)} in goals` : "";
    if (!v.income) {
      $("#k3-v").innerHTML = `<small>Add your income</small>`;
      $("#k3-s").textContent = "On the Plan page";
      $("#k3-badge").hidden = true; return;
    }
    $("#k3-v").textContent = (v.this_month < 0 ? "−" : "~") + inr(Math.abs(v.this_month));
    $("#k3-v").className = "kv " + (v.this_month < 0 ? "neg" : "pos");
    const hit = v.this_month >= v.target;
    $("#k3-badge").textContent = `${v.rate}% of income`; $("#k3-badge").className = "badge " + (hit ? "good" : "gold");
    $("#k3-s").textContent = goal || "Expected this month";
  } catch (_) { $("#k3-v").textContent = "–"; $("#k3-s").textContent = "Not available right now"; }
}

load().then(() => { loadPacingSplit(); loadBills(); loadSavings(); });

// Arriving from the welcome flow: the dashboard settles in, card by card
if (new URLSearchParams(location.search).has("welcome")) {
  document.body.classList.add("arrive");
  history.replaceState(null, "", "/app");
}

// Coming back to the app after a while: refresh the numbers (shared bills from your home may have arrived)
let hiddenAt = 0;
document.addEventListener("visibilitychange", () => {
  if (document.hidden) hiddenAt = Date.now();
  else if (Date.now() - hiddenAt > 15000) load().then(() => { loadPacingSplit(); loadBills(); loadSavings(); }).catch(() => {});
});
