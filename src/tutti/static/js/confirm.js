// SPDX-License-Identifier: AGPL-3.0-or-later
// Two small form helpers shared by all pages; in their own file because the CSP forbids inline
// handlers like onsubmit="return confirm(...)":
// - data-confirm asks before the form is sent, e.g. deleting a setlist or score set
// - data-warn-unsaved asks before leaving the page with changes that were not saved
(function () {
  "use strict";
  document.addEventListener("submit", (event) => {
    const form = event.target.closest("form[data-confirm]");
    if (form && !window.confirm(form.dataset.confirm)) {
      event.preventDefault();
    }
  });

  let unsaved = false;
  document.addEventListener("input", (event) => {
    if (event.target.closest("form[data-warn-unsaved]")) {
      unsaved = true;
    }
  });
  document.addEventListener("submit", (event) => {
    if (event.target.closest("form[data-warn-unsaved]") && !event.defaultPrevented) {
      unsaved = false;
    }
  });
  window.addEventListener("beforeunload", (event) => {
    if (unsaved) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
})();
