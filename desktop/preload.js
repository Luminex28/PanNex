// Runs in the PanNex window before the page. Exposes only what the web app needs from the desktop.
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("pannexDesktop", {
  savePDF: (title) => ipcRenderer.invoke("pannex:save-pdf", String(title || "PanNex report")),
});
