// ---------- onboarding: divide the income into budgets as the user types ----------
let splitTimer, lastSplit = null;
function drawSplit(sp, saved) {
  const box = $("#ob-split");
  if (!sp) { box.hidden = true; return; }
  const pct = (n) => Math.round((n / sp.income) * 100);
  const group = (kind) => sp.categories.filter((c) => c.kind === kind).map((c) =>
    `<div class="split-row">${catIcon(c.category, "icon mini")}<span>${esc(c.category)}</span><b>${inr(c.limit)}</b></div>`).join("");
  box.innerHTML = `
    <div class="split-bar" aria-hidden="true"><i class="n" style="flex:${sp.needs}"></i><i class="w" style="flex:${sp.wants}"></i><i class="s" style="flex:${Math.max(sp.savings, 0)}"></i></div>
    <div class="split-sum"><span><i class="n"></i>Needs <b>${inr(sp.needs)}</b> ${pct(sp.needs)}%</span><span><i class="w"></i>Wants <b>${inr(sp.wants)}</b> ${pct(sp.wants)}%</span><span><i class="s"></i>Savings <b>${inr(sp.savings)}</b> ${pct(sp.savings)}%</span></div>
    <div class="split-cols"><div><div class="split-h">Needs</div>${group("need")}</div><div><div class="split-h">Wants</div>${group("want")}</div></div>
    <div class="split-actions">${saved
      ? `<span class="saved">${ico("check-circle")} Budgets set. Change any limit on the Plan page.</span><a class="btn small" href="/budgets">Open Plan</a>`
      : `<button class="btn small primary" id="ob-save">${ico("check")} Use these budgets</button><span class="muted small">You can change any of them later.</span>`}</div>`;
  box.hidden = false;
  const save = $("#ob-save");
  if (save) save.onclick = async () => {
    save.disabled = true;
    try {
      lastSplit = await api("/api/budget/split", { method: "POST", body: JSON.stringify({ income: sp.income, save: true }) });
      drawSplit(lastSplit, true);
      $("#step1-badge").innerHTML = ico("check"); $("#income-step").classList.add("done");
      toast("Budgets set from your income", { sub: `${inr(lastSplit.needs + lastSplit.wants)} a month, ${inr(lastSplit.savings)} to save` });
    } catch (e) { toast(e.message, { kind: "bad" }); save.disabled = false; }
  };
}
$("#ob-income")?.addEventListener("input", (e) => {
  clearTimeout(splitTimer);
  const v = Number(e.target.value);
  if (!v || v < 1000) { drawSplit(null); return; }
  splitTimer = setTimeout(async () => {
    try { lastSplit = await api("/api/budget/split", { method: "POST", body: JSON.stringify({ income: v }) }); drawSplit(lastSplit, false); }
    catch (_) { /* keep typing */ }
  }, 300);
});

// FinNex Dashboard: KPI cards, spending pace chart, recent activity, pacing, unusual spending, bills, goal.
const now = new Date();
$("#today").textContent = now.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
{
  const h = now.getHours(), name = $("#greet").dataset.name;
  const part = h < 5 ? "Good evening" : h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
  $("#greet").textContent = part + (name ? `, ${name}` : "");
}

const iso = (d) => d.toLocaleDateString("en-CA");
const dayShort = (s) => new Date(s + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short" });
const SOURCE = { statement: "Imported", voice: "Voice", text: "Typed", tap: "Added", manual: "Added", recurring: "Recurring bill", split: "Split bill" };
const ringSvg = (pct, color, size = 40, sw = 4) => {
  const r = (size - sw) / 2, c = 2 * Math.PI * r, p = Math.max(0, Math.min(pct, 100)) / 100;
  return `<svg viewBox="0 0 ${size} ${size}"><circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="var(--fill2)" stroke-width="${sw}"/>
    <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="${color}" stroke-width="${sw}" stroke-linecap="round" stroke-dasharray="${c}" stroke-dashoffset="${c * (1 - p)}"/></svg>`;
};

let S = null, RECENT = [], prevDaily = [], range = "week", txCat = "All";

// ---------- spending pace chart ----------
function chartDays() {
  const daily = Object.fromEntries([...prevDaily, ...S.daily].map((d) => [d.date, d.amount]));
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
  const days = chartDays(), cap = S.budget_total ? S.budget_total / S.days_in_month : 0;
  const max = Math.max(cap * 1.35, ...days.map((d) => d.amount), 1);
  $("#chart").innerHTML = days.map((d) => {
    const isToday = d.date === S.today;
    const cls = d.future ? "fut" : isToday ? "today" : cap && d.amount > cap ? "hot" : "";
    const h = d.future ? 8 : Math.max((d.amount / max) * 100, d.amount ? 2 : 1);
    return `<div class="col" title="${esc(dayShort(d.date))}: ${d.future ? "ahead" : inr(d.amount)}">${isToday && range === "week" ? `<span class="tip" style="bottom:calc(${h}% + 4px)">${inr(d.amount)}</span>` : ""}<div class="b ${cls}" style="height:${h}%"></div></div>`;
  }).join("") + (cap ? `<div class="cap" style="bottom:${(cap / max) * 100}%"><span>${inr(cap)}/day budget</span></div>` : "");
  $("#chart").style.gap = range === "week" ? "6%" : "3px";
  $("#chart-x").style.gap = range === "week" ? "6%" : "3px";
  $("#chart-x").innerHTML = days.map((d, i) => {
    const on = d.date === S.today;
    if (range === "month") return `<span class="${on ? "on" : ""}">${i === 0 || (i + 1) % 7 === 0 || on ? esc(d.label) : ""}</span>`;
    return `<span class="${on ? "on" : ""}">${esc(d.label)}<small>${d.future ? "ahead" : inr(d.amount)}</small></span>`;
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
        <span class="m"><span>${esc(r.date === S.today ? "Today" : dayShort(r.date))}</span><span class="badge">${esc(r.category)}</span></span></div>
      <div class="r"><span class="amt">−${inr(r.amount)}</span><span class="src">${esc(SOURCE[r.source] || "Added")}</span></div></div>`).join("")
    || `<div class="empty" style="padding:28px 0">Nothing here yet.</div>`;
  $("#recent-count").textContent = `${S.txn_count} expense${S.txn_count === 1 ? "" : "s"} this month`;
}
$("#tx-filter").addEventListener("click", (e) => {
  const b = e.target.closest("[data-c]"); if (!b) return;
  txCat = b.dataset.c; $$("#tx-filter button").forEach((x) => x.setAttribute("aria-pressed", x === b)); drawRecent();
});

// ---------- main load ----------
async function load() {
  const [s, rows] = await Promise.all([api("/api/summary"), api("/api/expenses?limit=40")]);
  S = s; RECENT = rows;
  const fresh = s.txn_count === 0 && !s.prev_month_total;  // brand-new account: show onboarding instead of empty charts
  $("#welcome").hidden = !fresh;
  $("#dash").hidden = fresh;
  if (fresh) return false;

  const monthName = new Date(s.month + "-01T00:00:00").toLocaleDateString("en-IN", { month: "long" });
  const pct = s.budget_total ? Math.round((s.total_spent / s.budget_total) * 100) : 0;
  const daysLeft = s.days_in_month - s.days_elapsed;
  const ch = s.change_vs_last_month_pct;

  // KPI 1: spent
  $("#k1-label").textContent = "Spent this month";
  $("#k1-v").textContent = inr(s.total_spent);
  if (s.budget_total) { const b = $("#k1-badge"); b.hidden = false; b.textContent = `${pct}% used`; b.className = "badge " + (pct > 100 ? "bad" : pct >= 80 ? "bad" : "good"); }
  $("#k1-s").innerHTML = ch == null ? "No data for last month yet"
    : `<span class="badge ${ch > 0 ? "bad" : "good"}">${ch > 0 ? "↑" : "↓"} ${Math.abs(ch)}%</span> vs the same point last month`;
  $("#k1-bar").style.width = Math.min(pct, 100) + "%";

  // KPI 2: left to spend
  const over = s.remaining < 0;
  $("#k2-label").textContent = over ? "Over budget" : "Left to spend";
  $("#k2-v").textContent = inr(Math.abs(s.remaining));
  $("#k2-v").className = "kv " + (over ? "neg" : "pos");
  $("#k2-badge").textContent = `${daysLeft} day${daysLeft === 1 ? "" : "s"} left`;
  $("#k2-s").textContent = over ? "Every category limit added together has been passed" : `About ${inr(daysLeft ? s.remaining / daysLeft : s.remaining)} a day for the rest of ${monthName}`;
  $("#k2-f1").textContent = `Budget ${inr(s.budget_total)}`;
  $("#k2-f2").textContent = over ? "Over" : "On budget"; $("#k2-f2").className = over ? "neg" : "";

  // KPI 3: forecast
  const diff = s.projected - s.budget_total;
  $("#k3-v").textContent = inr(s.projected);
  $("#k3-badge").textContent = diff > 0 ? "Over pace" : "Good pace"; $("#k3-badge").className = "badge " + (diff > 0 ? "bad" : "good");
  $("#k3-s").textContent = s.budget_total ? `${inr(Math.abs(diff))} ${diff > 0 ? "over" : "under"} your ${inr(s.budget_total)} budget` : "Set budgets to compare";
  $("#k3-f").textContent = `${inr(s.days_elapsed ? s.total_spent / s.days_elapsed : 0)}/day`;

  // strip + chart
  const cap = s.budget_total ? s.budget_total / s.days_in_month : 0;
  const last7 = s.daily.slice(-7), avg7 = last7.length ? last7.reduce((a, d) => a + d.amount, 0) / last7.length : 0;
  $("#st-today").textContent = inr(s.today_total);
  $("#st-today-s").textContent = cap ? (s.today_total > cap ? `${inr(s.today_total - cap)} over the daily budget` : `${inr(cap - s.today_total)} under the daily budget`) : "";
  $("#st-today-s").className = "s " + (cap && s.today_total > cap ? "bad" : "good");
  $("#st-avg").textContent = `${inr(avg7)} / day`;
  $("#st-avg-s").textContent = cap ? `Budget: ${inr(cap)} / day` : "";
  $("#st-fc").textContent = inr(s.projected); $("#st-fc").className = "v " + (diff > 0 ? "bad" : "good");
  $("#st-fc-s").textContent = s.budget_total ? `${inr(Math.abs(diff))} ${diff > 0 ? "over" : "under"} budget` : ""; $("#st-fc-s").className = "s " + (diff > 0 ? "bad" : "good");
  const mon = new Date(s.today + "T00:00:00"); mon.setDate(mon.getDate() - ((mon.getDay() + 6) % 7));
  if (iso(mon).slice(0, 7) !== s.month) {  // this week started last month: fetch those days too
    try { const [y, m] = s.month.split("-").map(Number); const pm = `${m === 1 ? y - 1 : y}-${String(m === 1 ? 12 : m - 1).padStart(2, "0")}`; prevDaily = (await api(`/api/summary?month=${pm}`)).daily; } catch (_) {}
  }
  drawChart();
  const top = s.categories.filter((c) => c.spent > 0).slice(0, 4);
  $("#cat-pills").innerHTML = `<span>Top categories</span>` + top.map((c) => `<span class="cpill"><i style="background:${catColor(c.category)}"></i>${esc(c.category)}: <b>${inr(c.spent)}</b></span>`).join("");

  // recent + filter tabs (All + the three biggest categories)
  $("#tx-filter").innerHTML = ["All", ...top.slice(0, 3).map((c) => c.category)].map((c) =>
    `<button aria-pressed="${c === "All"}" data-c="${esc(c)}">${esc(c === "All" ? "All" : c.split(" ")[0])}</button>`).join("");
  drawRecent();

  // pacing
  $("#pace-month").textContent = `${monthName} budget`;
  $("#pace-spent").textContent = inr(s.total_spent);
  $("#pace-limit").textContent = inr(s.budget_total);
  $("#pace-pct").textContent = `${pct}% used`;
  $("#pace-days").textContent = `${daysLeft} day${daysLeft === 1 ? "" : "s"} remaining`;
  $("#pace-left").textContent = over ? `${inr(-s.remaining)} over` : `${inr(s.remaining)} available`;
  $("#pace-left").className = over ? "neg" : "";
  $("#pace-max").textContent = inr(s.budget_total);
  const note = $("#pace-note"); note.hidden = false;
  if (diff > 0) {
    note.className = "note bad";
    note.innerHTML = `${ico("alert")}<div><b class="t">Heading over budget</b>At this pace ${monthName} ends near <strong>${inr(s.projected)}</strong>, about ${inr(diff)} more than planned. Slowing down on wants is the quickest fix.</div>`;
  } else {
    note.className = "note good";
    note.innerHTML = `${ico("check-circle")}<div><b class="t">On track</b>At this pace you finish ${monthName} about <strong>${inr(-diff)}</strong> under budget. That could go straight to a savings goal.</div>`;
  }
  $("#alerts").innerHTML = s.alerts.slice(0, 2).map((a) => `<div class="alert ${a.level}" role="alert">${ico(a.level === "over" ? "stop" : "alert")}<span>${esc(a.message)}</span></div>`).join("");
  return true;
}

// needs / wants split of what has been spent, drawn into the pacing bar
async function loadPacingSplit() {
  try {
    const r = await api("/api/flags");
    const nw = r.needs_wants, limit = S.budget_total || 1, spent = S.total_spent;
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
  $("#un-top").textContent = flags.length ? (serious[0] || flags[0]).title : "Nothing unusual in the last 30 days";
  $("#un-body").innerHTML = flags.slice(0, 5).map((f) => `<div class="uflag"><div class="row"><b>${esc(f.title)}</b><span class="badge ${f.severity === "high" ? "bad" : ""}">${FLAG_LABEL[f.type] || "Flag"}</span></div><p>${esc(f.why)}</p></div>`).join("")
    + (flags.length ? `<a class="more" href="/insights#flags-card">See all ${flags.length} on Insights ${ico("arrow-right")}</a>` : `<p class="muted small" style="padding:8px 0">We compare each expense with your own usual spending and flag anything that stands out.</p>`);
}
try { if (localStorage.getItem("fx-unusual-open") === "1") $("#unusual").open = true; } catch (_) {}
$("#unusual").addEventListener("toggle", (e) => { try { localStorage.setItem("fx-unusual-open", e.target.open ? "1" : "0"); } catch (_) {} });

// ---------- right column extras ----------
async function loadExtras() {
  api("/api/health-score").then((h) => {
    const color = h.score >= 70 ? "var(--green)" : h.score >= 50 ? "var(--blue)" : "var(--warn)";
    $("#k4-ring").innerHTML = ringSvg(h.score, color);
    $("#k4-v").innerHTML = `${h.score} <small>/ 100</small>`;
    $("#k4-badge").textContent = h.grade; $("#k4-badge").className = "badge " + (h.score >= 70 ? "good" : h.score >= 50 ? "" : "bad");
    const weakest = h.parts.reduce((a, p) => (p.points / p.max < a.points / a.max ? p : a));
    $("#k4-f").textContent = `Focus: ${weakest.name.toLowerCase()}`;
  }).catch(() => { $("#k4-v").textContent = "–"; $("#k4-f").textContent = "Not available right now"; });

  try {
    const w = await api("/api/weekly");
    let hidden = false; try { hidden = sessionStorage.getItem("fx-checkin-hidden") === "1"; } catch (_) {}
    if (w.text && !hidden) { $("#in-text").textContent = w.text; $("#in-engine").textContent = engineLabel(w.engine); $("#in-engine").className = "pill" + (w.engine === "gemini" ? " live" : ""); $("#insight").hidden = false; }
  } catch (_) {}
}
$("#in-close").onclick = () => { $("#insight").hidden = true; try { sessionStorage.setItem("fx-checkin-hidden", "1"); } catch (_) {} };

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
        <div class="txt"><b>${esc(b.description)}</b><span>Due ${b.due.toLocaleDateString("en-IN", { day: "numeric", month: "short" })} · posts automatically</span></div>
        <div class="r"><b>−${inr(b.amount)}</b><span>Scheduled</span></div></div>`).join("")
      || `<p class="bills-empty">No recurring bills yet. Add rent, phone or subscriptions and they post themselves each month.</p>`;
  } catch (_) { $("#bills").innerHTML = `<p class="bills-empty">Not available right now.</p>`; }
}

async function loadGoal() {
  try {
    const goals = await api("/api/goals");
    const g = goals.find((x) => !x.done) || goals[0];
    if (!g) { $("#goal-ring").innerHTML = ringSvg(0, "var(--green)", 48, 5) + "<b>0%</b>"; $("#goal-name").textContent = "No savings goal yet"; $("#goal-sub").textContent = "Add one on the Plan page"; return; }
    $("#goal-ring").innerHTML = ringSvg(g.pct, "var(--green)", 48, 5) + `<b>${Math.round(g.pct)}%</b>`;
    $("#goal-name").textContent = g.name;
    $("#goal-sub").textContent = g.done ? `Reached: ${inr(g.target)}` : `${inr(g.saved)} of ${inr(g.target)}${g.monthly_needed ? ` · ${inr(g.monthly_needed)}/month` : ""}`;
  } catch (_) { $("#goal-sub").textContent = "Not available right now"; }
}

load().then((hasData) => { if (hasData) { loadPacingSplit(); loadExtras(); loadBills(); loadGoal(); } });
