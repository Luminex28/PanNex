// PanNex desktop (Linux and Windows): an Electron window around the PanNex Flask app, which runs locally on the bundled Python.
// Data stays on this computer. Linux: SQLite in ~/.local/share/pannex, settings (Gemini key) in ~/.config/PanNex.
// Windows: SQLite in %LOCALAPPDATA%\PanNex\data, settings in %APPDATA%\PanNex.
const { app, BrowserWindow, Menu, dialog, ipcMain, session, shell } = require("electron");
const { spawn } = require("child_process");
const crypto = require("crypto");
const fs = require("fs");
const http = require("http");
const net = require("net");
const os = require("os");
const path = require("path");

const PREFERRED_PORT = 43117;  // fixed when free, so the page keeps the same origin (local settings survive restarts)
const TOKEN = crypto.randomBytes(24).toString("hex");

const IS_WIN = process.platform === "win32";
app.setName("PanNex");
if (IS_WIN) app.setAppUserModelId("app.pannex.desktop");  // taskbar grouping and pinning
else process.umask(0o077);  // the database, key file and logs are readable by this user only
if (!app.requestSingleInstanceLock()) app.quit();

const dataDir = IS_WIN
  ? path.join(process.env.LOCALAPPDATA || app.getPath("appData"), "PanNex", "data")
  : path.join(process.env.XDG_DATA_HOME || path.join(os.homedir(), ".local", "share"), "pannex");
// The app was called FinNex before 1.8.0: move its data and settings over once so nothing is lost.
function adoptOld(oldDir, newDir) {
  try { if (fs.existsSync(oldDir) && !fs.existsSync(newDir)) { fs.mkdirSync(path.dirname(newDir), { recursive: true }); fs.renameSync(oldDir, newDir); } } catch {}
}
adoptOld(IS_WIN ? path.join(process.env.LOCALAPPDATA || app.getPath("appData"), "FinNex") : path.join(path.dirname(dataDir), "finnex"),
         IS_WIN ? path.dirname(dataDir) : dataDir);
adoptOld(path.join(app.getPath("appData"), "FinNex"), app.getPath("userData"));
const configFile = path.join(app.getPath("userData"), "config.json");
const logFile = path.join(app.getPath("userData"), "server.log");

// Packaged: resources/backend/{python,app}. From source (npm start): build/backend, or system python + repo checkout.
function backend() {
  const root = app.isPackaged ? path.join(process.resourcesPath, "backend") : path.join(__dirname, "build", "backend");
  const bundled = IS_WIN ? path.join(root, "python", "python.exe") : path.join(root, "python", "bin", "python3");
  if (fs.existsSync(bundled)) return { python: bundled, appDir: path.join(root, "app"), server: path.join(root, "app", "server.py") };
  const repo = path.resolve(__dirname, "..");
  const venv = IS_WIN ? path.join(repo, ".venv", "Scripts", "python.exe") : path.join(repo, ".venv", "bin", "python");
  return { python: process.env.PANNEX_PYTHON || (fs.existsSync(venv) ? venv : IS_WIN ? "python" : "python3"), appDir: repo, server: path.join(__dirname, "server.py") };
}

function readConfig() {
  try { return JSON.parse(fs.readFileSync(configFile, "utf8")); } catch { return {}; }
}

function portFree(port) {
  return new Promise((resolve) => {
    const s = net.createServer().once("error", () => resolve(false)).listen(port, "127.0.0.1", () => s.close(() => resolve(true)));
  });
}
async function pickPort() {
  if (await portFree(PREFERRED_PORT)) return PREFERRED_PORT;
  return new Promise((resolve) => { const s = net.createServer().listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => resolve(p)); }); });
}

let server = null, win = null, baseURL = null, quitting = false;

function startServer(port) {
  fs.mkdirSync(dataDir, { recursive: true });
  fs.mkdirSync(path.dirname(logFile), { recursive: true });
  const { python, appDir, server: script } = backend();
  const cfg = readConfig();
  const env = {
    ...process.env,
    PANNEX_DESKTOP: "1", PANNEX_APP_DIR: appDir, PANNEX_CONFIG: configFile, PANNEX_TOKEN: TOKEN,
    PORT: String(port), DB_PATH: path.join(dataDir, "finance.db"),
    APP_TZ: Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Kolkata",
    GEMINI_API_KEY: cfg.GEMINI_API_KEY || "",  // set even when empty so no stray .env can turn it on
    DATABASE_URL: "", PYTHONNOUSERSITE: "1", PYTHONDONTWRITEBYTECODE: "1",
  };
  for (const k of ["PYTHONPATH", "PYTHONHOME", "SECRET_KEY", "SMTP_HOST", "PUBLIC_URL", "COOKIE_SECURE"]) delete env[k];
  const log = fs.createWriteStream(logFile, { flags: "w" });
  // windowsHide: no console window flashes up behind the app on Windows
  server = spawn(python, [script], { cwd: appDir, env, stdio: ["pipe", "pipe", "pipe"], windowsHide: true });
  server.stdout.pipe(log); server.stderr.pipe(log);
  server.on("exit", (code) => {
    server = null;
    if (!quitting) {
      dialog.showErrorBox("PanNex stopped", `The PanNex engine stopped unexpectedly (code ${code}).\n\nDetails are in ${logFile}`);
      app.quit();
    }
  });
}

function waitForServer(url, timeoutMs = 45000) {
  const until = Date.now() + timeoutMs;
  return new Promise((resolve, reject) => {
    const tryOnce = () => {
      const req = http.get(url + "/api/health", { headers: { Cookie: `pannex_desktop=${TOKEN}` } }, (res) => {
        res.resume();
        if (res.statusCode === 200) return resolve();
        retry();
      });
      req.on("error", retry);
      req.setTimeout(2000, () => req.destroy());
    };
    const retry = () => {
      if (!server) return reject(new Error("The PanNex engine did not start."));
      if (Date.now() > until) return reject(new Error("The PanNex engine took too long to start."));
      setTimeout(tryOnce, 150);
    };
    tryOnce();
  });
}

const isLocal = (url) => { try { return new URL(url).origin === baseURL; } catch { return false; } };

function createWindow() {
  win = new BrowserWindow({
    width: 1240, height: 840, minWidth: 380, minHeight: 560, show: false, title: "PanNex",
    backgroundColor: "#101010", autoHideMenuBar: true, icon: path.join(__dirname, "icon.png"),
    webPreferences: { preload: path.join(__dirname, "preload.js"), contextIsolation: true, sandbox: true, nodeIntegration: false, spellcheck: true },
  });
  win.once("ready-to-show", () => win.show());
  // Links to other sites open in the normal web browser; the app window only shows PanNex.
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (isLocal(url)) return { action: "allow" };
    if (/^https?:/.test(url)) shell.openExternal(url);
    return { action: "deny" };
  });
  win.webContents.on("will-navigate", (e, url) => {
    if (!isLocal(url) && !url.startsWith("file:")) { e.preventDefault(); if (/^https?:/.test(url)) shell.openExternal(url); }
  });
  win.loadFile(path.join(__dirname, "loading.html"));
  return win;
}

function setupSession() {
  const ses = session.defaultSession;
  // Microphone (voice expense logging) for PanNex pages only; everything else is refused.
  ses.setPermissionRequestHandler((wc, permission, cb, details) => {
    const audioOnly = !details.mediaTypes || details.mediaTypes.every((t) => t === "audio");
    cb(permission === "media" && audioOnly && isLocal(details.requestingUrl || wc.getURL()));
  });
  ses.setPermissionCheckHandler((wc, permission, origin) => permission === "media" && origin === baseURL);
}

ipcMain.handle("pannex:save-pdf", async (e, title) => {
  if (!isLocal(e.sender.getURL())) return false;
  const owner = BrowserWindow.fromWebContents(e.sender);
  const name = title.replace(/[\\/:*?"<>|]+/g, "-").replace(/\s+/g, " ").trim().slice(0, 80) || "PanNex report";
  const { canceled, filePath } = await dialog.showSaveDialog(owner, {
    title: "Save report as PDF", defaultPath: path.join(app.getPath("documents"), `${name}.pdf`),
    filters: [{ name: "PDF", extensions: ["pdf"] }],
  });
  if (canceled || !filePath) return false;
  const pdf = await e.sender.printToPDF({ printBackground: true, pageSize: "A4", margins: { marginType: "default" } });
  fs.writeFileSync(filePath, pdf);
  shell.showItemInFolder(filePath);
  return true;
});

function buildMenu() {
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    { label: "PanNex", submenu: [
      { label: "Dashboard", accelerator: "CmdOrCtrl+D", click: () => win && win.loadURL(baseURL + "/app") },
      { label: "Open data folder", click: () => shell.openPath(dataDir) },
      { type: "separator" }, { role: "quit" },
    ] },
    { role: "editMenu" },
    { label: "View", submenu: [
      { role: "reload" }, { role: "resetZoom" }, { role: "zoomIn" }, { role: "zoomOut" },
      { type: "separator" }, { role: "togglefullscreen" }, { role: "toggleDevTools" },
    ] },
    { label: "Help", submenu: [
      { label: `About PanNex ${app.getVersion()}`, click: () => dialog.showMessageBox(win, {
        type: "info", title: "About PanNex", message: `PanNex ${app.getVersion()}`,
        detail: `AI-powered personal finance and budgeting assistant.\nYour data is stored on this computer in ${dataDir}.\n\nGeneral budgeting help only, not investment advice.`,
      }) },
      { label: "Show engine log", click: () => shell.openPath(logFile) },
    ] },
  ]));
}

app.on("second-instance", () => { if (win) { if (win.isMinimized()) win.restore(); win.focus(); } });

app.whenReady().then(async () => {
  buildMenu();
  createWindow();
  const port = await pickPort();
  baseURL = `http://127.0.0.1:${port}`;
  setupSession();
  await session.defaultSession.cookies.set({ url: baseURL, name: "pannex_desktop", value: TOKEN, httpOnly: true, sameSite: "strict" });
  startServer(port);
  try {
    await waitForServer(baseURL);
    await win.loadURL(baseURL + "/app");
  } catch (err) {
    if (quitting) return;
    dialog.showErrorBox("PanNex couldn't start", `${err.message}\n\nDetails are in ${logFile}`);
    app.quit();
  }
});

function stopServer() {
  quitting = true;
  if (server) { try { server.stdin.end(); } catch {} const s = server; setTimeout(() => { try { s.kill("SIGKILL"); } catch {} }, 1500).unref(); }
}
app.on("before-quit", stopServer);
app.on("window-all-closed", () => app.quit());
