// Minimal service worker: makes BudgetBuddy installable and caches static assets.
// Pages and API calls always go to the network so numbers are never stale.
const CACHE = "budgetbuddy-v2";
self.addEventListener("install", (e) => { self.skipWaiting(); e.waitUntil(caches.open(CACHE).then((c) => c.addAll(["/static/style.css", "/static/common.js"]))); });
self.addEventListener("activate", (e) => e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim())));
self.addEventListener("fetch", (e) => {
  const req = e.request, url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== location.origin) return;
  if (url.pathname.startsWith("/static/")) {  // stale-while-revalidate
    e.respondWith(caches.open(CACHE).then(async (c) => {
      const hit = await c.match(req);
      const net = fetch(req).then((r) => { if (r.ok) c.put(req, r.clone()); return r; }).catch(() => hit);
      return hit || net;
    }));
  } else if (req.mode === "navigate") {
    e.respondWith(fetch(req).catch(() => new Response("<h1 style='font-family:system-ui;text-align:center;margin-top:30vh'>You're offline</h1><p style='text-align:center;font-family:system-ui'>BudgetBuddy needs a connection to load your data.</p>", { headers: { "Content-Type": "text/html" } })));
  }
});
