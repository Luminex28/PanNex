/* Banknotes for the intro and the closing section: original, stylised notes drawn on a canvas, in the visitor's
   likely currency. The region comes from the browser's time zone and language only: no location permission, no lookup. */
(function () {
  const CURRENCIES = {
    INR: { sym: "₹", word: "Rupees", notes: [[500, "#8E9188", "#C9C6B5"], [200, "#D9973A", "#F2CE85"], [100, "#9387C2", "#CEC5EA"], [50, "#3FA6B3", "#A3DCE0"]] },
    USD: { sym: "$", word: "Dollars", notes: [[100, "#9DB09A", "#DCE5CF"], [50, "#C9A8A4", "#EBD9D2"], [20, "#93AE90", "#D3E0C6"], [10, "#D4A96A", "#EEDAB4"]] },
    GBP: { sym: "£", word: "Pounds", notes: [[50, "#B44A44", "#E7A79E"], [20, "#7A58A6", "#C8B6E2"], [10, "#D9853A", "#F3C894"], [5, "#3B9893", "#A7DCD5"]] },
    EUR: { sym: "€", word: "Euro", notes: [[100, "#5A9C6B", "#B9DDBD"], [50, "#DE853A", "#F5C894"], [20, "#4B7CC0", "#AFC7EA"], [10, "#C6524B", "#EDB0A7"]] },
    JPY: { sym: "¥", word: "Yen", notes: [[10000, "#A9875A", "#E4D2B0"], [5000, "#8C6CAE", "#D3C2E5"], [1000, "#4B83B3", "#B5D0E7"], [10000, "#A9875A", "#E4D2B0"]] },
    CAD: { sym: "$", word: "Dollars", notes: [[100, "#AD774B", "#E6C9A8"], [50, "#C24D47", "#ECAAA2"], [20, "#5B9760", "#B7DAB2"], [10, "#7859A5", "#C8B7E1"]] },
    AUD: { sym: "$", word: "Dollars", notes: [[100, "#3B976A", "#A8DCC0"], [50, "#E0B13A", "#F5DD96"], [20, "#CF5C4B", "#F0B2A5"], [10, "#3882C5", "#A9CBEC"]] },
  };
  const EURO_TZ = /^(Europe\/(Amsterdam|Andorra|Athens|Berlin|Bratislava|Brussels|Busingen|Dublin|Helsinki|Lisbon|Ljubljana|Luxembourg|Madrid|Malta|Monaco|Paris|Riga|Rome|San_Marino|Tallinn|Vatican|Vienna|Vilnius|Zagreb)|Atlantic\/(Azores|Canary|Madeira)|Africa\/Ceuta|Asia\/(Nicosia|Famagusta))$/;
  const CA_TZ = /^America\/(Toronto|Vancouver|Edmonton|Winnipeg|Halifax|St_Johns|Regina|Montreal|Moncton|Whitehorse|Yellowknife|Iqaluit|Glace_Bay|Goose_Bay|Swift_Current|Dawson_Creek|Creston|Fort_Nelson|Cambridge_Bay|Rankin_Inlet|Resolute|Atikokan|Dawson|Inuvik|Nipigon|Thunder_Bay|Rainy_River|Pangnirtung)$/;
  const US_TZ = /^(America\/(New_York|Chicago|Denver|Los_Angeles|Phoenix|Anchorage|Detroit|Boise|Juneau|Sitka|Nome|Yakutat|Metlakatla|Adak|Menominee|Indiana\/.+|Kentucky\/.+|North_Dakota\/.+)|Pacific\/Honolulu|US\/.+)$/;
  const EURO_CC = new Set("AT BE HR CY EE FI FR DE GR IE IT LV LT LU MT NL PT SK SI ES AD MC SM VA ME XK".split(" "));
  const CC = { IN: "INR", US: "USD", GB: "GBP", UK: "GBP", JP: "JPY", CA: "CAD", AU: "AUD" };

  function currency() {
    const forced = (new URLSearchParams(location.search).get("currency") || "").toUpperCase();
    if (CURRENCIES[forced]) return forced;
    let tz = "";
    try { tz = Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch (_) {}
    if (/^Asia\/(Kolkata|Calcutta)$/.test(tz)) return "INR";
    if (/^Europe\/(London|Belfast|Guernsey|Isle_of_Man|Jersey)$/.test(tz)) return "GBP";
    if (tz === "Asia/Tokyo") return "JPY";
    if (/^Australia\//.test(tz)) return "AUD";
    if (CA_TZ.test(tz)) return "CAD";
    if (US_TZ.test(tz)) return "USD";
    if (EURO_TZ.test(tz)) return "EUR";
    for (const l of navigator.languages || [navigator.language || ""]) {   // no time zone match: the language's region
      const cc = (l.split("-")[1] || "").toUpperCase();
      if (CC[cc]) return CC[cc];
      if (EURO_CC.has(cc)) return "EUR";
    }
    return "INR";   // PanNex works in rupees, so rupees are the sensible default
  }

  function rr(ctx, x, y, w, h, r) {
    ctx.beginPath(); ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath();
  }
  function mulberry(seed) { return () => { seed |= 0; seed = seed + 0x6D2B79F5 | 0; let t = Math.imul(seed ^ seed >>> 15, 1 | seed); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }

  /* One note, drawn into (x, y, w, h) of ctx. Original design: frame, guilloche waves, a seal with the currency sign,
     the value large on the right, a security thread. No real banknote artwork, portraits or issuer names. */
  function drawNote(ctx, x, y, w, h, cur, i, seed) {
    const c = CURRENCIES[cur], [value, dark, light] = c.notes[i % c.notes.length], rnd = mulberry(seed || 7);
    const s = h / 256;
    ctx.save(); ctx.translate(x, y);
    rr(ctx, 0, 0, w, h, 10 * s); ctx.clip();
    const g = ctx.createLinearGradient(0, 0, w, h); g.addColorStop(0, light); g.addColorStop(.55, dark); g.addColorStop(1, light);
    ctx.fillStyle = g; ctx.fillRect(0, 0, w, h);
    ctx.globalAlpha = .22; ctx.strokeStyle = "#fff"; ctx.lineWidth = 1.1 * s;   // guilloche
    for (let k = 0; k < 26; k++) {
      ctx.beginPath();
      const a = 6 + k * .7, f = .012 + k * .0006, ph = k * .45;
      for (let px = 0; px <= w; px += 6) { const py = h * .5 + Math.sin(px * f / s + ph) * a * s + Math.sin(px * f * 2.3 / s - ph) * a * .5 * s + (k - 13) * 5 * s; px ? ctx.lineTo(px, py) : ctx.moveTo(px, py); }
      ctx.stroke();
    }
    ctx.globalAlpha = .14; ctx.strokeStyle = "#000";
    for (let k = 0; k < 12; k++) { ctx.beginPath(); ctx.arc(w * .27, h * .5, (24 + k * 7) * s, 0, Math.PI * 2); ctx.stroke(); }
    ctx.globalAlpha = 1;
    const rg = ctx.createRadialGradient(w * .27, h * .5, 4 * s, w * .27, h * .5, 74 * s);   // the seal
    rg.addColorStop(0, "rgba(255,255,255,.75)"); rg.addColorStop(1, "rgba(255,255,255,0)");
    ctx.fillStyle = rg; ctx.beginPath(); ctx.arc(w * .27, h * .5, 74 * s, 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = "rgba(0,0,0,.35)"; ctx.lineWidth = 2 * s; ctx.beginPath(); ctx.arc(w * .27, h * .5, 52 * s, 0, Math.PI * 2); ctx.stroke();
    ctx.setLineDash([2 * s, 4 * s]); ctx.beginPath(); ctx.arc(w * .27, h * .5, 60 * s, 0, Math.PI * 2); ctx.stroke(); ctx.setLineDash([]);
    ctx.fillStyle = "rgba(10,10,10,.78)"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.font = `600 ${64 * s}px Newsreader, Georgia, serif`; ctx.fillText(c.sym, w * .27, h * .52);
    ctx.fillStyle = "rgba(255,255,255,.35)"; ctx.fillRect(w * .5, 0, 7 * s, h);   // security thread
    ctx.fillStyle = "rgba(0,0,0,.22)"; for (let py = 6 * s; py < h; py += 14 * s) ctx.fillRect(w * .5 + 1.5 * s, py, 4 * s, 6 * s);
    ctx.fillStyle = "rgba(10,10,10,.82)"; ctx.textAlign = "right"; ctx.textBaseline = "alphabetic";
    const vs = String(value); ctx.font = `700 ${(vs.length > 4 ? 70 : 92) * s}px Geist, Inter, system-ui, sans-serif`;
    ctx.fillText(vs, w - 26 * s, h * .62);
    ctx.font = `600 ${15 * s}px Geist, Inter, system-ui, sans-serif`; ctx.fillStyle = "rgba(10,10,10,.6)";
    ctx.fillText(c.word.toUpperCase().split("").join(String.fromCharCode(8202)), w - 28 * s, h * .78);
    ctx.textAlign = "left"; ctx.font = `700 ${22 * s}px Geist, Inter, system-ui, sans-serif`; ctx.fillStyle = "rgba(10,10,10,.7)";
    ctx.fillText(vs, 16 * s, 34 * s); ctx.textAlign = "right"; ctx.fillText(vs, w - 16 * s, h - 16 * s);
    ctx.textAlign = "left"; ctx.font = `500 ${12 * s}px "Geist Mono", ui-monospace, monospace`; ctx.fillStyle = "rgba(10,10,10,.55)";
    ctx.fillText("PN " + String(Math.floor(rnd() * 9e5 + 1e5)), 16 * s, h - 18 * s);
    ctx.globalAlpha = .06; ctx.fillStyle = "#000";   // paper grain
    for (let k = 0; k < 900; k++) ctx.fillRect(rnd() * w, rnd() * h, 1.2 * s, 1.2 * s);
    ctx.globalAlpha = 1; ctx.strokeStyle = "rgba(0,0,0,.35)"; ctx.lineWidth = 3 * s; rr(ctx, 6 * s, 6 * s, w - 12 * s, h - 12 * s, 7 * s); ctx.stroke();
    ctx.restore();
  }

  /* A texture atlas of the four notes: 2 x 2 cells of 512 x 256, with padding so blurred (mipmapped) notes don't bleed. */
  function atlas(cur) {
    const W = 1024, H = 512, pad = 6, cv = document.createElement("canvas");
    cv.width = W; cv.height = H;
    const ctx = cv.getContext("2d");
    for (let i = 0; i < 4; i++) drawNote(ctx, (i % 2) * 512 + pad, Math.floor(i / 2) * 256 + pad, 512 - pad * 2, 256 - pad * 2, cur, i, 11 + i * 31);
    return cv;
  }

  function image(cur, i, width) {
    const w = width || 440, h = Math.round(w / 2), cv = document.createElement("canvas");
    cv.width = w; cv.height = h;
    drawNote(cv.getContext("2d"), 0, 0, w, h, cur, i, 5 + i * 17);
    return cv.toDataURL("image/webp", .86);
  }

  window.PanNexNotes = { currency, symbol: (cur) => CURRENCIES[cur].sym, atlas, image, CURRENCIES };
})();
