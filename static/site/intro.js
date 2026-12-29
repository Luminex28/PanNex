/* The opening: a question, a rain of money, and the rain turning into a dashboard.
   0–1.8 s the question · 1.8–4 s banknotes fall (WebGL2, one instanced draw) · 4–5.5 s notes become transactions and a chart,
   "Now you know." · 5.5 s the page takes over. Plays once per browser session; Skip, Esc, scrolling or a key ends it at once. */
(function () {
  const html = document.documentElement;
  const intro = document.getElementById("intro");
  if (!intro) return;
  const $ = (s) => intro.querySelector(s);
  const skipBtn = document.getElementById("intro-skip");
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");

  const T = { words: 250, wordGap: 130, qOut: 1650, rain: 1600, dom: 2500, morph: 4000, now: 4350, handoff: 5500, end: 6300 };
  let running = false, queue = [], raf = 0, clock = 0, t0 = 0, paused = 0, hiddenAt = 0, gpu = null, domNotes = [], cur = "INR";

  // every scene runs on the animation clock, so the rain and the words stay in step even if frames come slowly
  const later = (ms, fn) => { queue.push([clock + ms, fn]); queue.sort((a, b) => a[0] - b[0]); };
  const lowEnd = () => (navigator.hardwareConcurrency || 8) <= 4 || (navigator.deviceMemory || 8) <= 4 || matchMedia("(pointer: coarse)").matches;

  /* ---------------- WebGL rain ---------------- */
  const VS = `#version 300 es
  precision highp float;
  layout(location=0) in vec2 aPos;
  layout(location=1) in vec4 aA;   // x (-1..1), depth, spawn time, speed (0..1)
  layout(location=2) in vec4 aB;   // phase, spin, flutter, note
  uniform float uTime, uAspect, uTan, uAway;
  uniform mat4 uProj;
  out vec2 vUv; out float vShade, vBlur, vFog;
  mat3 rx(float a){float c=cos(a),s=sin(a);return mat3(1.,0.,0.,0.,c,s,0.,-s,c);}
  mat3 ry(float a){float c=cos(a),s=sin(a);return mat3(c,0.,-s,0.,1.,0.,s,0.,c);}
  mat3 rz(float a){float c=cos(a),s=sin(a);return mat3(c,s,0.,-s,c,0.,0.,0.,1.);}
  void main(){
    float t = max(uTime - aA.z, 0.), z = aA.y, ph = aB.x, fl = aB.z;
    float h = z * uTan;
    vec3 p = vec3(aPos.x * .31, aPos.y * .155, 0.);
    float k = aPos.x * 2.6 + t * 4.6 * fl + ph;                       // the paper bows and ripples along its length
    float curl = sin(t * 2.2 + ph) * .06;
    p.z = sin(k) * .032 * fl + aPos.x * aPos.x * curl + aPos.y * aPos.y * .02 * cos(t * 1.7 + ph);
    float dzdx = (cos(k) * 2.6 * .032 * fl + 2. * aPos.x * curl) / .31;
    vec3 n = normalize(vec3(-dzdx, -aPos.y * .25 * cos(t * 1.7 + ph), 1.));
    mat3 R = ry(t * aB.y + ph) * rx(sin(t * 1.5 + ph) * 1.05 + .35) * rz(sin(t * .85 + ph * 1.7) * .75);
    p = R * p; n = R * n;
    float vt = (1.1 + .4 * z) * (.75 + .6 * aA.w), tau = .35;          // air drag: speeds up to a terminal velocity
    float fall = vt * (t - tau * (1. - exp(-t / tau))) + 2.4 * uAway * uAway * (1. + .4 * z) * (.7 + .5 * aA.w);
    vec3 c = vec3(aA.x * h * uAspect * 1.08 + sin(t * .9 + ph) * .18 * fl + sin(t * 2.3 + ph * 3.) * .04,
                  h + .4 - fall, -z);
    if (uTime < aA.z) c.y = 1e4;                                        // not spawned yet
    vec4 vp = vec4(c + p, 1.);
    gl_Position = uProj * vp;
    vec3 L = normalize(vec3(-.35, .8, .55));
    vShade = .5 + .62 * abs(dot(n, L));
    float d = abs(z - 3.4);
    vBlur = clamp(d * .55, 0., 3.2) + (z < 2. ? (2. - z) * 2.2 : 0.) + .25;   // depth of field, plus a touch of motion blur
    vFog = smoothstep(3.5, 10.5, z);
    int idx = int(aB.w);
    vec2 cell = vec2(float(idx % 2), float(idx / 2));
    vec2 uv = aPos * .5 + .5;
    vUv = (cell + vec2(uv.x, 1. - uv.y)) * vec2(.5, .5);
  }`;
  const FS = `#version 300 es
  precision mediump float;
  in vec2 vUv; in float vShade, vBlur, vFog;
  uniform sampler2D uTex; uniform float uFade;
  out vec4 o;
  void main(){
    vec4 c = texture(uTex, vUv, vBlur);
    float back = gl_FrontFacing ? 1. : .78;
    vec3 col = c.rgb * vShade * back;
    col = mix(col, col * .28, vFog);
    o = vec4(col, 1.) * c.a * uFade;
  }`;

  function makeGPU(canvas) {
    const gl = canvas.getContext("webgl2", { alpha: true, antialias: true, premultipliedAlpha: true, preserveDrawingBuffer: /[?&]shot\b/.test(location.search), powerPreference: "high-performance" });
    if (!gl) return null;
    const sh = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s)); return s; };
    const prog = gl.createProgram();
    let vs, fs;
    try { vs = sh(gl.VERTEX_SHADER, VS); fs = sh(gl.FRAGMENT_SHADER, FS); } catch (e) { console.warn("PanNex intro: shader", e); return null; }
    gl.attachShader(prog, vs); gl.attachShader(prog, fs); gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) return null;
    gl.useProgram(prog);
    const U = (n) => gl.getUniformLocation(prog, n);
    const u = { time: U("uTime"), aspect: U("uAspect"), tan: U("uTan"), away: U("uAway"), proj: U("uProj"), tex: U("uTex"), fade: U("uFade") };

    // a 20 x 10 grid, so the note can bend
    const SX = 20, SY = 10, verts = [], idx = [];
    for (let j = 0; j <= SY; j++) for (let i = 0; i <= SX; i++) verts.push(i / SX * 2 - 1, j / SY * 2 - 1);
    for (let j = 0; j < SY; j++) for (let i = 0; i < SX; i++) { const a = j * (SX + 1) + i, b = a + 1, c = a + SX + 1, d = c + 1; idx.push(a, b, c, b, d, c); }
    const vao = gl.createVertexArray(); gl.bindVertexArray(vao);
    const vb = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, vb); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(verts), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    const ib = gl.createBuffer(); gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, ib); gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(idx), gl.STATIC_DRAW);

    // instances, sorted far to near so blending needs no depth buffer
    let count = lowEnd() ? 260 : 680;
    const make = (n) => {
      const list = [];
      for (let i = 0; i < n; i++) {
        const r = Math.random();
        list.push([Math.random() * 2 - 1, 1.15 + Math.pow(Math.random(), .75) * 9.5, 1.9 * Math.sqrt(r) + Math.random() * .1,
          Math.random(), Math.random() * 6.283, (Math.random() - .5) * 2.4, .5 + Math.random() * .9, Math.floor(Math.random() * 4)]);
      }
      list.sort((a, b) => b[1] - a[1]);
      return new Float32Array(list.flat());
    };
    let data = make(count);
    const inst = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, inst); gl.bufferData(gl.ARRAY_BUFFER, data, gl.DYNAMIC_DRAW);
    gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1, 4, gl.FLOAT, false, 32, 0); gl.vertexAttribDivisor(1, 1);
    gl.enableVertexAttribArray(2); gl.vertexAttribPointer(2, 4, gl.FLOAT, false, 32, 16); gl.vertexAttribDivisor(2, 1);

    const tex = gl.createTexture(); gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, window.PanNexNotes.atlas(cur));
    gl.generateMipmap(gl.TEXTURE_2D);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    const aniso = gl.getExtension("EXT_texture_filter_anisotropic");
    if (aniso) gl.texParameterf(gl.TEXTURE_2D, aniso.TEXTURE_MAX_ANISOTROPY_EXT, 4);
    gl.uniform1i(u.tex, 0);
    gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    gl.disable(gl.DEPTH_TEST); gl.disable(gl.CULL_FACE);

    const dprCap = lowEnd() ? 1 : 1.6;
    function resize() {
      const dpr = Math.min(devicePixelRatio || 1, dprCap), w = Math.round(innerWidth * dpr), h = Math.round(innerHeight * dpr);
      if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
      gl.viewport(0, 0, w, h);
      const fov = 50 * Math.PI / 180, f = 1 / Math.tan(fov / 2), a = w / h, nr = .1, fr = 60;
      gl.uniformMatrix4fv(u.proj, false, new Float32Array([f / a, 0, 0, 0, 0, f, 0, 0, 0, 0, (fr + nr) / (nr - fr), -1, 0, 0, 2 * fr * nr / (nr - fr), 0]));
      gl.uniform1f(u.aspect, a); gl.uniform1f(u.tan, Math.tan(fov / 2));
    }
    resize();
    addEventListener("resize", resize);

    let slowFrames = 0, frames = 0;
    return {
      draw(t, away, fade, dt) {
        if (++frames > 8 && frames < 60 && dt > 26) slowFrames++;
        if (slowFrames > 14 && count > 160) {   // this device is struggling: half the notes, same look
          count = Math.floor(count / 2); slowFrames = -1e9;
          const keep = new Float32Array(count * 8);
          for (let i = 0; i < count; i++) keep.set(data.subarray(i * 16, i * 16 + 8), i * 8);
          data = keep; gl.bindBuffer(gl.ARRAY_BUFFER, inst); gl.bufferData(gl.ARRAY_BUFFER, data, gl.DYNAMIC_DRAW);
        }
        gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
        gl.uniform1f(u.time, t); gl.uniform1f(u.away, away); gl.uniform1f(u.fade, fade);
        gl.drawElementsInstanced(gl.TRIANGLES, idx.length, gl.UNSIGNED_SHORT, 0, count);
      },
      destroy() {
        removeEventListener("resize", resize);
        gl.deleteBuffer(vb); gl.deleteBuffer(ib); gl.deleteBuffer(inst); gl.deleteTexture(tex); gl.deleteVertexArray(vao);
        gl.deleteShader(vs); gl.deleteShader(fs); gl.deleteProgram(prog);
        const lose = gl.getExtension("WEBGL_lose_context"); if (lose) lose.loseContext();
        canvas.width = canvas.height = 1;
      },
    };
  }

  /* ---------------- DOM notes: the few that become the dashboard ---------------- */
  function spawnDomNotes(n) {
    const box = $("#intro-notes"), out = [];
    const w = Math.min(240, innerWidth * .34);
    for (let i = 0; i < n; i++) {
      const img = new Image(); img.alt = ""; img.src = window.PanNexNotes.image(cur, i % 4, 440); img.style.width = w + "px";
      box.appendChild(img);
      out.push({ el: img, x: innerWidth * (.12 + .76 * ((i + .5) / n)) + (Math.random() - .5) * 60, y: -w * .7 - Math.random() * 180, vy: 0,
        ph: Math.random() * 6.28, spin: (Math.random() - .5) * 2, t0: clock, w, live: true });
    }
    return out;
  }
  function stepDom(dt) {
    for (const d of domNotes) {
      if (!d.live) continue;
      const t = clock - d.t0, vt = 520 + 80 * Math.sin(d.ph);
      d.vy += (vt - d.vy) * Math.min(1, dt / 420);
      d.y += d.vy * dt / 1000;
      const x = d.x + Math.sin(t / 700 + d.ph) * 40;
      d.rx = Math.sin(t / 520 + d.ph) * 55 + 15; d.ry = t / 1000 * d.spin * 57; d.rz = Math.sin(t / 900 + d.ph * 2) * 30;
      d.cx = x; d.cy = d.y;
      d.el.style.transform = `translate3d(${x - d.w / 2}px, ${d.y}px, 0) rotateX(${d.rx}deg) rotateY(${d.ry}deg) rotateZ(${d.rz}deg)`;
    }
  }

  /* ---------------- the timeline ---------------- */
  function frame(now) {
    // real time since the start, minus any time the tab was hidden: slow devices drop frames, not seconds
    const prev = clock; clock = now - t0 - paused; const dt = clock - prev;
    while (queue.length && queue[0][0] <= clock) queue.shift()[1]();
    if (gpu && clock >= T.rain) {
      const t = (clock - T.rain) / 1000, away = Math.max(0, (clock - T.morph) / 1000);
      const fade = clock < T.handoff ? 1 : Math.max(0, 1 - (clock - T.handoff) / 500);
      gpu.draw(t, away, fade, dt);
    }
    stepDom(dt);
    if (running && clock < T.end + 400) raf = requestAnimationFrame(frame);
  }

  function morph() {
    const rows = [...intro.querySelectorAll("#ic-rows li")];
    const donut = $("#ic-donut");
    const targets = rows.map((r) => r).concat([donut, donut]);
    domNotes.forEach((d, i) => {
      const target = targets[i]; if (!target) { d.el.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 400, fill: "forwards" }); d.live = false; return; }
      const r = target.getBoundingClientRect(), toDonut = target === donut;
      const tw = toDonut ? r.width * .35 : r.width, th = toDonut ? r.width * .175 : r.height;
      d.live = false;
      const from = d.el.style.transform;
      const to = `translate3d(${r.left + r.width / 2 - d.w / 2}px, ${r.top + r.height / 2 - d.w / 4}px, 0) rotateX(0deg) rotateY(0deg) rotateZ(0deg) scale(${tw / d.w}, ${th / (d.w / 2)})`;
      const a = d.el.animate([{ transform: from, opacity: 1, borderRadius: "6px" }, { transform: to, opacity: 1, offset: .7, borderRadius: "12px" }, { transform: to, opacity: 0, borderRadius: "12px" }],
        { duration: 900 + i * 60, easing: "cubic-bezier(.2,.8,.2,1)", fill: "forwards" });
      later(620 + i * 60, () => { if (toDonut) donut.classList.add("in"); else target.classList.add("in"); });
      a.onfinish = () => d.el.remove();
    });
    if (!domNotes.length) { rows.forEach((r, i) => later(i * 120, () => r.classList.add("in"))); later(200, () => donut.classList.add("in")); }
    later(700, () => window.PanNexCharts && window.PanNexCharts.drawIn(donut));
  }

  function handoff() {
    // the page appears under the overlay; rows and the chart glide towards their places on it
    html.classList.add("pre");
    const pairs = [...intro.querySelectorAll("[data-flip]")].map((el) => [el, document.querySelector(`#activity [data-flip="${el.dataset.flip}"]`)]);
    pairs.push([$("#ic-donut"), document.getElementById("hero-donut")]);
    intro.classList.add("leaving");
    requestAnimationFrame(() => {
      html.classList.remove("intro-on");
      requestAnimationFrame(() => html.classList.remove("pre"));
    });
    for (const [el, target] of pairs) {
      if (!target) continue;
      const a = el.getBoundingClientRect(), b = target.getBoundingClientRect();
      const onScreen = b.top < innerHeight - 40 && b.bottom > 0;
      const dx = onScreen ? b.left + b.width / 2 - (a.left + a.width / 2) : 0, dy = onScreen ? b.top + b.height / 2 - (a.top + a.height / 2) : 120;
      const s = onScreen ? b.width / a.width : .94;
      el.animate([{ transform: "none", opacity: 1 }, { transform: `translate(${dx}px, ${dy}px) scale(${s})`, opacity: 0 }], { duration: 800, easing: "cubic-bezier(.6,0,.2,1)", fill: "forwards" });
    }
  }

  function finish() {
    if (!running) return;
    running = false;
    queue = [];
    cancelAnimationFrame(raf);
    if (gpu) { gpu.destroy(); gpu = null; }
    domNotes.forEach((d) => d.el.remove()); domNotes = [];
    html.classList.remove("intro-on", "pre");
    intro.classList.remove("leaving");
    try { sessionStorage.setItem("pannex-intro", "1"); } catch (_) {}
    ["wheel", "touchmove", "keydown"].forEach((e) => removeEventListener(e, onInput, true));
    document.dispatchEvent(new CustomEvent("pannex:intro-done"));
  }

  function skip() {
    if (!running) return;
    queue = [];
    html.classList.add("pre");
    intro.classList.add("leaving");
    requestAnimationFrame(() => { html.classList.remove("intro-on"); requestAnimationFrame(() => html.classList.remove("pre")); });
    setTimeout(finish, 820);
  }
  function onInput(e) {
    if (e.type === "keydown" && !["Escape", " ", "Enter", "ArrowDown", "PageDown", "End", "Tab"].includes(e.key)) return;
    if (e.type === "keydown" && e.key === "Tab" && document.activeElement !== skipBtn) { skipBtn.focus(); e.preventDefault(); return; }
    if (e.type === "keydown" && e.key === "Enter" && document.activeElement === skipBtn) return;
    skip();
  }

  async function start() {
    if (running) return;
    running = true; clock = 0; paused = 0;
    t0 = performance.now() - (+(new URLSearchParams(location.search).get("seek")) || 0);   // ?seek=ms starts part-way, for checking a scene
    cur = window.PanNexNotes ? window.PanNexNotes.currency() : "INR";
    // reset anything left from a previous run
    intro.querySelectorAll(".w").forEach((w) => w.classList.remove("in"));
    $("#intro-q").classList.remove("out");
    $("#intro-now").classList.remove("in");
    intro.querySelectorAll("#ic-rows li").forEach((li) => { li.classList.remove("in"); li.getAnimations().forEach((a) => a.cancel()); });
    const donut = $("#ic-donut"); donut.classList.remove("in"); donut.getAnimations().forEach((a) => a.cancel());
    if (window.PanNexCharts) window.PanNexCharts.donut(donut, window.SAMPLE.categories, { empty: true });

    ["wheel", "touchmove", "keydown"].forEach((e) => addEventListener(e, onInput, { capture: true, passive: true }));
    skipBtn.onclick = skip;

    intro.querySelectorAll(".w").forEach((w, i) => later(T.words + i * T.wordGap, () => w.classList.add("in")));
    later(T.qOut, () => $("#intro-q").classList.add("out"));

    // fonts first, so the numbers on the notes are drawn in the right typeface
    const fontsReady = Promise.race([Promise.all([document.fonts.load("600 64px Newsreader"), document.fonts.load("700 90px Geist")]), new Promise((r) => setTimeout(r, 900))]);
    later(T.rain - 500, async () => {
      await fontsReady;
      if (!running) return;
      const old = $("#rain"), canvas = old.cloneNode(false);   // a fresh canvas: an earlier run gave its context back
      old.replaceWith(canvas);
      try { gpu = window.PanNexNotes && makeGPU(canvas); } catch (e) { console.warn("PanNex intro: WebGL off", e); gpu = null; }
    });
    later(T.dom, () => { domNotes = spawnDomNotes(gpu ? 5 : 12); });
    later(T.morph, morph);
    later(T.now, () => $("#intro-now").classList.add("in"));
    later(T.handoff, handoff);
    later(T.end, finish);
    raf = requestAnimationFrame(frame);
  }

  document.addEventListener("visibilitychange", () => {
    if (!running) return;
    if (document.hidden) hiddenAt = performance.now(); else if (hiddenAt) { paused += performance.now() - hiddenAt; hiddenAt = 0; }
  });

  window.PanNexIntro = {
    replay() {
      if (running || reduced.matches) return;
      scrollTo({ top: 0, behavior: "instant" });
      html.classList.add("intro-on");
      start();
    },
  };
  if (html.classList.contains("intro-on")) {
    if (document.hidden) document.addEventListener("visibilitychange", function v() { if (!document.hidden) { document.removeEventListener("visibilitychange", v); start(); } });
    else start();
  }
})();
