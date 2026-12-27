// PanNex welcome: shown once after sign-up. Hello → income → a 50/30/20 plan → done, then into the app.
// Screens slide like a phone's setup (push left, back slides right); everything falls back to a plain fade
// when the system asks for reduced motion.
const REDUCED = matchMedia("(prefers-reduced-motion: reduce)").matches;
const EASE = "cubic-bezier(.32,.72,0,1)";          // fast start, long soft landing
const steps = $$(".wz-step");
const byName = (n) => steps.find((s) => s.dataset.step === n);
let current = byName("hello"), income = 0, split = null, busy = false;
// wait for an animation, but never longer than it should take (a hidden or throttled tab may not report the end)
const played = (anim, ms) => Promise.race([anim.finished.catch(() => {}), new Promise((r) => setTimeout(r, ms + 80))]);

// progress dots: one per screen the user will actually see (the plan only appears once there is an income)
function path() { return income ? ["hello", "income", "plan", "done"] : ["hello", "income", "done"]; }
function drawDots() {
  const p = path(), at = p.indexOf(current.dataset.step);
  $("#wz-dots").innerHTML = p.map((_, i) => `<li class="${i === at ? "on" : i < at ? "past" : ""}"><span class="sr">Step ${i + 1} of ${p.length}</span></li>`).join("");
  const show = (el, on) => { el.style.visibility = on ? "" : "hidden"; el.tabIndex = on ? 0 : -1; };   // keeps the bar's layout steady
  show($("#wz-back"), at > 0 && current.dataset.step !== "done");
  show($("#wz-skip"), current.dataset.step !== "done");
}

// the pieces of a screen arrive one after another
function stagger(step, delay = 0) {
  if (REDUCED) return;
  [...step.querySelectorAll(".wz-check, .wz-title, .wz-sub, .wz-money, .wz-hint, .wz-bar, .wz-split li, .wz-actions")]
    .forEach((el, i) => el.animate([{ opacity: 0, transform: "translateY(14px)" }, { opacity: 1, transform: "none" }],
      { duration: 560, delay: delay + i * 70, easing: EASE, fill: "backwards" }));
}

async function go(name, dir = 1) {
  const next = byName(name);
  if (busy || next === current) return;
  busy = true;
  const prev = current;
  const out = REDUCED ? [{ opacity: 1 }, { opacity: 0 }]
    : [{ opacity: 1, transform: "none" }, { opacity: 0, transform: `translateX(${-dir * 48}px) scale(.985)` }];
  const outMs = REDUCED ? 120 : 260;
  await played(prev.animate(out, { duration: outMs, easing: "cubic-bezier(.4,0,1,1)", fill: "forwards" }), outMs);
  prev.hidden = true; prev.getAnimations().forEach((a) => a.cancel());
  current = next; next.hidden = false; drawDots();
  if (name === "plan") drawPlan();
  if (name === "done") drawDone();
  next.animate(REDUCED ? [{ opacity: 0 }, { opacity: 1 }]
    : [{ opacity: 0, transform: `translateX(${dir * 72}px)` }, { opacity: 1, transform: "none" }],
    { duration: REDUCED ? 160 : 520, easing: EASE });
  stagger(next, 60);
  (next.querySelector("input") || next.querySelector("h1")).focus({ preventScroll: true });
  busy = false;
}

// ---------- 1. hello ----------
$("[data-next]").onclick = () => go("income");

// ---------- 2. income ----------
const field = $("#wz-income"), nextBtn = $("#wz-income-next");
field.addEventListener("input", () => {
  const digits = field.value.replace(/\D/g, "").slice(0, 9);
  income = Number(digits) || 0;
  field.value = digits ? income.toLocaleString("en-IN") : "";
  nextBtn.disabled = income < 1000;
  $("#wz-income-hint").textContent = income && income < 1000 ? "Enter at least ₹1,000." : "You can change it anytime on Plan.";
});
field.addEventListener("keydown", (e) => { if (e.key === "Enter" && !nextBtn.disabled) nextBtn.click(); });
nextBtn.onclick = async () => {
  nextBtn.disabled = true;
  try { shares = { needs: 50, wants: 30 }; limits = {}; split = await api("/api/budget/split", { method: "POST", body: JSON.stringify({ income }) }); go("plan"); }
  catch (e) { toast(e.message, { kind: "bad" }); }
  finally { nextBtn.disabled = income < 1000; }
};
$("[data-skip-income]").onclick = () => { income = 0; split = null; go("done"); };

// ---------- 3. the plan: the bar fills and the amounts count up; "Adjust" lets the user drag it or type limits ----------
let shares = { needs: 50, wants: 30 }, limits = {}, adjusting = false, previewTimer;
function countUp(el, to) {
  if (REDUCED) { el.textContent = inr(to); return; }
  const t0 = performance.now(), dur = 900;
  const tick = (t) => { const k = Math.min((t - t0) / dur, 1), e = 1 - Math.pow(1 - k, 3); el.textContent = inr(to * e); if (k < 1) requestAnimationFrame(tick); };
  requestAnimationFrame(tick);
}
const pct = (v) => Math.round((v / split.income) * 100);
function paintBar() {           // segments and the two drag handles follow the current totals
  const bar = $(".wz-bar"), n = split.needs, w = split.wants, sv = Math.max(split.savings, 0);
  bar.querySelector(".n").style.flexGrow = n; bar.querySelector(".w").style.flexGrow = w; bar.querySelector(".s").style.flexGrow = sv;
  const a = (n / split.income) * 100, b = ((n + w) / split.income) * 100;
  [[$("#wz-h1"), a, `Needs ${pct(n)}%`], [$("#wz-h2"), b, `Savings ${pct(sv)}%`]].forEach(([h, at, txt]) => {
    h.style.left = at + "%"; h.setAttribute("aria-valuenow", Math.round(at)); h.setAttribute("aria-valuetext", txt);
  });
  const pn = pct(n), pw = pct(w);   // savings is what is left, so the three always add up to 100%
  $("#wz-plan-sub").textContent = `For ${inr(split.income)} a month: ${pn}% needs, ${pw}% wants, ${Math.max(100 - pn - pw, 0)}% savings.`;
}
function paintAmounts() { ["needs", "wants", "savings"].forEach((k) => { $(`#wz-split [data-k="${k}"]`).textContent = inr(split[k]); }); }
function paintCats() {
  $("#wz-cats").innerHTML = split.categories.map((c) => `<li><label for="wzc-${esc(c.category)}">${esc(c.category)}<small>${c.kind === "need" ? "Need" : "Want"}</small></label>
    <span class="wz-cat-in"><span aria-hidden="true">₹</span><input id="wzc-${esc(c.category)}" data-cat="${esc(c.category)}" inputmode="numeric" value="${c.limit.toLocaleString("en-IN")}" aria-label="${esc(c.category)} monthly limit"></span></li>`).join("");
}
function drawPlan() {
  paintBar(); paintCats();
  const bar = $(".wz-bar");
  ["n", "w", "s"].forEach((k) => { bar.querySelector(`.${k}`).style.flexGrow = 0; });
  requestAnimationFrame(() => requestAnimationFrame(paintBar));
  ["needs", "wants", "savings"].forEach((k, i) => setTimeout(() => countUp($(`#wz-split [data-k="${k}"]`), split[k]), REDUCED ? 0 : 200 + i * 120));
}
async function preview() {      // new shares from the handles: the server shares them out by category again
  try {
    split = await api("/api/budget/split", { method: "POST", body: JSON.stringify({ income, needs_pct: shares.needs, wants_pct: shares.wants }) });
    limits = {}; paintBar(); paintAmounts(); paintCats();
  } catch (e) { toast(e.message, { kind: "bad" }); }
}
function recalcFromCats() {     // typed limits: totals are just the sums
  const cats = split.categories.map((c) => ({ ...c, limit: c.category in limits ? limits[c.category] : c.limit }));
  const needs = cats.filter((c) => c.kind === "need").reduce((t, c) => t + c.limit, 0);
  const wants = cats.filter((c) => c.kind === "want").reduce((t, c) => t + c.limit, 0);
  split = { ...split, categories: cats, needs, wants, savings: split.income - needs - wants };
  shares = { needs: pct(needs), wants: pct(wants) };
  paintBar(); paintAmounts();
  $("#wz-plan-yes").disabled = split.savings < 0;
}
$("#wz-cats").addEventListener("input", (e) => {
  const f = e.target.closest("input[data-cat]"); if (!f) return;
  const digits = f.value.replace(/\D/g, "").slice(0, 9);
  f.value = digits ? Number(digits).toLocaleString("en-IN") : "";
  limits[f.dataset.cat] = Number(digits) || 0;
  recalcFromCats();
});
$("#wz-adjust").onclick = () => {
  adjusting = !adjusting;
  const panel = $("#wz-adjust-panel"), btn = $("#wz-adjust");
  btn.setAttribute("aria-expanded", adjusting); btn.textContent = adjusting ? "Done adjusting" : "Adjust";
  $("#wz-bar-wrap").classList.toggle("adjusting", adjusting);
  ["#wz-h1", "#wz-h2"].forEach((h) => { $(h).tabIndex = adjusting ? 0 : -1; });
  panel.hidden = !adjusting;
  if (adjusting && !REDUCED) panel.animate([{ opacity: 0, transform: "translateY(-8px)" }, { opacity: 1, transform: "none" }], { duration: 360, easing: EASE });
};
$("#wz-reset").onclick = () => { shares = { needs: 50, wants: 30 }; preview(); };

// dragging a divider on the bar (1% steps); arrow keys move it too (Shift for 5%)
function moveHandle(which, at) {
  at = Math.max(0, Math.min(100, Math.round(at)));
  const edge = shares.needs + shares.wants;
  if (which === 1) { const n = Math.min(at, edge); shares = { needs: n, wants: edge - n }; }
  else { const e2 = Math.max(at, shares.needs); shares = { needs: shares.needs, wants: e2 - shares.needs }; }
  // move the picture at once, then ask the server for the category limits
  const n = Math.round(split.income * shares.needs / 100), w = Math.round(split.income * shares.wants / 100);
  split = { ...split, needs: n, wants: w, savings: split.income - n - w };
  paintBar(); paintAmounts();
  clearTimeout(previewTimer); previewTimer = setTimeout(preview, 180);
}
[[$("#wz-h1"), 1], [$("#wz-h2"), 2]].forEach(([h, which]) => {
  h.addEventListener("pointerdown", (e) => {
    if (!adjusting) return;
    e.preventDefault(); h.setPointerCapture(e.pointerId); h.classList.add("grab");
    const rect = $(".wz-bar").getBoundingClientRect();
    const move = (ev) => moveHandle(which, ((ev.clientX - rect.left) / rect.width) * 100);
    h.onpointermove = move;
    h.onpointerup = h.onpointercancel = () => { h.onpointermove = null; h.classList.remove("grab"); };
  });
  h.addEventListener("keydown", (e) => {
    const step = e.shiftKey ? 5 : 1, cur = which === 1 ? shares.needs : shares.needs + shares.wants;
    if (e.key === "ArrowLeft" || e.key === "ArrowDown") { e.preventDefault(); moveHandle(which, cur - step); }
    if (e.key === "ArrowRight" || e.key === "ArrowUp") { e.preventDefault(); moveHandle(which, cur + step); }
  });
});

let planSaved = false;
$("#wz-plan-yes").onclick = async (e) => {
  e.target.disabled = true;
  const all = Object.fromEntries(split.categories.map((c) => [c.category, c.limit]));
  try {
    await api("/api/budget/split", { method: "POST", body: JSON.stringify({ income, needs_pct: shares.needs, wants_pct: shares.wants, limits: all, save: true }) });
    planSaved = true; go("done");
  } catch (err) { toast(err.message, { kind: "bad" }); e.target.disabled = false; }
};
$("#wz-plan-no").onclick = async () => {   // keep the income, leave the budgets as they are
  try { await api("/api/income", { method: "PUT", body: JSON.stringify({ income }) }); } catch (_) { /* can be set on Plan */ }
  planSaved = false; go("done");
};

// ---------- 4. done: the check draws itself ----------
function drawDone() {
  $("#wz-done-sub").textContent = planSaved ? "Your budgets are ready." : income ? "Your income is saved. Budgets can wait." : "Add your income on Plan whenever you like.";
  const c = $(".wz-check");
  c.classList.remove("drawn"); void c.getBoundingClientRect(); c.classList.add("drawn");
}

// ---------- leaving: the setup sheet lifts away and the app settles in underneath ----------
async function finish(dest) {
  if (busy) return;
  busy = true;
  try { await api("/api/me/onboarded", { method: "POST" }); } catch (_) { /* the dashboard still works */ }
  if (!REDUCED) {
    await played($("#wz").animate([{ opacity: 1, transform: "none", filter: "blur(0)" }, { opacity: 0, transform: "scale(1.06)", filter: "blur(6px)" }],
      { duration: 420, easing: "cubic-bezier(.4,0,.2,1)", fill: "forwards" }), 420);
  }
  location.replace(dest);
}
$$("[data-finish]").forEach((b) => { b.onclick = () => finish(b.dataset.finish); });
$("#wz-skip").onclick = () => finish("/app?welcome=1");
$("#wz-back").onclick = () => {
  const p = path(), at = p.indexOf(current.dataset.step);
  if (at > 0) go(p[at - 1], -1);
};

// first screen: the mark draws itself, then the greeting rises
drawDots();
stagger(current, REDUCED ? 0 : 650);
