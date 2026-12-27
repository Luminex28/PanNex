const qs = new URLSearchParams(location.search);
const askedMonth = qs.get("month");
const askedQ = (qs.get("q") || "").slice(0, 80);
const state = { month: /^\d{4}-(0[1-9]|1[0-2])$/.test(askedMonth || "") && askedMonth <= curMonth() ? askedMonth : curMonth(), cat: "All", q: askedQ, rows: [] };
if (askedQ) $("#q").value = askedQ;
monthNav($("#mn"), state, load);

const dayLabel = (iso) => {
  const t = new Date().toLocaleDateString("en-CA"), y = new Date(Date.now() - 864e5).toLocaleDateString("en-CA");
  if (iso === t) return "Today"; if (iso === y) return "Yesterday";
  return new Date(iso + "T00:00:00").toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" });
};

function draw() {
  const present = ["All", ...window.CATEGORIES.filter((c) => state.rows.some((r) => r.category === c))];
  $("#chips").innerHTML = present.map((c) => `<button class="chip" aria-pressed="${c === state.cat}" data-c="${esc(c)}">${esc(c)}</button>`).join("");
  const q = state.q.toLowerCase();
  const rows = state.rows.filter((r) => (state.cat === "All" || r.category === state.cat) && (!q || r.description.toLowerCase().includes(q)));
  const total = rows.reduce((a, r) => a + r.amount, 0);
  $("#sub").textContent = `${rows.length} expense${rows.length === 1 ? "" : "s"} · ${inr(total)}`;
  if (!rows.length) {
    $("#list").innerHTML = state.rows.length
      ? `<div class="list"><div class="empty">No expenses match your filter.</div></div>`
      : `<div class="card empty-state"><div class="big-icon">${ico("receipt")}</div><h2>No expenses yet</h2>
          <p class="muted">${state.month === curMonth() ? "Log your first one in a few seconds." : "Nothing was logged in this month."}</p>
          ${state.month === curMonth() ? `<a class="btn primary" href="/app/add">Add an expense</a>` : ""}</div>`;
    return;
  }
  const days = {};
  rows.forEach((r) => (days[r.date] ||= []).push(r));
  $("#list").innerHTML = Object.keys(days).sort().reverse().map((d) => {
    const sum = days[d].reduce((a, r) => a + r.amount, 0);
    return `<div class="day-head"><span>${dayLabel(d)}</span><span>${inr(sum)}</span></div><div class="list">${days[d].map((r) =>
      `<div class="li" data-row="${r.id}" style="cursor:pointer">${"<button class='minus' data-id='" + r.id + "' aria-label='Delete " + esc(r.description) + "'>−</button>"}${catIcon(r.category)}
        <span class="txt"><span class="t">${esc(r.description)}</span><span class="s">${esc(r.category)}${r.source === "voice" ? ` · ${ico("mic")} voice` : ""}</span></span><span class="amt">${inr(r.amount)}</span></div>`).join("")}</div>`;
  }).join("");
}

async function load() {
  $("#export").href = `/api/export.csv?month=${state.month}`;
  state.rows = await api(`/api/expenses?month=${state.month}&limit=200`); draw();
}
$("#chips").addEventListener("click", (e) => { const b = e.target.closest("[data-c]"); if (b) { state.cat = b.dataset.c; draw(); } });
$("#q").addEventListener("input", (e) => { state.q = e.target.value; draw(); });
$("#edit").onclick = () => { const on = $("#root").classList.toggle("editing"); $("#edit").textContent = on ? "Done" : "Edit"; };
$("#list").addEventListener("click", async (e) => {
  const row = e.target.closest("[data-row]");
  if (row && !e.target.closest(".minus")) return openSheet(state.rows.find((r) => r.id === Number(row.dataset.row)));
  const b = e.target.closest(".minus"); if (!b) return;
  try { await api("/api/expenses/" + b.dataset.id, { method: "DELETE" }); toast("Expense deleted", { ms: 1800 }); load(); }
  catch (err) { toast(err.message, { kind: "bad" }); }
});
load();

// ---- edit sheet ----
const sheet = $("#sheet"), sf = $("#sheet-form");
let editing = null;
function openSheet(r) {
  if (!r) return; editing = r;
  sf.amount.value = r.amount; sf.category.value = r.category; sf.description.value = r.description; sf.date.value = r.date;
  sf.date.max = new Date().toLocaleDateString("en-CA");
  sheet.showModal();
}
sf.addEventListener("submit", async (e) => {
  const action = e.submitter && e.submitter.value;
  try {
    if (action === "save") {
      await api("/api/expenses/" + editing.id, { method: "PUT", body: JSON.stringify({
        amount: Number(sf.amount.value), category: sf.category.value, description: sf.description.value.trim(), date: sf.date.value }) });
      toast("Expense updated", { ms: 1800 }); load();
    } else if (action === "delete") {
      await api("/api/expenses/" + editing.id, { method: "DELETE" }); toast("Expense deleted", { ms: 1800 }); load();
    }
  } catch (err) { toast(err.message, { kind: "bad" }); }
});
sheet.addEventListener("click", (e) => { if (e.target === sheet) sheet.close(); });

// Coming back to the app (e.g. after someone in your home added a shared bill): fetch the list again
let hiddenAt = 0;
document.addEventListener("visibilitychange", () => {
  if (document.hidden) hiddenAt = Date.now();
  else if (Date.now() - hiddenAt > 15000 && !$("#root").classList.contains("editing")) load().catch(() => {});
});
