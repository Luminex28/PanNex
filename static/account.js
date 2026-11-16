let me = null;
const row = (t, s, id, cls = "") => `<button class="li ${cls}" id="${id}" style="width:100%;text-align:left"><span class="txt"><span class="t">${t}</span>${s ? `<span class="s">${s}</span>` : ""}</span></button>`;
const link = (t, s, href) => `<a class="li" href="${href}" style="color:inherit"><span class="txt"><span class="t">${t}</span>${s ? `<span class="s">${s}</span>` : ""}</span><span class="muted">›</span></a>`;

async function load() {
  me = await api("/api/me");
  const since = new Date(me.created_at.replace(" ", "T") + "Z").toLocaleDateString("en-IN", { day: "numeric", month: "long", year: "numeric" });
  $("#profile").innerHTML = `<div class="big-avatar">${me.is_guest ? "👤" : esc(me.email[0].toUpperCase())}</div>
    <div style="font-size:20px;font-weight:600">${me.is_guest ? "Demo account" : esc(me.email)}</div>
    <div class="muted small">${me.is_guest ? "Sample data. Deleted when you sign out or after 7 days." : "Member since " + since}</div>
    ${me.is_guest ? `<a class="btn primary" href="/login?mode=signup" style="margin-top:8px">Create an account to keep your data</a>` : ""}`;
  $("#stats").innerHTML = `<div class="kv"><span>Expenses logged</span><b>${me.expense_count}</b></div>
    <div class="kv"><span>Custom categories</span><b>${me.custom_category_count}</b></div>`;
  $("#pw-sec").hidden = me.is_guest;
  $("#actions").innerHTML =
    link("Categories, budgets and goals", "Manage on the Plan page", "/budgets")
    + `<a class="li" href="/api/export.csv" download style="color:inherit"><span class="txt"><span class="t">Export all expenses</span><span class="s">Download a CSV file</span></span><span class="muted">↓</span></a>`
    + (me.is_guest ? row("Reload sample data", "Replaces everything in this demo", "reset", "danger-row") : "")
    + row(me.is_guest ? "Sign out and delete demo" : "Sign out", "", "logout")
    + (me.is_guest ? "" : row("Delete account", "Permanently removes your data", "delete", "danger-row"));
}

$("#actions").addEventListener("click", async (e) => {
  const id = e.target.closest("button.li")?.id; if (!id) return;
  try {
    if (id === "logout") {
      if (!me.is_guest || confirm("Signing out deletes this demo account and its data. Continue?")) { await api("/api/auth/logout", { method: "POST" }); location.href = "/login"; }
    } else if (id === "reset") {
      if (!confirm("Reload the sample data? Your changes will be replaced.")) return;
      await api("/api/reset-demo", { method: "POST" }); toast("Sample data reloaded"); load();
    } else if (id === "delete") {
      const pw = prompt("Enter your password to permanently delete your account and all its data:");
      if (pw === null) return;
      await api("/api/me", { method: "DELETE", body: JSON.stringify({ password: pw }) }); location.href = "/login";
    }
  } catch (err) { toast(err.message, { kind: "bad" }); }
});

$("#pw-form").addEventListener("submit", async (e) => {
  e.preventDefault(); const f = e.target;
  try {
    await api("/api/me/password", { method: "POST", body: JSON.stringify({ current: f.current.value, new: f.new.value }) });
    f.reset(); toast("Password changed", { sub: "Other devices were signed out." });
  } catch (err) { toast(err.message, { kind: "bad" }); }
});
load();
