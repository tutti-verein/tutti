// SPDX-License-Identifier: AGPL-3.0-or-later
// Keeps the keyboard focus useful in the edit mode of the overview (#672). After an action htmx swaps
// the whole list; a button that moved keeps its id and htmx restores the focus on it. A button that
// became disabled (the tile reached the top or bottom) cannot hold the focus, so it moves to the
// opposite button of the same tile or area (`data-fallback`), and when that is gone as well, to "Fertig".
(function () {
  "use strict";
  let pending = null;

  document.addEventListener("htmx:beforeRequest", (event) => {
    const button = event.detail.elt.querySelector ? event.detail.elt.querySelector("button[id]") : null;
    if (button) {
      pending = { id: button.id, fallback: button.dataset.fallback || "" };
    }
  });

  document.addEventListener("htmx:afterSettle", () => {
    if (!pending) {
      return;
    }
    const { id, fallback } = pending;
    pending = null;
    const usable = (element) => element && !element.disabled;
    const target = [id, fallback, "overview-done"].map((key) => document.getElementById(key)).find(usable);
    if (target && document.activeElement !== target) {
      target.focus();
    }
  });
})();
