// RT Computer Use's on-screen bar and marks: they receive what Rem is doing and send
// back Stop, Resume and the user's answers. They never see screenshots or typed text.
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("computerOverlay", {
  onState: (callback) => {
    const listener = (_event, state) => callback(state);
    ipcRenderer.on("gofer:computer-overlay-state", listener);
    return () => ipcRenderer.removeListener("gofer:computer-overlay-state", listener);
  },
  // Images and video previews the main process loaded for the message's links.
  onMedia: (callback) => {
    const listener = (_event, media) => callback(media);
    ipcRenderer.on("gofer:computer-overlay-media", listener);
    return () => ipcRenderer.removeListener("gofer:computer-overlay-media", listener);
  },
  send: (action, id = "", value = "") => ipcRenderer.send("gofer:computer-overlay-action", { action, id, value }),
  // Where the page drew its card, ring and label, so the window can be shaped to them.
  layout: (boxes) => ipcRenderer.send("gofer:computer-overlay-action", { action: "layout", boxes }),
});
