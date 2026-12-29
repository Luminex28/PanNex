/* PanNex website: navigation, buttons, platform detection, code blocks and the docs (search, contents). */
(function () {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  const SITE = window.SITE || {};

  /* ---- navigation: solid once you scroll, full-screen menu on small screens ---- */
  const nav = $("#nav"), menu = $(".nav-menu"), sheet = $("#nav-sheet");
  const onScroll = () => nav && nav.classList.toggle("scrolled", scrollY > 24);
  addEventListener("scroll", onScroll, { passive: true }); onScroll();
  function setMenu(open) {
    menu.setAttribute("aria-expanded", String(open)); sheet.classList.toggle("open", open);
    document.body.style.overflow = open ? "hidden" : "";
    if (open) $("a", sheet).focus();
  }
  if (menu) {
    menu.addEventListener("click", () => setMenu(menu.getAttribute("aria-expanded") !== "true"));
    sheet.addEventListener("click", (e) => { if (e.target.closest("a")) setMenu(false); });
    addEventListener("keydown", (e) => { if (e.key === "Escape" && sheet.classList.contains("open")) { setMenu(false); menu.focus(); } });
  }

  /* ---- buttons that lean a little towards the pointer ---- */
  if (matchMedia("(hover: hover) and (pointer: fine)").matches && !reduced()) {
    $$(".magnetic").forEach((b) => {
      b.addEventListener("pointermove", (e) => {
        const r = b.getBoundingClientRect(), x = (e.clientX - r.left - r.width / 2) / r.width, y = (e.clientY - r.top - r.height / 2) / r.height;
        b.style.transform = `translate(${x * 6}px, ${y * 5}px)`;
      });
      b.addEventListener("pointerleave", () => (b.style.transform = ""));
    });
  }

  /* ---- which computer is this? ---- */
  function platform() {
    const ua = navigator.userAgent, p = (navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || "";
    if (/Android|iPhone|iPad|iPod/i.test(ua) || (/Mac/i.test(p) && navigator.maxTouchPoints > 1)) return "phone";
    if (/CrOS/i.test(ua)) return "chromeos";
    if (/Win/i.test(p) || /Windows/i.test(ua)) return "windows";
    if (/Mac/i.test(p) || /Mac OS X/i.test(ua)) return "mac";
    if (/Linux|X11/i.test(p + ua)) return "linux";
    return "";
  }
  const RELEASE_KEY = "pannex-release";
  async function latestRelease() {   // cached for the tab: GitHub allows 60 unauthenticated requests an hour
    try { const c = JSON.parse(sessionStorage.getItem(RELEASE_KEY) || "null"); if (c && Date.now() - c.at < 36e5) return c.rel; } catch (_) {}
    const r = await fetch(SITE.api_latest_release, { headers: { Accept: "application/vnd.github+json" } });
    if (!r.ok) throw new Error("GitHub said " + r.status);
    const j = await r.json();
    const rel = { tag: j.tag_name, name: j.name, published: j.published_at, body: j.body || "", url: j.html_url,
      assets: (j.assets || []).map((a) => ({ name: a.name, size: a.size, url: a.browser_download_url })) };
    try { sessionStorage.setItem(RELEASE_KEY, JSON.stringify({ at: Date.now(), rel })); } catch (_) {}
    return rel;
  }
  const mb = (b) => (b / 1048576).toFixed(0) + " MB";
  const day = (iso) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" });
  window.PanNexSite = { platform, latestRelease, mb, day };

  // "Download for Desktop" links: name the visitor's system when it's one PanNex is built for
  const os = platform();
  $$("[data-dl-meta]").forEach((el) => {
    if (os === "windows") el.textContent = "Windows 10 and 11, free";
    else if (os === "linux") el.textContent = "AppImage, .deb and .pacman, free";
    else if (os === "mac" || os === "phone" || os === "chromeos") el.textContent = "Linux and Windows. On this device, use the web app";
  });

  /* ---- live demo buttons: start the demo without a page in between ---- */
  $$("[data-demo]").forEach((a) => a.addEventListener("click", async (e) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
    e.preventDefault();
    if (a.getAttribute("aria-busy") === "true") return;
    a.setAttribute("aria-busy", "true");
    try {
      const r = await fetch("/api/auth/guest", { method: "POST", headers: { "Content-Type": "application/json", "X-BB": "1" }, body: "{}" });
      location.href = r.ok ? SITE.app : SITE.demo;
    } catch (_) { location.href = SITE.demo; }
  }));

  /* ---- replay the intro (on the front page; elsewhere, go there and play it) ---- */
  $$("[data-replay-intro]").forEach((b) => {
    if (reduced()) { b.hidden = true; return; }
    b.addEventListener("click", () => {
      try { sessionStorage.removeItem("pannex-intro"); } catch (_) {}
      if (window.PanNexIntro) window.PanNexIntro.replay(); else location.href = "/?intro=1";
    });
  });

  /* ---- code blocks: light highlighting and a copy button ---- */
  const esc = (s) => s.replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));
  function highlight(code, lang) {
    return code.split("\n").map((line) => {
      if (lang === "json") return esc(line).replace(/(&quot;|")(.*?)\1(\s*:)?/g, (m, q, s, colon) => colon ? `<span class="tok-f">"${s}"</span>${colon}` : `<span class="tok-s">"${s}"</span>`);
      const prompt = /^(\$|PS&gt;|&gt;) /.exec(esc(line));
      let rest = esc(line);
      let out = "";
      if (prompt) { out = `<span class="tok-p">${prompt[0]}</span>`; rest = rest.slice(prompt[0].length); }
      const hash = rest.search(/(^|\s)#/);
      let comment = "";
      if (hash >= 0) { comment = `<span class="tok-c">${rest.slice(hash)}</span>`; rest = rest.slice(0, hash); }
      rest = rest.replace(/("[^"]*"|'[^']*')/g, '<span class="tok-s">$1</span>')
        .replace(/(^|\s)(--?[a-zA-Z][\w-]*)/g, '$1<span class="tok-f">$2</span>')
        .replace(/^(\s*)(sudo|chmod|python3?|pip|git|cd|apt|pacman|sha256sum|gunicorn|npm|source|export|set|curl|\.\/[\w.*-]+|~\/[\w./*-]+)\b/, '$1<span class="tok-k">$2</span>');
      return out + rest + comment;
    }).join("\n");
  }
  $$("pre[data-lang]").forEach((pre) => {
    const lang = pre.dataset.lang, raw = pre.textContent.replace(/^\n+|\s+$/g, "");
    const box = document.createElement("div"); box.className = "code" + (pre.dataset.label ? " labelled" : "");
    pre.replaceWith(box); box.appendChild(pre);
    pre.innerHTML = `<code>${highlight(raw, lang)}</code>`;
    if (pre.dataset.label) { const l = document.createElement("span"); l.className = "lang"; l.textContent = pre.dataset.label; box.prepend(l); }
    const btn = document.createElement("button"); btn.type = "button"; btn.className = "copy"; btn.textContent = "Copy";
    btn.setAttribute("aria-label", "Copy code");
    btn.addEventListener("click", async () => {
      const text = raw.split("\n").filter((l) => !/^\s*#/.test(l) || lang === "json").map((l) => l.replace(/^(\$|PS>|>) /, "")).join("\n");
      try { await navigator.clipboard.writeText(text); btn.textContent = "Copied"; } catch (_) { btn.textContent = "Select and copy"; }
      setTimeout(() => (btn.textContent = "Copy"), 1600);
    });
    box.appendChild(btn);
  });

  /* ---- docs: contents for this page, and search across all of them ---- */
  const toc = $("#toc"), prose = $(".prose[data-doc]");
  if (toc && prose) {
    const heads = $$("h2[id], h3[id]", prose);
    if (heads.length < 2) toc.hidden = true;
    heads.forEach((h) => { const a = document.createElement("a"); a.href = "#" + h.id; a.textContent = h.textContent; if (h.tagName === "H3") a.className = "sub"; toc.appendChild(a); });
    const links = $$("a", toc);
    const io = new IntersectionObserver((es) => {
      es.forEach((e) => { if (e.isIntersecting) links.forEach((a) => a.classList.toggle("on", a.getAttribute("href") === "#" + e.target.id)); });
    }, { rootMargin: "-90px 0px -70% 0px" });
    heads.forEach((h) => io.observe(h));
  }
  const search = $("#doc-search"), results = $("#doc-results");
  if (search && window.DOC_INDEX) {
    let sel = -1;
    const render = () => {
      const q = search.value.trim().toLowerCase();
      if (!q) { results.hidden = true; return; }
      const words = q.split(/\s+/);
      const hits = window.DOC_INDEX.map((e) => {
        const hay = (e.title + " " + e.page + " " + e.text).toLowerCase();
        const score = words.every((w) => hay.includes(w)) ? (e.title.toLowerCase().includes(q) ? 3 : 1) + (e.kind === "page" ? 1 : 0) : 0;
        return [score, e];
      }).filter((x) => x[0]).sort((a, b) => b[0] - a[0]).slice(0, 8);
      results.innerHTML = hits.length ? hits.map(([, e], i) => `<a href="${e.url}" class="${i === sel ? "sel" : ""}">${esc(e.title)}<small>${esc(e.page)}</small></a>`).join("")
        : `<p>Nothing matches “${esc(search.value)}”. Try fewer words.</p>`;
      results.hidden = false;
    };
    search.addEventListener("input", () => { sel = -1; render(); });
    search.addEventListener("keydown", (e) => {
      const items = $$("a", results);
      if (e.key === "ArrowDown") { sel = Math.min(items.length - 1, sel + 1); render(); e.preventDefault(); }
      else if (e.key === "ArrowUp") { sel = Math.max(0, sel - 1); render(); e.preventDefault(); }
      else if (e.key === "Enter" && items[Math.max(0, sel)]) { location.href = items[Math.max(0, sel)].href; }
      else if (e.key === "Escape") { search.value = ""; results.hidden = true; }
    });
    search.addEventListener("blur", () => setTimeout(() => (results.hidden = true), 150));
    addEventListener("keydown", (e) => {
      if (e.key === "/" && document.activeElement !== search && !/input|textarea|select/i.test(document.activeElement.tagName)) { e.preventDefault(); search.focus(); }
    });
  }
})();
