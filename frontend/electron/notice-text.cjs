// Electron on Linux hands a notification's body to the desktop as it is, and KDE and other
// desktops read that body as markup. So `<a href="…">` in words from a screen or a workflow
// would be a working link in Raticode's own notice. There the body is escaped, so it shows
// exactly as written. src/lib/backgroundNotices.js does the same for the window's notices.
// Titles are always plain text, and macOS and Windows show the body as plain text.
const ENTITIES = { "&": "&amp;", "<": "&lt;", ">": "&gt;" };

function noticeBody(text, platform = process.platform) {
  const body = String(text ?? "").slice(0, 300);
  return platform === "linux" ? body.replace(/[&<>]/g, (mark) => ENTITIES[mark]) : body;
}

module.exports = { noticeBody };
