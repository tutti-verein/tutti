// SPDX-License-Identifier: AGPL-3.0-or-later
// Master sheet of the card index, section "Zugang" (#713): after a search for a login (a plain GET
// that reloads the sheet) the dialog "Benutzer verbinden" opens again with the result. In its own
// file because the CSP forbids inline scripts.
(function () {
  "use strict";

  document.addEventListener("DOMContentLoaded", () => {
    const dialog = document.getElementById("link-user-modal");
    if (!dialog || !dialog.dataset.openOnSearch || !window.bootstrap) {
      return;
    }
    window.bootstrap.Modal.getOrCreateInstance(dialog).show();
  });
})();
