// SPDX-License-Identifier: AGPL-3.0-or-later
// Shows a part of a page on the whole screen, e.g. a report on the projector of an assembly (#703).
// A button names the part with data-present="<selector>". It stays hidden where the browser cannot
// do it (iPhone). Escape or the gesture of the browser ends it.
(() => {
  "use strict";

  for (const button of document.querySelectorAll("[data-present]")) {
    const stage = document.querySelector(button.dataset.present);
    if (!stage || !document.fullscreenEnabled) {
      continue;
    }
    button.hidden = false;
    button.addEventListener("click", () => {
      // Refused e.g. inside a frame: then the page simply stays as it is
      stage.requestFullscreen().catch(() => {});
    });
  }
})();
