// Split bills: shared homes, equal splits, who-paid-what, settle up. Each person who joined with their own account
// gets their share logged as a personal expense by the server; nobody sees anyone else's income or own spending.
let groups = [], G = null, people = 3, who = new Set(), lastJson = "";
const today = () => new Date().toLocaleDateString("en-CA");
const remember = (id) => { try { localStorage.setItem("pannex-split-group", id); } catch (_) {} };
const recalled = () => { try { return Number(localStorage.getItem("pannex-split-group") || localStorage.getItem("finnex-split-group")); } catch (_) { return 0; } };
const nameOf = (id) => { const m = G.members.find((x) => x.id === Number(id)); return m ? m.name : "Someone"; };
const me = () => G.members.find((m) => m.is_me);
// Repayments are marked by the person who gets the money (or the group's owner), so nobody can clear their own debt
const canMark = (to) => G.i_own || (me() && me().id === Number(to));
const avatar = (m) => `<span class="sp-av" aria-hidden="true">${m.photo ? `<img src="${esc(m.photo)}" alt="" loading="lazy">` : esc(m.name.slice(0, 1).toUpperCase())}</span>`;
const money = (n) => { const v = Math.round(Number(n) * 100) / 100; return "₹" + v.toLocaleString("en-IN", Number.isInteger(v) ? {} : { minimumFractionDigits: 2, maximumFractionDigits: 2 }); };

// ---------- setup ----------
function drawNames() {
  const old = $$("#names input").map((i) => i.value);
  $("#people").textContent = people;
  $("#names").innerHTML = Array.from({ length: people }, (_, i) =>
    `<input class="field" maxlength="40" placeholder="${i === 0 ? "You" : `Person ${i + 1}`}" value="${esc(old[i] ?? (i === 0 ? "You" : ""))}" aria-label="${i === 0 ? "Your name" : `Person ${i + 1}'s name`}">`).join("");
}
$("#setup").addEventListener("click", (e) => {
  const b = e.target.closest("[data-step]"); if (!b) return;
  people = Math.min(20, Math.max(2, people + Number(b.dataset.step))); drawNames();
});
$("#setup-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const g = await api("/api/split/groups", { method: "POST", body: JSON.stringify({
      name: e.target.name.value, people, names: $$("#names input").map((i) => i.value.trim()) }) });
    toast(`${g.name} is ready`, { sub: `${g.members.length} people · expenses split equally` });
    await load(g.id);
  } catch (err) { toast(err.message, { kind: "bad" }); }
});
function showJoin(on, code = "") {
  $("#join").hidden = !on;
  if (on) { $("#setup").hidden = true; $("#group").hidden = true; const f = $("#join-form"); f.code.value = code; f.code.focus(); }
  else { $("#group").hidden = !G; if (!G) showSetup(true); }
}
$("#join-btn").addEventListener("click", () => showJoin(true));
$("#setup-join").addEventListener("click", () => showJoin(true));
$("#join-cancel").addEventListener("click", () => showJoin(false));
$("#join-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const g = await api("/api/split/join", { method: "POST", body: JSON.stringify({ code: e.target.code.value }) });
    history.replaceState(null, "", "/app/split");
    toast(`You joined ${g.name}`, { sub: "Add shared expenses here; your share goes into your own expenses." });
    $("#join").hidden = true; await load(g.id);
  } catch (err) { toast(err.message, { kind: "bad", ms: 7000 }); }
});
function showSetup(on) {
  if (on) $("#join").hidden = true;
  $("#setup").hidden = !on; $("#group").hidden = on || !G;
  $("#setup-cancel").hidden = !groups.length;
  if (on) { people = 3; $("#names").innerHTML = ""; drawNames(); $("#setup-form").name.value = groups.length ? "" : "Our home"; }
}
$("#new-group-btn").addEventListener("click", () => showSetup(true));
$("#setup-cancel").addEventListener("click", () => showSetup(false));

// ---------- one group ----------
async function load(selectId) {
  groups = await api("/api/split");
  $("#new-group-btn").hidden = !groups.length;
  if (!groups.length) { G = null; $("#groups").hidden = true; return showSetup(true); }
  const id = groups.some((g) => g.id === selectId) ? selectId : groups.some((g) => g.id === recalled()) ? recalled() : groups[0].id;
  remember(id);
  $("#groups").hidden = groups.length < 2;
  $("#groups").innerHTML = groups.map((g) => `<button class="chip" data-g="${g.id}" aria-pressed="${g.id === id}">${esc(g.name)}</button>`).join("");
  draw(await api("/api/split/groups/" + id));
  showSetup(false);
}
$("#groups").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-g]"); if (!b) return;
  remember(b.dataset.g); await load(Number(b.dataset.g));
});

function draw(g) {
  const same = G && G.id === g.id, seen = same ? new Set(G.members.map((m) => m.id)) : null;
  G = g; lastJson = JSON.stringify(g);
  const mine = me();
  $("#sub").textContent = `${g.name} · ${g.members.length} people · split equally`;
  $("#st-total").textContent = money(g.total);
  $("#st-count").textContent = `${g.expenses.length} expense${g.expenses.length === 1 ? "" : "s"}`;
  $("#st-mine").textContent = money(mine ? mine.share : 0);
  const bal = mine ? mine.balance : 0;
  $("#st-bal").textContent = Math.abs(bal) < 0.01 ? "Settled" : money(Math.abs(bal));
  $("#st-bal").className = bal > 0.009 ? "pos" : bal < -0.009 ? "neg" : "";
  $("#st-bal-sub").textContent = bal > 0.009 ? "You get back" : bal < -0.009 ? "You owe" : "Nobody owes you anything";

  // form: payer + who's sharing
  const payer = $("#paid-by").value;
  $("#paid-by").innerHTML = g.members.map((m) => `<option value="${m.id}">${esc(m.name)}</option>`).join("");
  $("#paid-by").value = g.members.some((m) => String(m.id) === payer) ? payer : String(mine ? mine.id : g.members[0].id);
  who = new Set(g.members.map((m) => m.id).filter((id) => !same || who.has(id) || !seen.has(id)));  // keep picks; newcomers join
  drawWho();
  if (!$("#exp-form").date.value) $("#exp-form").date.value = today();
  $("#exp-form").date.max = today();

  // people: who paid how much, who has joined, and (for the owner) invites
  const own = g.i_own;
  $("#people-list").innerHTML = g.members.map((m) => {
    const b = m.balance, cls = b > 0.009 ? "live" : b < -0.009 ? "warn" : "";
    const label = b > 0.009 ? `gets ${money(b)}` : b < -0.009 ? `owes ${money(-b)}` : "settled";
    const canRename = own || m.is_me;
    const status = m.is_owner ? "Set up the group" : m.joined ? "Joined" : m.invite_code ? "Invited" : own ? "" : "Not joined";
    const nameHtml = `${esc(m.name)}${m.is_me && m.name.toLowerCase() !== "you" ? ' <span class="muted small">(you)</span>' : ""}`;
    const invite = own && !m.joined && !m.invite_code ? `<button class="btn small" data-invite>Invite</button>` : "";
    const code = own && m.invite_code ? `<div class="sp-code-box"><span>Code for ${esc(m.name)}: <b>${esc(m.invite_code.slice(0, 4))} ${esc(m.invite_code.slice(4))}</b><small>Valid for 7 days · they enter it under “Join with a code”</small></span>
        <span class="sp-code-actions"><button class="btn small primary" data-share="${esc(m.invite_code)}">${navigator.share ? "Share" : "Copy link"}</button><button class="link-btn small" data-cancel-invite>Cancel</button></span></div>` : "";
    return `<div class="li sp-person" data-m="${m.id}">${avatar(m)}
      <span class="txt">${canRename ? `<button class="t sp-name" data-rename title="Rename">${nameHtml}</button>` : `<span class="t">${nameHtml}</span>`}
      <span class="s">Paid ${money(m.paid)} · share ${money(m.share)}${status ? ` · ${status}` : ""}</span></span>
      <span class="pill ${cls}">${label}</span>${invite}
      ${own && !m.is_me && !m.joined ? `<button class="sp-x" data-remove aria-label="Remove ${esc(m.name)}">${ico("x")}</button>` : ""}${code}</div>`;
  }).join("");
  $("#person-form").hidden = !own;
  $("#invite-note").hidden = !own || g.members.every((m) => m.joined);
  if (window.DESKTOP) $("#invite-note").innerHTML = "This desktop app keeps its data on this computer, so people can only join here. To share with family on their own phones, use the PanNex website instead.";
  $("#delete-group").hidden = !own; $("#leave-group").hidden = own;

  // what I owe or am owed: my own payments first, in plain words
  const myPays = mine ? g.settle_up.filter((x) => x.from === mine.id) : [], myGets = mine ? g.settle_up.filter((x) => x.to === mine.id) : [];
  $("#you-owe").innerHTML = !mine ? "" : (myPays.length || myGets.length)
    ? `<div class="sp-you-h">${ico("wallet")}<b>${myPays.length ? "What you need to pay" : "What you'll get back"}</b></div>` +
      [...myPays.map((x) => `<div class="sp-you-row"><span>You pay <b>${esc(nameOf(x.to))}</b></span><b class="neg">${money(x.amount)}</b>${canMark(x.to) ? `<button class="btn small primary" data-from="${x.from}" data-to="${x.to}" data-amt="${x.amount}">Paid</button>` : `<span class="sp-wait">${esc(nameOf(x.to))} marks it paid when they get it</span>`}</div>`),
       ...myGets.map((x) => `<div class="sp-you-row"><span><b>${esc(nameOf(x.from))}</b> pays you</span><b class="pos">${money(x.amount)}</b><button class="btn small" data-from="${x.from}" data-to="${x.to}" data-amt="${x.amount}">Got it</button></div>`)].join("")
    : `<div class="sp-you-h">${ico("check-circle")}<b>You're all square</b><span class="muted small">Nothing to pay and nothing to get back.</span></div>`;

  // settle up
  const order = [...g.settle_up].sort((a, b) => (mine && (b.from === mine.id || b.to === mine.id)) - (mine && (a.from === mine.id || a.to === mine.id)));
  $("#settle").innerHTML = order.map((s) => `<div class="li"><span class="sp-arrow" aria-hidden="true">${ico("arrow-right")}</span>
      <span class="txt"><span class="t">${esc(nameOf(s.from))} pays ${esc(nameOf(s.to))}</span><span class="s">${money(s.amount)}</span></span>
      ${canMark(s.to) ? `<button class="btn small" data-from="${s.from}" data-to="${s.to}" data-amt="${s.amount}">${mine && s.to === mine.id ? "Got it" : "Paid"}</button>` : ""}</div>`).join("")
    || `<div class="empty" style="padding:24px 16px">All square. Nobody owes anybody.</div>`;

  // history: shared expenses and repayments, newest first
  const items = [...g.expenses.map((e) => ({ ...e, kind: "e" })), ...g.settlements.map((s) => ({ ...s, kind: "s" }))]
    .sort((a, b) => (b.date + b.created_at).localeCompare(a.date + a.created_at));
  $("#history").innerHTML = items.map((x) => {
    const when = new Date(x.date + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short" });
    if (x.kind === "s") return `<div class="li"><span class="sp-arrow paid" aria-hidden="true">${ico("check")}</span>
      <span class="txt"><span class="t">${esc(nameOf(x.from_member))} paid ${esc(nameOf(x.to_member))}</span><span class="s">${when} · repayment</span></span>
      <span class="amt">${money(x.amount)}</span>${canMark(x.to_member) ? `<button class="sp-x" data-del-s="${x.id}" aria-label="Delete this repayment">${ico("x")}</button>` : `<span class="sp-x-gap"></span>`}</div>`;
    const n = Object.keys(x.shares).length, myShare = mine && x.shares[mine.id];
    return `<div class="li">${catIcon(x.category)}
      <span class="txt"><span class="t">${esc(x.description)}</span>
      <span class="s">${when} · ${esc(nameOf(x.paid_by))} paid · ${n === g.members.length ? "everyone" : `${n} of ${g.members.length}`} · ${money(x.amount / n)} each${myShare ? ` · yours ${money(myShare)}` : ""}</span></span>
      <span class="amt">${money(x.amount)}</span>${x.can_delete ? `<button class="sp-x" data-del-e="${x.id}" aria-label="Delete ${esc(x.description)}">${ico("x")}</button>` : `<span class="sp-x-gap"></span>`}</div>`;
  }).join("") || `<div class="empty" style="padding:28px 16px">No shared expenses yet. Add the first one above.</div>`;
}

function drawWho() {
  $("#who").innerHTML = G.members.map((m) => `<button type="button" class="chip" data-w="${m.id}" aria-pressed="${who.has(m.id)}">${esc(m.name)}</button>`).join("");
  preview();
}
function preview() {
  const amt = parseFloat($("#exp-form").amount.value), n = who.size, mine = me();
  $("#preview").innerHTML = !n ? `<span class="neg">Pick at least one person.</span>`
    : !(amt > 0) ? `Split between ${n} ${n === 1 ? "person" : "people"}.`
    : `<b>${money(Math.round(amt / n * 100) / 100)}</b> each · ${n} ${n === 1 ? "person" : "people"}`
      + (mine && who.has(mine.id) ? ` · your share goes into your expenses` : ` · you're not in this one`);
}
$("#who").addEventListener("click", (e) => {
  const b = e.target.closest("[data-w]"); if (!b) return;
  const id = Number(b.dataset.w); who.has(id) ? who.delete(id) : who.add(id); drawWho();
});
$("#who-all").addEventListener("click", () => { who = new Set(G.members.map((m) => m.id)); drawWho(); });
$("#exp-form").amount.addEventListener("input", preview);

$("#exp-form").addEventListener("submit", async (e) => {
  e.preventDefault(); const f = e.target;
  if (!who.size) return toast("Pick who's sharing", { kind: "warn" });
  try {
    const before = me() ? me().share : 0;
    const g = await api(`/api/split/groups/${G.id}/expenses`, { method: "POST", body: JSON.stringify({
      description: f.description.value.trim(), amount: Number(f.amount.value), category: f.category.value,
      date: f.date.value, paid_by: Number(f.paid_by.value), members: [...who] }) });
    const mine = g.members.find((m) => m.is_me), added = mine ? mine.share - before : 0;
    const eid = Math.max(...g.expenses.map((x) => x.id)), gid = g.id;
    toast(`${money(Number(f.amount.value))} split ${who.size} ways`,
      { sub: added > 0 ? `Your share ${money(added)} was added to your expenses.` : "You're not part of this one.",
        action: { label: "Undo", run: async () => {
          try { draw(await api(`/api/split/groups/${gid}/expenses/${eid}`, { method: "DELETE" })); toast("Removed", { sub: "Your share was taken out of your expenses too.", ms: 2500 }); }
          catch (err) { toast(err.message, { kind: "bad" }); } } } });
    f.description.value = ""; f.amount.value = "";
    draw(g);
  } catch (err) { toast(err.message, { kind: "bad" }); }
});

async function settleClick(e) {
  const b = e.target.closest("[data-from]"); if (!b) return;
  b.disabled = true;
  try {
    const g = await api(`/api/split/groups/${G.id}/settlements`, { method: "POST", body: JSON.stringify({
      from: Number(b.dataset.from), to: Number(b.dataset.to), amount: Number(b.dataset.amt), date: today() }) });
    draw(g);
    const sid = Math.max(...g.settlements.map((x) => x.id)), gid = g.id;
    toast("Repayment recorded", { sub: `${nameOf(b.dataset.from)} → ${nameOf(b.dataset.to)} · ${money(b.dataset.amt)}`,
      action: { label: "Undo", run: async () => {
        try { draw(await api(`/api/split/groups/${gid}/settlements/${sid}`, { method: "DELETE" })); toast("Repayment removed", { ms: 1600 }); }
        catch (err) { toast(err.message, { kind: "bad" }); } } } });
  } catch (err) { toast(err.message, { kind: "bad" }); b.disabled = false; }
}
$("#settle").addEventListener("click", settleClick);
$("#you-owe").addEventListener("click", settleClick);

$("#history").addEventListener("click", async (e) => {
  const ex = e.target.closest("[data-del-e]"), st = e.target.closest("[data-del-s]");
  if (!ex && !st) return;
  if (ex && !confirm("Delete this shared expense? Everyone's share is removed from their personal expenses too.")) return;
  if (st && !confirm("Delete this repayment?")) return;
  try {
    draw(await api(`/api/split/groups/${G.id}/${ex ? "expenses/" + ex.dataset.delE : "settlements/" + st.dataset.delS}`, { method: "DELETE" }));
    toast("Deleted", { ms: 1600 });
  } catch (err) { toast(err.message, { kind: "bad" }); }
});

$("#people-list").addEventListener("click", async (e) => {
  const row = e.target.closest("[data-m]"); if (!row) return;
  const id = Number(row.dataset.m);
  try {
    if (e.target.closest("[data-rename]")) {
      const name = prompt("Name", nameOf(id)); if (!name || !name.trim() || name.trim() === nameOf(id)) return;
      draw(await api(`/api/split/groups/${G.id}/members/${id}`, { method: "PUT", body: JSON.stringify({ name }) }));
    } else if (e.target.closest("[data-invite]")) {
      const r = await api(`/api/split/groups/${G.id}/members/${id}/invite`, { method: "POST" });
      draw(r.group); toast(`Code for ${nameOf(id)}: ${r.code}`, { sub: "Share it with them. It works once, for 7 days.", ms: 7000 });
    } else if (e.target.closest("[data-share]")) {
      const code = e.target.closest("[data-share]").dataset.share, link = `${location.origin}/split?join=${code}`;
      const text = `Join our home “${G.name}” on PanNex to split shared bills. Your code: ${code}\n${link}`;
      if (navigator.share) { try { await navigator.share({ title: "Join on PanNex", text }); } catch (_) {} }
      else { try { await navigator.clipboard.writeText(text); toast("Invite copied", { sub: "Paste it in a message to them." }); } catch (_) { prompt("Copy this invite", text); } }
    } else if (e.target.closest("[data-cancel-invite]")) {
      draw(await api(`/api/split/groups/${G.id}/members/${id}/invite`, { method: "DELETE" }));
    } else if (e.target.closest("[data-remove]")) {
      if (!confirm(`Remove ${nameOf(id)} from ${G.name}?`)) return;
      draw(await api(`/api/split/groups/${G.id}/members/${id}`, { method: "DELETE" }));
    }
  } catch (err) { toast(err.message, { kind: "bad" }); }
});

$("#person-form").addEventListener("submit", async (e) => {
  e.preventDefault(); const f = e.target;
  try {
    const name = f.name.value.trim();
    draw(await api(`/api/split/groups/${G.id}/members`, { method: "POST", body: JSON.stringify({ name }) }));
    f.reset(); toast(`${name} joined ${G.name}`, { sub: "They're included in new expenses by default." });
  } catch (err) { toast(err.message, { kind: "bad" }); }
});

$("#delete-group").addEventListener("click", async () => {
  if (!confirm(`Delete “${G.name}” and its records? Shares already logged in your personal expenses stay.`)) return;
  try { await api("/api/split/groups/" + G.id, { method: "DELETE" }); toast("Group deleted", { ms: 1600 }); G = null; await load(); }
  catch (err) { toast(err.message, { kind: "bad" }); }
});

$("#leave-group").addEventListener("click", async () => {
  if (!confirm(`Leave “${G.name}”? Your name stays on past records, and shares already in your expenses stay there.`)) return;
  try { await api(`/api/split/groups/${G.id}/leave`, { method: "POST" }); toast(`You left ${G.name}`, { ms: 2500 }); G = null; await load(); }
  catch (err) { toast(err.message, { kind: "bad" }); }
});

// /split?join=CODE (from an invite link) opens the join form with the code filled in
const joinCode = new URLSearchParams(location.search).get("join");

// Live updates: what other people in the home add shows up without reloading. Checks every 10 s while the page
// is open and visible, and straight away when you come back to it; redraws only when something changed.
let busy = false;
async function refresh() {
  if (busy || document.hidden || !G || !$("#join").hidden || !$("#setup").hidden) return;
  busy = true;
  try {
    const list = await api("/api/split");
    if (list.map((g) => g.id + g.name).join() !== groups.map((g) => g.id + g.name).join()) { await load(G.id); return; }
    const g = await api("/api/split/groups/" + G.id), json = JSON.stringify(g);
    if (json !== lastJson) draw(g);
  } catch (_) { /* offline or signed out: try again next time */ }
  finally { busy = false; }
}
setInterval(refresh, 10000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
load().then(() => { if (joinCode) showJoin(true, joinCode); }).catch((err) => toast(err.message, { kind: "bad" }));
