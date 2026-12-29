/* Front page: the dashboard preview, charts, story sections and the assistant example, all from window.SAMPLE. */
(function () {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const S = window.SAMPLE, html = document.documentElement;
  const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  const inr = (n) => "₹" + Math.round(n).toLocaleString("en-IN");
  const CAT = Object.fromEntries(S.categories.map((c) => [c.name, c]));
  const ico = (name) => `<svg aria-hidden="true"><use href="#i-${name}"/></svg>`;
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const state = { cats: S.categories.map((c) => ({ ...c })), spent: S.spent };

  /* ---------------- charts ---------------- */
  const R = 52, C = 2 * Math.PI * R;
  function donut(svg, data, opts = {}) {
    const total = data.reduce((a, c) => a + c.spent, 0);
    let off = 0, gap = data.length > 1 ? 1.6 : 0;
    svg.innerHTML = `<circle class="track" cx="66" cy="66" r="${R}"/>` + data.map((c, i) => {
      const len = Math.max(0, c.spent / total * C - gap);
      const el = `<circle data-i="${i}" cx="66" cy="66" r="${R}" stroke="${c.color}" stroke-dasharray="${opts.empty ? 0 : len} ${C}" data-len="${len}" stroke-dashoffset="${-off}"><title>${esc(c.name)}: ${inr(c.spent)}</title></circle>`;
      off += c.spent / total * C; return el;
    }).join("");
  }
  function drawIn(svg) { requestAnimationFrame(() => $$("circle[data-len]", svg).forEach((c) => c.setAttribute("stroke-dasharray", `${c.dataset.len} ${C}`))); }
  window.PanNexCharts = { donut, drawIn };

  function legend(ul, data, svg, center) {
    const total = data.reduce((a, c) => a + c.spent, 0);
    ul.innerHTML = data.map((c, i) => `<li data-i="${i}" tabindex="0"><i style="--c:${c.color}"></i><span>${esc(c.name)}</span><b>${inr(c.spent)}</b></li>`).join("");
    const focus = (i) => {
      $$("circle[data-i]", svg).forEach((el) => { el.classList.toggle("dim", i != null && +el.dataset.i !== i); el.classList.toggle("hot", +el.dataset.i === i); });
      $$("li", ul).forEach((li) => li.classList.toggle("hot", +li.dataset.i === i));
      if (center) {
        center.v.textContent = i == null ? inr(total) : inr(data[i].spent);
        center.l.textContent = i == null ? center.all : `${data[i].name}, ${Math.round(data[i].spent / total * 100)}%`;
      }
    };
    const on = (e) => { const t = e.target.closest("[data-i]"); if (t) focus(+t.dataset.i); };
    [ul, svg].forEach((el) => { el.addEventListener("pointerover", on); el.addEventListener("focusin", on); el.addEventListener("pointerleave", () => focus(null)); el.addEventListener("focusout", () => focus(null)); });
  }

  function bars(box, labels, series, opts = {}) {
    const max = Math.max(...series.map((s) => s[1]), opts.line || 0) * 1.12;
    box.innerHTML = series.map(([l, v], i) => {
      const over = opts.line && v > opts.line;
      return `<div class="b ${opts.hi === i ? "hi" : ""} ${over ? "over" : ""}" tabindex="0" style="--h:0%;${over ? `--cut:${opts.line / v * 100}%` : ""}" data-h="${v / max * 100}" aria-label="${esc(l)}: ${inr(v)}"><i></i><em>${inr(v)}</em></div>`;
    }).join("") + (opts.line ? `<div class="line" style="--y:${opts.line / max * 100}%"><span>${inr(opts.line)} a day</span></div>` : "");
    labels.innerHTML = series.map(([l]) => `<span>${esc(l)}</span>`).join("");
    grow(box);
  }
  function grow(box) {
    const go = () => $$(".b", box).forEach((b, i) => setTimeout(() => b.style.setProperty("--h", b.dataset.h + "%"), reduced() ? 0 : i * 45));
    whenSeen(box, go);
  }
  function whenSeen(el, fn, margin = "0px 0px -12% 0px") {
    if (!("IntersectionObserver" in window)) return fn();
    const io = new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) { io.disconnect(); fn(); } }), { rootMargin: margin });
    io.observe(el);
  }

  /* ---------------- figures that count up ---------------- */
  function count(el, to, from = 0, ms = 1400) {
    if (reduced()) { el.textContent = inr(to); return; }
    const t0 = performance.now();
    const tick = (now) => {
      const p = Math.min(1, (now - t0) / ms), e = 1 - Math.pow(1 - p, 4);
      el.textContent = inr(from + (to - from) * e);
      if (p < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }

  /* ---------------- the dashboard preview ---------------- */
  const heroDonut = $("#hero-donut"), heroLegend = $("#hero-legend");
  const topCats = () => {   // the legend shows the five biggest, the rest as Other
    const s = [...state.cats].sort((a, b) => b.spent - a.spent), top = s.slice(0, 5), rest = s.slice(5).reduce((a, c) => a + c.spent, 0);
    return rest ? top.concat([{ name: "Other", spent: rest, color: "#59626B" }]) : top;
  };
  function drawHeroDonut(animate) {
    const d = topCats();
    donut(heroDonut, d, { empty: animate }); legend(heroLegend, d, heroDonut);
    if (animate) drawIn(heroDonut);
  }
  function setPace(which) {
    $$("[data-pace]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.pace === which)));
    if (which === "week") bars($("#pace-bars"), $("#pace-labels"), S.week, { line: S.daily_budget, hi: S.week.length - 1 });
    else bars($("#pace-bars"), $("#pace-labels"), S.month_weeks, { hi: S.month_weeks.length - 1 });
  }
  $$("[data-pace]").forEach((b) => b.addEventListener("click", () => setPace(b.dataset.pace)));

  function updateKpis(fromSpent) {
    const cap = S.categories.reduce((a, c) => a + c.cap, 0), saved = S.income - state.spent;
    count($('[data-k="spent"]'), state.spent, fromSpent); count($('[data-k="balance"]'), saved, S.income - fromSpent);
    count($('[data-k="saved"]'), saved, S.income - fromSpent); count($('[data-k="spent-c"]'), state.spent, fromSpent);
    $('[data-k="cap-pct"]').textContent = Math.round(state.spent / cap * 100) + "% of cap";
    $('[data-k="cap-bar"]').style.setProperty("--w", Math.min(100, state.spent / cap * 100) + "%");
    $('[data-k="save-pct"]').textContent = Math.max(0, Math.round(saved / S.income * 100)) + "% of income";
    $('[data-k="save-bar"]').style.setProperty("--w", Math.max(0, saved / S.income * 100) + "%");
  }

  function revealHero() {
    $$("[data-count]").forEach((el) => count(el, +el.dataset.count, 0, 1600));
    const sb = $('[data-k="save-bar"]'), cb = $('[data-k="cap-bar"]');
    [sb, cb].forEach((b) => { const w = b.style.getPropertyValue("--w"); b.style.setProperty("--w", "0%"); requestAnimationFrame(() => requestAnimationFrame(() => b.style.setProperty("--w", w))); });
    drawHeroDonut(true); setPace("week");
  }
  if (html.classList.contains("intro-on")) {
    drawHeroDonut(false); setPace("week");
    document.addEventListener("pannex:intro-done", revealHero, { once: true });
  } else {
    requestAnimationFrame(() => requestAnimationFrame(() => html.classList.remove("pre")));
    revealHero();
  }

  // the tilt follows the pointer a little, and settles flat as you scroll past
  const dash = $("#dash");
  if (dash && matchMedia("(hover: hover) and (pointer: fine)").matches && !reduced()) {
    let tx = 0, ty = 0, cx = 0, cy = 0, live = false;
    const loop = () => { cx += (tx - cx) * .08; cy += (ty - cy) * .08; dash.style.setProperty("--ry", cx.toFixed(2) + "deg"); dash.style.setProperty("--rx", (Math.max(1.5, 9 - scrollY / 60) + cy).toFixed(2) + "deg");
      if (Math.abs(tx - cx) > .01 || Math.abs(ty - cy) > .01) requestAnimationFrame(loop); else live = false; };
    const kick = () => { if (!live) { live = true; requestAnimationFrame(loop); } };
    dash.style.transition = "none";
    $(".stage").addEventListener("pointermove", (e) => { const r = dash.getBoundingClientRect(); tx = ((e.clientX - r.left) / r.width - .5) * 4; ty = -((e.clientY - r.top) / r.height - .5) * 3; kick(); });
    $(".stage").addEventListener("pointerleave", () => { tx = ty = 0; kick(); });
    addEventListener("scroll", kick, { passive: true });
  }

  // try it: "chai 20, auto 80" adds two expenses, sorted by the same kind of keyword rules PanNex uses
  const KEYS = [["Food & Dining", /chai|tea|coffee|lunch|dinner|breakfast|snack|swiggy|zomato|pizza|biryani|cafe|restaurant|food|samosa|dosa|burger|maggi|juice/],
    ["Transport", /auto|uber|ola|rapido|metro|bus|cab|taxi|petrol|fuel|train|rickshaw|parking|toll/],
    ["Groceries", /grocer|milk|vegetable|veggies|fruit|bigbasket|blinkit|zepto|dmart|eggs|bread|atta|rice|dal/],
    ["Shopping", /shirt|shoes|amazon|flipkart|myntra|clothes|jeans|bag|watch|shop/],
    ["Entertainment", /movie|netflix|spotify|hotstar|game|concert|pvr|show|prime/],
    ["Health", /medicine|pharmacy|doctor|clinic|gym|tablet|chemist/],
    ["Bills & Utilities", /electricity|wifi|internet|recharge|bill|rent|gas|water|dth/]];
  function parse(text) {
    return text.split(/,|\band\b|\n|;/i).map((p) => p.trim()).filter(Boolean).map((p) => {
      const m = p.match(/(?:₹|rs\.?\s*)?(\d[\d,]*(?:\.\d+)?)\s*(k\b)?/i);
      if (!m) return null;
      let a = parseFloat(m[1].replace(/,/g, "")) * (m[2] ? 1000 : 1);
      if (!(a > 0) || a > 1e6) return null;
      const d = p.replace(m[0], "").replace(/\b(for|on|spent|paid|rs|rupees|inr)\b/gi, "").replace(/\s+/g, " ").trim() || "Expense";
      const hit = KEYS.find(([, re]) => re.test(d.toLowerCase()));
      return { d: d[0].toUpperCase() + d.slice(1), c: hit ? hit[0] : "Food & Dining", a: Math.round(a), guess: !hit };
    }).filter(Boolean);
  }
  const quick = $("#quick"), msg = $("#quick-msg"), act = $("#activity");
  quick && quick.addEventListener("submit", (e) => {
    e.preventDefault();
    const input = $("#quick-in"), items = parse(input.value || input.placeholder);
    if (!items.length) { msg.style.color = "var(--amber)"; msg.textContent = "Add an amount, like “chai 20”."; return; }
    const before = state.spent;
    items.slice(0, 4).forEach((it) => {
      const c = CAT[it.c], cat = state.cats.find((x) => x.name === it.c);
      cat.spent += it.a; state.spent += it.a;
      const li = document.createElement("li"); li.className = "txn new"; li.style.setProperty("--c", c.color);
      li.innerHTML = `<span class="ci">${ico(c.icon)}</span><span><b>${esc(it.d)}</b><small>${esc(it.c)} · Just now</small></span><span class="amt">−${inr(it.a)}</span>`;
      act.prepend(li);
    });
    while (act.children.length > 5) act.lastElementChild.remove();
    msg.style.color = "";
    msg.textContent = `Added ${items.length === 1 ? "1 expense" : items.length + " expenses"}: ` + items.map((i) => `${i.d} to ${i.c}`).join(", ") + ".";
    input.value = "";
    updateKpis(before); drawHeroDonut(false);
  });

  /* ---------------- A: every transaction tells a story ---------------- */
  const flow = $("#flow");
  if (flow) {
    const FLOW_CATS = ["Food & Dining", "Transport", "Groceries", "Shopping"];
    const totals = Object.fromEntries(FLOW_CATS.map((n) => [n, Math.round(CAT[n].spent * .7)]));
    flow.innerHTML = `<div class="flow"><div class="flow-in" id="flow-in"></div><div class="buckets">${FLOW_CATS.map((n) => `
      <div class="bucket" data-b="${esc(n)}" style="--c:${CAT[n].color}"><div class="t"><span>${esc(n)}</span><b class="num">${inr(totals[n])}</b></div>
      <div class="bar"><i style="--w:${Math.min(100, totals[n] / (CAT[n].cap || 1) * 100)}%"></i></div></div>`).join("")}</div></div>
      <span class="source" id="flow-src">Typed: <b>chai 20, auto 80</b></span>`;
    const SEQ = [
      { src: "Typed: <b>chai 20, auto 80</b>", items: [["Chai", "Food & Dining", 20], ["Auto", "Transport", 80]] },
      { src: "Sorted by <b>built-in rules</b>", items: [["Swiggy dinner", "Food & Dining", 420], ["Ola to office", "Transport", 186], ["Blinkit order", "Groceries", 612], ["Myntra sneakers", "Shopping", 1899], ["Cafe coffee with friends", "Food & Dining", 340]] },
      { src: "Read from <b>statement.csv</b>", items: [["UPI/ZOMATO", "Food & Dining", 389], ["UPI/IRCTC", "Transport", 655], ["POS/DMART", "Groceries", 1430], ["UPI/AMAZON", "Shopping", 799], ["UPI/UBER", "Transport", 230], ["UPI/BIGBASKET", "Groceries", 920]] },
    ];
    let step = 0, timer = 0, visible = false;
    const inBox = $("#flow-in"), src = $("#flow-src");
    function drop([d, c, a], i, gap) {
      const cc = CAT[c], el = document.createElement("div");
      el.className = "txn"; el.style.setProperty("--c", cc.color); el.style.opacity = "0"; el.style.transform = "translateY(-30px)";
      el.innerHTML = `<span class="ci">${ico(cc.icon)}</span><span><b>${esc(d)}</b><small>${esc(c)}</small></span><span class="amt">−${inr(a)}</span>`;
      inBox.appendChild(el);
      requestAnimationFrame(() => requestAnimationFrame(() => { el.style.opacity = "1"; el.style.transform = "translateY(" + (i % 2) * 58 + "px)"; }));
      setTimeout(() => {
        const b = flow.querySelector(`[data-b="${CSS.escape(c)}"]`);
        const r1 = el.getBoundingClientRect(), r2 = b.getBoundingClientRect();
        el.style.transform = `translate(${r2.left - r1.left}px, ${(i % 2) * 58 + r2.top - r1.top}px) scale(.6)`; el.style.opacity = "0";
        setTimeout(() => {
          el.remove(); totals[c] += a;
          $("b", b).textContent = inr(totals[c]); b.classList.remove("pulse"); void b.offsetWidth; b.classList.add("pulse");
          $(".bar i", b).style.setProperty("--w", Math.min(100, totals[c] / (CAT[c].cap || 1) * 100) + "%");
        }, 700);
      }, gap * .9);
    }
    function play() {
      clearTimeout(timer);
      if (!visible) return;
      const seq = SEQ[step]; src.innerHTML = seq.src;
      const gap = step === 2 ? 650 : 1100;
      seq.items.forEach((it, i) => setTimeout(() => visible && drop(it, i, gap), i * gap));
      timer = setTimeout(play, seq.items.length * gap + 1400);
    }
    $$("#flow-steps .step").forEach((s) => new IntersectionObserver((es) => es.forEach((e) => {
      if (e.isIntersecting) { $$("#flow-steps .step").forEach((x) => x.classList.toggle("on", x === s)); if (step !== +s.dataset.step) { step = +s.dataset.step; play(); } }
    }), { rootMargin: "-45% 0px -45% 0px" }).observe(s));
    $$("#flow-steps .step")[0].classList.add("on");
    new IntersectionObserver((es) => es.forEach((e) => { const was = visible; visible = e.isIntersecting && !reduced(); if (visible && !was) play(); })).observe(flow);
  }

  /* ---------------- B: see where it all goes ---------------- */
  const bigDonut = $("#big-donut");
  if (bigDonut) {
    donut(bigDonut, S.categories, { empty: true });
    legend($("#big-legend"), S.categories, bigDonut, { v: $("#big-donut-v"), l: $("#big-donut-l"), all: "all categories" });
    whenSeen(bigDonut, () => drawIn(bigDonut));
    const tabs = $$('.chart-tabs [role="tab"]');
    const drawn = {};
    const draw = {
      trend: () => bars($("#trend-bars"), $("#trend-labels"), S.trend, { hi: S.trend.length - 1 }),
      pace: () => bars($("#pace2-bars"), $("#pace2-labels"), S.week, { line: S.daily_budget, hi: S.week.length - 1 }),
      nws: () => {
        const need = S.categories.filter((c) => c.kind === "need").reduce((a, c) => a + c.spent, 0);
        const want = S.categories.filter((c) => c.kind === "want").reduce((a, c) => a + c.spent, 0);
        const save = S.income - need - want, p = (v) => Math.round(v / S.income * 100);
        $("#nws").innerHTML = `<div class="stack"><i style="flex:0 0 0%;background:#8796A5" data-f="${p(need)}">${p(need)}%</i><i style="flex:0 0 0%;background:var(--gold)" data-f="${p(want)}">${p(want)}%</i><i style="flex:0 0 0%;background:var(--mint)" data-f="${p(save)}">${p(save)}%</i></div>
          <div class="guide" title="The 50/30/20 guide"><i style="flex:0 0 50%;background:#8796A5"></i><i style="flex:0 0 30%;background:var(--gold)"></i><i style="flex:0 0 20%;background:var(--mint)"></i></div>
          <div class="rows"><div><small>Needs</small><b>${inr(need)}</b><small>Guide: 50%. Rent, bills, groceries, travel, health</small></div>
          <div><small>Wants</small><b>${inr(want)}</b><small>Guide: 30%. Eating out, shopping, fun</small></div>
          <div><small>Saved</small><b style="color:var(--mint)">${inr(save)}</b><small>Guide: 20%. ${p(save) < 20 ? `${inr(S.income * .2 - save)} short of it this month` : "On track"}</small></div></div>`;
        requestAnimationFrame(() => requestAnimationFrame(() => $$("#nws .stack i").forEach((i) => (i.style.flexBasis = i.dataset.f + "%"))));
      },
    };
    function select(tab) {
      tabs.forEach((t) => { const on = t === tab; t.setAttribute("aria-selected", String(on)); t.tabIndex = on ? 0 : -1; $("#" + t.getAttribute("aria-controls")).hidden = !on; });
      const k = tab.id.slice(2);
      if (draw[k] && !drawn[k]) { drawn[k] = 1; draw[k](); }
      if (k === "cat") { donut(bigDonut, S.categories, { empty: true }); drawIn(bigDonut); }
    }
    tabs.forEach((t, i) => {
      t.addEventListener("click", () => select(t));
      t.addEventListener("keydown", (e) => {
        const d = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[e.key];
        if (d) { e.preventDefault(); const n = tabs[(i + d + tabs.length) % tabs.length]; n.focus(); select(n); }
      });
    });
  }

  /* ---------------- C: small decisions ---------------- */
  const capBars = $("#cap-bars");
  if (capBars) {
    const capped = S.categories.filter((c) => c.cap).slice(1, 5);
    capBars.innerHTML = capped.map((c) => { const pct = Math.round(c.spent / c.cap * 100);
      return `<div class="cat-bar"><div class="t"><span>${esc(c.name)}</span><b>${inr(c.spent)} <span style="color:var(--text-3)">of ${inr(c.cap)}</span></b></div>
        <div class="track"><i style="--w:0%;--c:${pct > 100 ? "var(--red)" : pct >= 80 ? "var(--amber)" : c.color}" data-w="${Math.min(100, pct)}%"></i></div></div>`; }).join("");
    whenSeen(capBars, () => $$("i[data-w]", capBars).forEach((i) => i.style.setProperty("--w", i.dataset.w)));
    // the same wording PanNex uses when you add an expense
    $("#alerts").innerHTML = S.categories.filter((c) => c.cap && c.spent / c.cap >= .8).sort((a, b) => b.spent / b.cap - a.spent / a.cap).filter((c) => c.kind === "want").slice(0, 2).map((c) => {
      const pct = Math.round(c.spent / c.cap * 100);
      return `<div class="alert ${pct > 100 ? "over" : ""}"><i></i><span>${pct > 100 ? `${esc(c.name)} is over budget (${pct}% used).` : `Heads up: ${esc(c.name)} is at ${pct}% of its budget.`}</span></div>`;
    }).join("");

    const sel = $("#wi-cat"), pct = $("#wi-pct");
    sel.innerHTML = S.categories.filter((c) => c.kind === "want" || c.name === "Transport").map((c) => `<option>${esc(c.name)}</option>`).join("");
    const calc = () => {
      const c = CAT[sel.value], p = +pct.value, save = Math.round(c.spent * p / 100);
      $("#wi-pct-v").textContent = p + "%"; pct.style.setProperty("--p", ((p - 5) / 45 * 100) + "%");
      $("#wi-month").textContent = inr(save); $("#wi-year").textContent = inr(save * 12);
    };
    sel.addEventListener("change", calc); pct.addEventListener("input", calc); calc();
  }

  /* ---------------- D: the assistant ---------------- */
  const food = CAT["Food & Dining"], shop = CAT["Shopping"];
  const cap = S.categories.reduce((a, c) => a + c.cap, 0), left = cap - S.spent;
  const QA = [
    ["Why did I spend more this month?", `You've spent ${inr(S.spent)} so far this month, ${inr(S.spent - S.last_spent)} more than in November. Most of the rise is Food & Dining, up ${inr(food.spent - food.last)} to ${inr(food.spent)}, mostly delivery orders. Shopping is up ${inr(shop.spent - shop.last)} and is now over its ${inr(shop.cap)} budget.`],
    ["How much can I spend today?", `You have ${inr(left)} left under your spending cap for December. Spread over today and the two days after, that's about ${inr(left / 3)} a day.`],
    ["Where can I cut back?", `Food & Dining is your biggest flexible cost at ${inr(food.spent)}. Cutting it by 20% would save about ${inr(food.spent * .2)} a month, or roughly ${inr(Math.round(food.spent * .2 * 12 / 100) * 100)} a year towards your goals.`],
  ];
  const log = $("#chat-log");
  let asking = 0;
  function ask(i) {
    const id = ++asking;
    $$(".chip").forEach((c) => c.setAttribute("aria-pressed", String(+c.dataset.q === i)));
    log.innerHTML = "";
    const me = document.createElement("div"); me.className = "msg me"; me.textContent = QA[i][0]; log.appendChild(me);
    const typing = document.createElement("div"); typing.className = "typing"; typing.innerHTML = "<i></i><i></i><i></i>";
    requestAnimationFrame(() => me.classList.add("in"));
    setTimeout(() => { if (id !== asking) return; log.appendChild(typing); requestAnimationFrame(() => typing.classList.add("in")); }, 500);
    setTimeout(() => {
      if (id !== asking) return;
      typing.remove();
      const bot = document.createElement("div"); bot.className = "msg bot"; log.appendChild(bot);
      requestAnimationFrame(() => bot.classList.add("in"));
      const words = QA[i][1].split(" "); let n = 0;
      const out = document.createElement("span"); bot.appendChild(out);
      const tick = () => {
        if (id !== asking) return;
        n += 2; out.textContent = words.slice(0, n).join(" ");
        if (n < words.length) setTimeout(tick, reduced() ? 0 : 45);
        else { const s = document.createElement("small"); s.className = "src"; s.textContent = "Gemini AI"; bot.appendChild(s); }
      };
      tick();
    }, reduced() ? 50 : 1500);
  }
  if (log) {
    $$(".chip").forEach((c) => c.addEventListener("click", () => ask(+c.dataset.q)));
    whenSeen($("#chat"), () => ask(0), "0px 0px -25% 0px");
  }

  /* ---------------- privacy: hold the orbit still for reduced motion ---------------- */
  const vault = $("#vault");
  if (vault && reduced() && vault.pauseAnimations) vault.pauseAnimations();

  /* ---------------- open source: the visitor's currency, and live GitHub numbers ---------------- */
  if (window.PanNexNotes) $$("[data-cur-sym]").forEach((el) => (el.textContent = window.PanNexNotes.symbol(window.PanNexNotes.currency())));
  const stats = $("#gh-stats");
  if (stats) whenSeen(stats.parentElement, async () => {
    const SITE = window.SITE, note = $("#gh-note");
    try {
      const cacheKey = "pannex-gh";
      let d = null;
      try { const c = JSON.parse(sessionStorage.getItem(cacheKey) || "null"); if (c && Date.now() - c.at < 36e5) d = c.d; } catch (_) {}
      if (!d) {
        const [repo, contrib, rel] = await Promise.all([fetch(SITE.api_repo).then((r) => r.ok ? r.json() : Promise.reject(r.status)),
          fetch(SITE.api_contributors).then((r) => r.ok ? r.json() : []), window.PanNexSite.latestRelease().catch(() => null)]);
        d = { stars: repo.stargazers_count, forks: repo.forks_count, contributors: Array.isArray(contrib) ? contrib.length : null, release: rel && rel.tag, date: rel && rel.published };
        try { sessionStorage.setItem(cacheKey, JSON.stringify({ at: Date.now(), d })); } catch (_) {}
      }
      $('[data-gh="stars"]').textContent = d.stars.toLocaleString();
      $('[data-gh="forks"]').textContent = d.forks.toLocaleString();
      $('[data-gh="contributors"]').textContent = d.contributors == null ? "–" : d.contributors.toLocaleString();
      $('[data-gh="release"]').textContent = d.release || "–";
      if (d.date) $('[data-gh="release-date"]').textContent = "Latest release, " + window.PanNexSite.day(d.date);
      stats.hidden = false; note.textContent = "Live from GitHub.";
    } catch (_) { note.textContent = "GitHub's numbers couldn't be loaded just now. They're always on the project page."; }
  });

  /* ---------------- the closing section: a few notes from the opening ---------------- */
  const fl = $("#floaters");
  if (fl && window.PanNexNotes) whenSeen(fl, async () => {
    try { await Promise.race([document.fonts.ready, new Promise((r) => setTimeout(r, 800))]); } catch (_) {}
    const cur = window.PanNexNotes.currency();
    const spots = [[6, 16, -14, 8, 0, 21], [80, 10, 10, -6, 2, 17], [14, 70, 6, -10, 1, 24], [74, 66, -8, 12, 3, 19], [44, 4, 4, -4, 0, 26], [90, 44, -12, 4, 4, 15]];
    spots.slice(0, innerWidth < 700 ? 3 : 6).forEach(([x, y, r0, r1, b, d], i) => {
      const img = new Image(); img.alt = ""; img.src = window.PanNexNotes.image(cur, i % 4, 360);
      img.style.cssText = `left:${x}%;top:${y}%;--r0:${r0}deg;--r1:${r1}deg;--b:${b}px;--d:${d}s`;
      fl.appendChild(img);
    });
  }, "200px");
})();
