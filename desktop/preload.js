// Runs in the FinNex window before the page. Exposes only what the web app needs from the desktop.
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("finnexDesktop", {
  savePDF: (title) => ipcRenderer.invoke("finnex:save-pdf", String(title || "FinNex report")),
});
