// PanNex Dashboard tour: shown once, the first time a new account reaches the Dashboard after the welcome flow.
// A spotlight glides from card to card with one short line each; Next / Back / Skip, arrow keys and Esc work.
(() => {
  const REDUCED = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const phone = () => innerWidth < 1100;          // below this the sidebar becomes the bottom tab bar
  const STEPS = [
    { el: ".kpis .kpi:nth-child(1)", t: "Balance", d: "What’s left of this month’s income, and about how much you can spend a day." },
    { el: ".kpis .kpi:nth-child(2)", t: "Expenses", d: "Everything you’ve spent this month. The bar fills up towards your spending cap." },
    { el: ".kpis .kpi:nth-child(3)", t: "Savings", d: "What you’re on track to keep this month. Tap it to see your goals." },
    { el: ".c-chart", t: "Spending pace", d: "One bar per day. The dashed line is your daily budget; striped bars went over it." },
    { el: ".c-pacing", t: "Monthly pacing", d: "How the month splits into needs and wants, with a note if a category runs over." },
    { el: "#unusual", t: "Unusual spending", d: "Anything out of the ordinary for you, like a duplicate charge or a sudden jump." },
    { el: ".c-bills", t: "Upcoming bills", d: "Rent and subscriptions you add here post themselves every month." },
    { el: ".c-recent", t: "Recent activity", d: "Your latest expenses. Tap a category to filter them." },
    { el: () => (phone() ? ".tabbar .tab.add" : ".head-actions .btn.accent"), t: "Add an expense", d: "Type an amount and tap a category, or just say “coffee 80 and lunch 200”." },
    { el: () => (phone() ? ".head-actions a[href='/app/budgets']" : ".sidebar a[href='/app/budgets']"), t: "Plan", d: "Your income, budgets, savings goals and bills live here." },
    { el: () => (phone() ? ".tabbar" : ".side-nav"), t: "Everything else", d: "Insights for charts and tips, Expenses for the full list, Split bills for shared costs, and the Assistant for questions." },
  ];
  let i = 0, target = null;

  const ring = document.createElement("div"); ring.className = "tour-ring"; ring.setAttribute("aria-hidden", "true");
  const tip = document.createElement("div"); tip.className = "tour-tip"; tip.setAttribute("role", "dialog"); tip.setAttribute("aria-modal", "true");
  tip.setAttribute("aria-labelledby", "tour-t"); tip.tabIndex = -1;
  tip.innerHTML = `<div class="tour-head"><span class="tour-count" id="tour-count"></span><button type="button" class="tour-skip" data-a="skip">Skip tour</button></div>
    <h2 id="tour-t"></h2><p id="tour-d"></p>
    <div class="tour-nav"><button type="button" class="tour-back" data-a="back">Back</button><button type="button" class="tour-next" data-a="next">Next</button></div>`;
  const shield = document.createElement("div"); shield.className = "tour-shield";   // clicks outside do nothing while touring

  const pick = (s) => { const sel = typeof s.el === "function" ? s.el() : s.el; const el = document.querySelector(sel); return el && el.offsetParent !== null ? el : null; };

  function place() {
    if (!target) return;
    const r = target.getBoundingClientRect(), pad = 8, vw = innerWidth, vh = innerHeight;
    Object.assign(ring.style, { left: `${r.left - pad}px`, top: `${r.top - pad}px`, width: `${r.width + pad * 2}px`, height: `${r.height + pad * 2}px` });
    const tw = Math.min(340, vw - 32), th = tip.offsetHeight || 180;
    const below = r.bottom + pad + 14 + th < vh - 8, above = r.top - pad - 14 - th > 8;
    let top = below ? r.bottom + pad + 14 : above ? r.top - pad - 14 - th : Math.max(16, vh - th - 16);
    let left = Math.min(Math.max(16, r.left + r.width / 2 - tw / 2), vw - tw - 16);
    Object.assign(tip.style, { width: `${tw}px`, left: `${left}px`, top: `${top}px` });
    tip.dataset.side = below ? "below" : above ? "above" : "over";
  }

  async function show(n, dir = 1) {
    let k = n;
    while (k >= 0 && k < STEPS.length && !pick(STEPS[k])) k += dir;   // a card that isn't on this screen is skipped
    if (k < 0) k = 0;
    if (k >= STEPS.length) return finish();
    i = k; target = pick(STEPS[i]);
    const r = target.getBoundingClientRect();
    if (r.top < 70 || r.bottom > innerHeight - 90) {                 // bring it into view first, then move the light
      target.scrollIntoView({ block: r.height > innerHeight * 0.6 ? "start" : "center", behavior: REDUCED ? "auto" : "smooth" });
      await new Promise((res) => setTimeout(res, REDUCED ? 0 : 420));
    }
    $("#tour-t").textContent = STEPS[i].t; $("#tour-d").textContent = STEPS[i].d;
    const total = STEPS.filter(pick).length, at = STEPS.slice(0, i + 1).filter(pick).length;
    $("#tour-count").textContent = `${at} of ${total}`;
    tip.querySelector(".tour-back").style.visibility = at > 1 ? "" : "hidden";
    tip.querySelector(".tour-next").textContent = at === total ? "Done" : "Next";
    place();
    if (!REDUCED) tip.animate([{ opacity: 0, transform: `translateY(${tip.dataset.side === "above" ? 6 : -6}px)` }, { opacity: 1, transform: "none" }], { duration: 320, easing: "cubic-bezier(.32,.72,0,1)" });
    tip.focus({ preventScroll: true });
  }

  async function finish() {
    document.removeEventListener("keydown", keys); removeEventListener("resize", place); removeEventListener("scroll", place, true);
    try { await api("/api/me/onboarded", { method: "POST", body: JSON.stringify({ step: "tour" }) }); } catch (_) { /* shows nothing again this visit anyway */ }
    const parts = [ring, tip, shield];
    if (!REDUCED) parts.forEach((p) => p.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 260, fill: "forwards" }));
    setTimeout(() => parts.forEach((p) => p.remove()), REDUCED ? 0 : 280);
    document.body.classList.remove("touring");
    scrollTo({ top: 0, behavior: REDUCED ? "auto" : "smooth" });
  }

  function keys(e) {
    if (e.key === "Escape") finish();
    else if (e.key === "ArrowRight") show(i + 1, 1);
    else if (e.key === "ArrowLeft") show(i - 1, -1);
  }
  tip.addEventListener("click", (e) => {
    const a = e.target.closest("[data-a]")?.dataset.a;
    if (a === "next") show(i + 1, 1); else if (a === "back") show(i - 1, -1); else if (a === "skip") finish();
  });

  // start once the Dashboard has its numbers and the arrival animation has settled
  const start = () => {
    document.body.append(shield, ring, tip); document.body.classList.add("touring");
    document.addEventListener("keydown", keys); addEventListener("resize", place); addEventListener("scroll", place, true);
    show(0);
  };
  const t0 = Date.now();
  (function wait() {
    const ready = $("#k1-v") && $("#k1-v").textContent.trim() !== "…";
    if (ready || Date.now() - t0 > 4000) setTimeout(start, document.body.classList.contains("arrive") ? 900 : 300);
    else setTimeout(wait, 120);
  })();
})();
