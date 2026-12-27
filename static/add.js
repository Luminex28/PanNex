let amt = "0";
let dateMode = "0"; // "0" today, "1" yesterday, "x" custom
const out = $("#amount");

const isoDay = (offset) => { const d = new Date(); d.setDate(d.getDate() - offset); return d.toLocaleDateString("en-CA"); };
$("#date-pick").max = isoDay(0);
$("#date-pick").value = isoDay(2);

function showAmount() {
  const [i, f] = amt.split(".");
  out.textContent = Number(i).toLocaleString("en-IN") + (f !== undefined ? "." + f : "");
  out.classList.toggle("zero", Number(amt) === 0);
}

function press(k) {
  if (k === "⌫") amt = amt.length > 1 ? amt.slice(0, -1) : "0";
  else if (k === ".") { if (!amt.includes(".")) amt += "."; }
  else {
    const [i, f] = amt.split(".");
    if (f !== undefined ? f.length >= 2 : i.length >= 7) return;
    amt = amt === "0" ? k : amt + k;
  }
  showAmount();
}

$("#keypad").addEventListener("click", (e) => { const b = e.target.closest("[data-k]"); if (b) press(b.dataset.k); });
document.addEventListener("keydown", (e) => {
  if (e.target.matches("input") || e.metaKey || e.ctrlKey) return;
  if (/^[0-9.]$/.test(e.key)) press(e.key); else if (e.key === "Backspace") press("⌫");
});

$("#date-seg").addEventListener("click", (e) => {
  const b = e.target.closest("button"); if (!b) return;
  dateMode = b.dataset.d;
  $$("#date-seg button").forEach((x) => x.setAttribute("aria-pressed", x === b));
  $("#date-pick").hidden = dateMode !== "x";
});
const chosenDate = () => (dateMode === "x" ? $("#date-pick").value || isoDay(0) : isoDay(Number(dateMode)));

function drawCats() {
  $("#cats").innerHTML = window.CATEGORIES.map((c) =>
    `<button class="cat" data-c="${esc(c)}">${catIcon(c)}<span>${esc(c.replace(" & ", " &​ "))}</span></button>`).join("")
    + `<button class="cat cat-new" data-new aria-label="Add a new category"><span class="icon">${ico("plus")}</span><span>New category</span></button>`;
}
drawCats();

// ---- new category, right here (the typed amount stays, so you can log straight into it) ----
const catSheet = $("#cat-sheet"), catForm = $("#cat-form");
let pickIcon = null, pickColor = null, catChoices = null;
async function openCatSheet() {
  try {
    if (!catChoices) {
      catChoices = await api("/api/categories");
      $("#icon-grid").innerHTML = catChoices.icons.map((i) => `<button type="button" class="pick" aria-pressed="false" data-i="${i}" aria-label="${i.replace(/-/g, " ")} icon">${ico(i)}</button>`).join("");
      $("#color-grid").innerHTML = catChoices.colors.map((c) => `<button type="button" class="swatch" aria-pressed="false" data-col="${c}" style="background:${c}" aria-label="${esc(colorName(c))}" title="${esc(colorName(c))}"></button>`).join("");
    }
  } catch (err) { toast(err.message, { kind: "bad" }); return; }
  catForm.reset();
  pickIcon = catChoices.icons[0]; pickColor = catChoices.colors[0];
  $$("#icon-grid .pick").forEach((x, i) => x.setAttribute("aria-pressed", i === 0));
  $$("#color-grid .swatch").forEach((x, i) => x.setAttribute("aria-pressed", i === 0));
  catSheet.showModal();
  catForm.name.focus();
}
$("#icon-grid").addEventListener("click", (e) => { const b = e.target.closest("[data-i]"); if (!b) return; pickIcon = b.dataset.i; $$("#icon-grid .pick").forEach((x) => x.setAttribute("aria-pressed", x === b)); });
$("#color-grid").addEventListener("click", (e) => { const b = e.target.closest("[data-col]"); if (!b) return; pickColor = b.dataset.col; $$("#color-grid .swatch").forEach((x) => x.setAttribute("aria-pressed", x === b)); });
catSheet.addEventListener("click", (e) => { if (e.target === catSheet) catSheet.close(); });
catForm.addEventListener("submit", async (e) => {
  if (e.submitter && e.submitter.value === "cancel") return;   // method=dialog closes it
  e.preventDefault();
  try {
    const r = await api("/api/categories", { method: "POST", body: JSON.stringify({
      name: catForm.name.value, budget: Number(catForm.budget.value) || 0, icon: pickIcon, color: pickColor,
      kind: catForm.kind.value, fixed: catForm.fixed.checked }) });
    window.CATEGORIES.push(r.name);
    window.CATEGORY_META[r.name] = CAT[r.name] = [r.icon, r.color];
    catSheet.close(); drawCats();
    const tile = $(`#cats [data-c="${CSS.escape(r.name)}"]`);
    if (tile) { tile.classList.add("pop"); tile.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
    toast(`${r.name} added`, { sub: parseFloat(amt) > 0 ? "Tap it to log this amount." : "Enter an amount, then tap it." });
  } catch (err) { toast(err.message, { kind: "bad" }); }
});

$("#cats").addEventListener("click", async (e) => {
  if (e.target.closest("[data-new]")) return openCatSheet();
  const b = e.target.closest("[data-c]"); if (!b) return;
  const value = parseFloat(amt);
  if (!(value > 0)) {
    out.classList.remove("shake"); void out.offsetWidth; out.classList.add("shake");
    toast("Enter an amount first", { kind: "warn", sub: "Use the keypad, then tap a category." });
    return;
  }
  b.disabled = true;
  try {
    const r = await api("/api/expenses", { method: "POST", body: JSON.stringify({
      amount: value, category: b.dataset.c, description: $("#note").value.trim(), date: chosenDate() }) });
    b.classList.remove("pop"); void b.offsetWidth; b.classList.add("pop");
    const st = r.category_status;
    toast(`${inrx(r.amount)} added to ${r.category}`, {
      kind: r.alert ? "warn" : "", sub: r.alert || (st && st.pct != null ? `${st.pct}% of ${r.category} budget used` : ""),
      action: { label: "Undo", run: async () => { await api("/api/expenses/" + r.id, { method: "DELETE" }); toast("Removed", { ms: 1800 }); } },
    });
    amt = "0"; showAmount(); $("#note").value = "";
  } catch (err) { toast(err.message, { kind: "bad" }); }
  finally { b.disabled = false; }
});

// Natural-language / voice add (one expense, several, or a savings goal)
$("#say").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("#say-text"), text = input.value.trim();
  if (!text) return;
  try {
    const r = await api("/api/quick-add", { method: "POST", body: JSON.stringify({ text }) });
    input.value = "";
    if (r.kind === "goal") {
      const g = r.goal;
      toast(`Goal created: ${g.name}`, { sub: `${inr(g.target)}${g.monthly_needed ? ` · about ${inr(g.monthly_needed)}/month` : ""}`,
        action: { label: "View", run: () => (location.href = "/app/budgets") } });
      return;
    }
    const ids = r.items.map((x) => x.id);
    const many = r.count > 1;
    toast(many ? `${r.count} expenses added · ${inrx(r.items.reduce((a, x) => a + x.amount, 0))}` : `${inrx(r.amount)} · ${r.category}`, {
      kind: r.items.some((x) => x.alert) ? "warn" : "",
      sub: many ? r.items.map((x) => `${x.description} ${inr(x.amount)}`).join(" · ") : (r.alert || `${r.description} · read by ${engineLabel(r.engine)}`),
      action: { label: "Undo", run: async () => { for (const id of ids) await api("/api/expenses/" + id, { method: "DELETE" }); toast("Removed", { ms: 1800 }); } },
    });
  } catch (err) { toast(err.message, { kind: "bad" }); }
});
setupMic($("#mic"), (t, review) => { $("#say-text").value = t; if (review) { $("#say-text").focus(); toast("Check the text, then save", { ms: 2600 }); } else $("#say").requestSubmit(); },
  () => toast("Couldn't hear that", { kind: "bad", sub: "Try again or type it." }));
showAmount();
