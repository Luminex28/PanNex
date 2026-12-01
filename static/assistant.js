let mode = "auto";
const DISC = "Educational information only, not personalised financial advice.";
function bubble(text, who, engine, kind) {
  const b = document.createElement("div"); b.className = "bubble " + who + (kind === "learn" ? " learn" : "");
  b.textContent = kind === "learn" ? text.replace(DISC, "").trim() : text;
  if (kind === "learn") { const d = document.createElement("span"); d.className = "disc"; d.innerHTML = ico("grad") + " " + esc(DISC); b.appendChild(d); }
  if (engine) {
    const s = document.createElement("span"); s.className = "src";
    s.textContent = engineLabel(engine) + (kind === "learn" ? " · Learn" : kind === "declined" ? " · Guardrail" : "");
    b.appendChild(s);
  }
  $("#log").appendChild(b); b.scrollIntoView({ behavior: "smooth", block: "end" });
  return b;
}
async function ask(q) {
  bubble(q, "me"); const wait = bubble("…", "bot");
  try {
    const r = await api("/api/chat", { method: "POST", body: JSON.stringify({ question: q, mode }) });
    wait.remove(); bubble(r.answer, "bot", r.engine, r.kind);
  } catch (e) { wait.textContent = e.message; }
}
function setMode(m) {
  mode = m;
  $$("#mode button").forEach((x) => x.setAttribute("aria-pressed", x.dataset.m === m));
  $("#chips").hidden = m === "learn"; $("#learn-chips").hidden = m !== "learn";
  $("#mode-hint").textContent = m === "learn" ? "Money basics explained simply. No personal investment picks." : "Questions about your own spending";
  $("#q").placeholder = m === "learn" ? "Ask about a money concept, e.g. what is a SIP?" : "Ask a budgeting question";
}
$("#mode").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) setMode(b.dataset.m); });
$("#form").addEventListener("submit", (e) => { e.preventDefault(); const q = $("#q").value.trim(); if (q) { $("#q").value = ""; ask(q); } });
$("#chips").addEventListener("click", (e) => { if (e.target.matches(".chip")) ask(e.target.textContent); });
$("#learn-chips").addEventListener("click", (e) => { if (e.target.matches(".chip")) ask(e.target.textContent); });
setupMic($("#mic"), (t, review) => { $("#q").value = t; if (review) $("#q").focus(); else $("#form").requestSubmit(); }, () => toast("Couldn't hear that", { kind: "bad" }));
if (new URLSearchParams(location.search).get("mode") === "learn") setMode("learn");
