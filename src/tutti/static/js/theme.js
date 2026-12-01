// SPDX-License-Identifier: AGPL-3.0-or-later
// Color mode "System": follows prefers-color-scheme. The server sets data-bs-theme for light and
// dark itself (cookie), this script only acts when <html> carries data-nw-color-mode="system".
// It is loaded without defer in <head>, so the attribute is set before the first paint.
(function () {
  "use strict";
  var root = document.documentElement;
  if (root.getAttribute("data-nw-color-mode") !== "system") {
    return;
  }
  var query = window.matchMedia("(prefers-color-scheme: dark)");

  /**
   * Sets the Bootstrap theme attribute to the current system preference.
   */
  function apply() {
    root.setAttribute("data-bs-theme", query.matches ? "dark" : "light");
  }

  apply();
  query.addEventListener("change", apply);
})();
