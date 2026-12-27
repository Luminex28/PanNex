let rows = [], filter = "all";
const catOptions = (sel) => window.CATEGORIES.map((c) => `<option ${c === sel ? "selected" : ""}>${esc(c)}</option>`).join("");
const fmtDate = (d) => new Date(d + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "2-digit" });

function busy(on, text) {
  $("#busy").hidden = !on; $("#pick").hidden = on || !!rows.length;
  if (text) $("#busy-text").textContent = text;
}

async function upload(file) {
  if (!file) return;
  const maxMB = Number($("#drop")?.dataset.maxMb) || 8;
  if (file.size > maxMB * 1024 * 1024) { toast(`That file is over ${maxMB} MB`, { kind: "bad" }); return; }
  const isCsv = /\.(csv|txt)$/i.test(file.name);
  busy(true, isCsv ? "Reading your statement and categorising every row…" : "Gemini is reading your statement. PDFs and screenshots take 10–30 seconds…");
  const fd = new FormData(); fd.append("file", file);
  try {
    const res = await fetch("/api/statement/parse", { method: "POST", body: fd, headers: { "X-BB": "1" } });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || "Couldn't read that file.");
    show(data, file.name);
  } catch (e) { busy(false); toast(e.message, { kind: "bad", ms: 6000 }); }
}

async function sample() {
  busy(true, "Reading the sample statement and categorising every row…");
  try { show(await api("/api/statement/parse?sample=1", { method: "POST" }), "Sample UPI statement"); }
  catch (e) { busy(false); toast(e.message, { kind: "bad" }); }
}

function show(data, name) {
  rows = data.rows; busy(false); $("#pick").hidden = true; $("#review").hidden = false;
  $("#r-title").textContent = name;
  const credits = rows.filter((r) => r.type === "credit").length, dup = rows.filter((r) => r.note === "Already in your expenses").length;
  $("#r-sub").textContent = `${rows.length} rows found · ${data.spend_count} spends` + (credits ? ` · ${credits} money in` : "") + (dup ? ` · ${dup} already saved` : "")
    + ". Check the categories, untick anything you don't want, then save.";
  $("#r-engine").textContent = data.engine === "gemini" ? "Categorised by Gemini" : "Categorised by built-in rules";
  $("#r-engine").className = "pill" + (data.engine === "gemini" ? " live" : "");
  draw();
}

function draw() {
  const vis = rows.filter((r) => filter === "all" || (filter === "in") === r.include);
  $("#table tbody").innerHTML = vis.map((r) => `<tr data-i="${r.i}" class="${r.include ? "" : "off"}">
      <td><input type="checkbox" ${r.include ? "checked" : ""} aria-label="Include ${esc(r.description)}"></td>
      <td class="nowrap">${fmtDate(r.date)}</td>
      <td><input class="cell" value="${esc(r.description)}" maxlength="120" aria-label="Description" title="${esc(r.raw)}">${r.note ? `<span class="tag ${r.type === "credit" ? "in" : ""}">${esc(r.note)}</span>` : ""}</td>
      <td>${r.type === "credit" ? `<span class="muted small">Money in</span>` : `<select class="cell" aria-label="Category">${catOptions(r.category)}</select>`}</td>
      <td class="num ${r.type === "credit" ? "credit" : ""}">${r.type === "credit" ? "+" : ""}${inrx(r.amount)}</td></tr>`).join("")
    || `<tr><td colspan="5" class="empty">Nothing here.</td></tr>`;
  totals();
}

function totals() {
  const sel = rows.filter((r) => r.include);
  $("#r-total").innerHTML = `<b>${sel.length}</b> selected · <b>${inr(sel.reduce((a, r) => a + r.amount, 0))}</b>`;
  $("#save").disabled = !sel.length;
  $("#all-box").checked = rows.filter((r) => r.type === "debit" && !r.note).every((r) => r.include);
}

$("#table").addEventListener("change", (e) => {
  const tr = e.target.closest("tr[data-i]"); if (!tr) return;
  const r = rows.find((x) => x.i === Number(tr.dataset.i));
  if (e.target.type === "checkbox") {
    if (r.type === "credit" && e.target.checked) { e.target.checked = false; toast("Money coming in isn't an expense", { kind: "warn", ms: 2500 }); return; }
    r.include = e.target.checked; tr.classList.toggle("off", !r.include); totals();
  } else if (e.target.matches("select")) r.category = e.target.value;
  else if (e.target.matches("input.cell")) r.description = e.target.value.trim() || r.description;
});
$("#all-box").onchange = (e) => { rows.forEach((r) => { if (r.type === "debit" && !r.note) r.include = e.target.checked; }); draw(); };
$("#filter").addEventListener("click", (e) => {
  const b = e.target.closest("button"); if (!b) return;
  filter = b.dataset.f; $$("#filter button").forEach((x) => x.setAttribute("aria-pressed", x === b)); draw();
});
$("#save").onclick = async () => {
  const sel = rows.filter((r) => r.include).map(({ date, amount, description, category }) => ({ date, amount, description, category }));
  $("#save").disabled = true;
  try {
    const r = await api("/api/statement/import", { method: "POST", body: JSON.stringify({ rows: sel }) });
    // Rows are saved under their own dates, so open Expenses at the latest month the statement covers
    const months = r.months || [], last = months[months.length - 1] || curMonth();
    const where = months.length > 1 ? `${monthLabel(months[0])} to ${monthLabel(last)}` : monthLabel(last);
    const dest = `/app/expenses?month=${last}&imported=${r.imported}`;
    toast(`Imported ${r.imported} expenses`, { sub: `${inr(r.total)} added, dated ${where}. Opening them…`, action: { label: "View", run: () => (location.href = dest) } });
    setTimeout(() => (location.href = dest), 1800);
  } catch (e) { toast(e.message, { kind: "bad" }); $("#save").disabled = false; }
};
$("#cancel").onclick = () => { rows = []; $("#review").hidden = true; $("#pick").hidden = false; $("#file").value = ""; };
$("#sample").onclick = sample;
$("#file").onchange = (e) => upload(e.target.files[0]);
const drop = $("#drop");
["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => upload(e.dataTransfer.files[0]));
