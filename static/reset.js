const token = new URLSearchParams(location.search).get("token") || "";
const f = $("#reset-form"), errEl = $("#err");
if (!token) { errEl.textContent = "This page needs the link from your reset email."; errEl.hidden = false; }
f.addEventListener("submit", async (e) => {
  e.preventDefault(); errEl.hidden = true;
  if (f.password.value !== f.confirm.value) { errEl.textContent = "The two passwords don't match."; errEl.hidden = false; return; }
  try {
    await api("/api/auth/reset", { method: "POST", body: JSON.stringify({ token, password: f.password.value }) });
    toast("Password updated", { sub: "Sign in with your new password.", ms: 2500 });
    setTimeout(() => (location.href = "/app/login"), 1500);
  } catch (err) { errEl.textContent = err.message; errEl.hidden = false; }
});
