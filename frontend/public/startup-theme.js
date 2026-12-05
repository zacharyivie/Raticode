// Runs from index.html's head, before the startup screen paints, so a light theme
// doesn't open on a dark screen. The window's CSP allows only script-src 'self', so
// this can't be inline. useAppSettings writes gofer-ui-theme ("light" or "dark")
// whenever the resolved theme changes; before it ever has, the system theme decides.
(function applyStartupTheme() {
  let theme = "";
  try {
    theme = window.localStorage.getItem("gofer-ui-theme");
  } catch {
    // Storage may be unavailable; the system theme decides.
  }
  if (theme !== "light" && theme !== "dark") {
    const systemDark = typeof window.matchMedia === "function" && window.matchMedia("(prefers-color-scheme: dark)").matches;
    theme = systemDark ? "dark" : "light";
  }
  document.documentElement.classList.toggle("dark", theme === "dark");
})();
