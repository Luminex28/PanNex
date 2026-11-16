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

$("#cats").innerHTML = window.CATEGORIES.map((c) =>
  `<button class="cat" data-c="${esc(c)}">${catIcon(c)}<span>${esc(c.replace(" & ", " &​ "))}</span></button>`).join("");

$("#cats").addEventListener("click", async (e) => {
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
        action: { label: "View", run: () => (location.href = "/budgets") } });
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
setupMic($("#mic"), (t) => { $("#say-text").value = t; $("#say").requestSubmit(); },
  () => toast("Couldn't hear that", { kind: "bad", sub: "Try again or type it." }));
showAmount();
