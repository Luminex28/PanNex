let me = null;
const row = (t, s, id, cls = "") => `<button class="li ${cls}" id="${id}" style="width:100%;text-align:left"><span class="txt"><span class="t">${t}</span>${s ? `<span class="s">${s}</span>` : ""}</span></button>`;
const link = (t, s, href) => `<a class="li" href="${href}" style="color:inherit"><span class="txt"><span class="t">${t}</span>${s ? `<span class="s">${s}</span>` : ""}</span><span class="muted">›</span></a>`;

async function load() {
  me = await api("/api/me");
  const since = new Date(me.created_at.replace(" ", "T") + "Z").toLocaleDateString("en-IN", { day: "numeric", month: "long", year: "numeric" });
  const initials = (me.name || "").split(/\s+/).filter(Boolean).map((w) => w[0]).filter((_, i, a) => i === 0 || i === a.length - 1).join("").toUpperCase();
  $("#profile").innerHTML = `<div class="big-avatar">${me.photo ? `<img src="${esc(me.photo)}" alt="Your profile photo">` : me.is_guest ? ico("user") : esc(initials || me.email[0].toUpperCase())}</div>
    ${me.is_guest ? "" : `<div class="photo-actions"><button class="btn small" id="photo-pick">${me.photo ? "Change photo" : "Add photo"}</button>${me.photo ? `<button class="link-btn small" id="photo-remove">Remove</button>` : ""}</div>`}
    <div style="font-size:20px;font-weight:700;font-family:var(--head)">${me.is_guest ? "Demo account" : esc(me.name || me.email)}</div>
    ${!me.is_guest && me.name ? `<div class="muted small">${esc(me.email)}</div>` : ""}
    <div class="muted small">${me.is_guest ? "Sample data. Deleted when you sign out or after 7 days." : "Member since " + since}</div>
    ${me.is_guest ? `<a class="btn primary" href="/app/login?mode=signup" style="margin-top:8px">Create an account to keep your data</a>` : ""}`;
  $("#stats").innerHTML = `<div class="kv"><span>Expenses logged</span><b>${me.expense_count}</b></div>
    <div class="kv"><span>Custom categories</span><b>${me.custom_category_count}</b></div>`;
  $("#pw-sec").hidden = me.is_guest;
  // Accounts made with Google have no password yet: they can set one (no current password to ask for)
  const pf = $("#pw-form");
  (pf.current.closest(".pw-wrap") || pf.current).hidden = !me.has_password; pf.current.required = me.has_password;
  pf.querySelector("button.primary").textContent = me.has_password ? "Change password" : "Set a password";
  $("#pw-note").textContent = me.has_password ? "Changing it signs you out on your other devices."
    : "You sign in with Google. Set a password if you also want to sign in with your email.";
  $("#google-note").hidden = !me.google;
  $("#name-sec").hidden = me.is_guest;
  $("#name-form").name.value = me.name || "";
  $("#actions").innerHTML =
    link("Categories, budgets and goals", "Manage on the Plan page", "/app/budgets")
    + `<a class="li" href="/api/export.csv" download style="color:inherit"><span class="txt"><span class="t">Export all expenses</span><span class="s">Download a CSV file</span></span><span class="muted">↓</span></a>`
    + (me.is_guest ? row("Reload sample data", "Replaces everything in this demo", "reset", "danger-row") : "")
    + row(me.is_guest ? "Sign out and delete demo" : "Sign out", "", "logout")
    + (me.is_guest ? "" : row("Delete account", "Permanently removes your data", "delete", "danger-row"));
}

$("#actions").addEventListener("click", async (e) => {
  const id = e.target.closest("button.li")?.id; if (!id) return;
  try {
    if (id === "logout") {
      if (!me.is_guest || confirm("Signing out deletes this demo account and its data. Continue?")) { await api("/api/auth/logout", { method: "POST" }); location.href = "/app/login"; }
    } else if (id === "reset") {
      if (!confirm("Reload the sample data? Your changes will be replaced.")) return;
      await api("/api/reset-demo", { method: "POST" }); toast("Sample data reloaded"); load();
    } else if (id === "delete") {
      const pw = prompt(me.has_password ? "Enter your password to permanently delete your account and all its data:"
        : "Type your email address to permanently delete your account and all its data:");
      if (pw === null) return;
      await api("/api/me", { method: "DELETE", body: JSON.stringify(me.has_password ? { password: pw } : { confirm: pw }) }); location.href = "/app/login";
    }
  } catch (err) { toast(err.message, { kind: "bad" }); }
});

$("#pw-form").addEventListener("submit", async (e) => {
  e.preventDefault(); const f = e.target;
  try {
    await api("/api/me/password", { method: "POST", body: JSON.stringify({ current: f.current.value, new: f.new.value }) });
    const first = !me.has_password;
    f.reset(); toast(first ? "Password set" : "Password changed", { sub: first ? "You can now sign in with your email too." : "Other devices were signed out." });
    load();
  } catch (err) { toast(err.message, { kind: "bad" }); }
});
load().then(() => {
  if (new URLSearchParams(location.search).get("pw") !== "cleared") return;
  history.replaceState(null, "", "/app/account");
  toast("Google is now linked", { sub: "For safety the old password was removed and other devices were signed out. Set a new one below if you want one.", ms: 9000 });
  $("#pw-sec").scrollIntoView({ block: "center" });
});

$("#name-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("/api/me/name", { method: "PUT", body: JSON.stringify({ name: e.target.name.value }) });
    toast("Name saved"); setTimeout(() => location.reload(), 600);  // reload so the sidebar and greeting update
  } catch (err) { toast(err.message, { kind: "bad" }); }
});

// Desktop app only: the user's own Gemini key, kept in a local config file
async function loadKey() {
  const s = await api("/api/desktop/settings");
  $("#key-status").textContent = s.gemini_key_set ? `AI is on (key ${s.gemini_key_hint}).` : "AI is off. Using built-in rules.";
  $("#key-clear").hidden = !s.gemini_key_set;
  window.AI_LIVE = s.gemini_key_set;
}
async function saveKey(key) {
  try {
    await api("/api/desktop/settings", { method: "PUT", body: JSON.stringify({ gemini_key: key }) });
    $("#key-form").key.value = "";
    await loadKey();
    toast(key ? "Gemini key saved" : "Gemini key removed");
  } catch (e) { toast(e.message, { kind: "bad" }); }
}
if ($("#key-form")) {
  loadKey().catch(() => {});
  $("#key-form").addEventListener("submit", (e) => { e.preventDefault(); const k = e.target.key.value.trim(); if (k) saveKey(k); });
  $("#key-clear").onclick = () => saveKey("");
}

// Profile photo: cropped to a square and shrunk to 256 px here, so only a small JPEG is uploaded
const photoInput = Object.assign(document.createElement("input"), { type: "file", accept: "image/jpeg,image/png,image/webp,image/heic" });
function shrink(file) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file), img = new Image();
    img.onload = () => {
      const side = Math.min(img.naturalWidth, img.naturalHeight), out = Math.min(256, side), c = document.createElement("canvas");
      c.width = c.height = out;
      c.getContext("2d").drawImage(img, (img.naturalWidth - side) / 2, (img.naturalHeight - side) / 2, side, side, 0, 0, out, out);
      URL.revokeObjectURL(url); resolve(c.toDataURL("image/jpeg", 0.85));
    };
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error("That file couldn't be opened as a picture.")); };
    img.src = url;
  });
}
photoInput.addEventListener("change", async () => {
  const f = photoInput.files[0]; photoInput.value = ""; if (!f) return;
  try {
    await api("/api/me/photo", { method: "PUT", body: JSON.stringify({ photo: await shrink(f) }) });
    toast("Photo saved", { sub: "People in your shared homes see it too." }); setTimeout(() => location.reload(), 700);
  } catch (err) { toast(err.message, { kind: "bad" }); }
});
$("#profile").addEventListener("click", async (e) => {
  if (e.target.closest("#photo-pick")) photoInput.click();
  if (e.target.closest("#photo-remove")) {
    try { await api("/api/me/photo", { method: "DELETE" }); toast("Photo removed"); setTimeout(() => location.reload(), 600); }
    catch (err) { toast(err.message, { kind: "bad" }); }
  }
});
