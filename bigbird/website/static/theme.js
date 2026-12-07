// The light/dark switch. Loaded in <head> so the chosen theme is set before the page is drawn (no flash).
// The choice is remembered in this browser only (localStorage); without one the page follows the system setting.
(function () {
  document.documentElement.classList.add("js");   // the pickers' filter boxes show only with scripts
  try {
    var saved = localStorage.getItem("bigbird-theme");
    if (saved === "light" || saved === "dark") document.documentElement.setAttribute("data-theme", saved);
  } catch (error) { /* storage blocked: follow the system */ }
})();

// Whether the page is dark now: the switch's choice, else the system's
function isDark() {
  var chosen = document.documentElement.getAttribute("data-theme");
  if (chosen) return chosen === "dark";
  return window.matchMedia("(prefers-color-scheme: dark)").matches;
}

// The switch: flip the theme, remember it, and tell the maps (they change their style in place)
function toggleTheme() {
  var next = isDark() ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", next);
  try { localStorage.setItem("bigbird-theme", next); } catch (error) { /* not remembered */ }
  document.dispatchEvent(new Event("bigbird-theme"));
}
