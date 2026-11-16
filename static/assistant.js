function bubble(text, who, engine) {
  const b = document.createElement("div"); b.className = "bubble " + who; b.textContent = text;
  if (engine) { const s = document.createElement("span"); s.className = "src"; s.textContent = engineLabel(engine); b.appendChild(s); }
  $("#log").appendChild(b); b.scrollIntoView({ behavior: "smooth", block: "end" });
  return b;
}
async function ask(q) {
  bubble(q, "me"); const wait = bubble("…", "bot");
  try { const r = await api("/api/chat", { method: "POST", body: JSON.stringify({ question: q }) }); wait.remove(); bubble(r.answer, "bot", r.engine); }
  catch (e) { wait.textContent = e.message; }
}
$("#form").addEventListener("submit", (e) => { e.preventDefault(); const q = $("#q").value.trim(); if (q) { $("#q").value = ""; ask(q); } });
$("#chips").addEventListener("click", (e) => { if (e.target.matches(".chip")) ask(e.target.textContent); });
setupMic($("#mic"), (t) => { $("#q").value = t; $("#form").requestSubmit(); }, () => toast("Couldn't hear that", { kind: "bad" }));
