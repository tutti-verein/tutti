// SPDX-License-Identifier: AGPL-3.0-or-later
// Two small form helpers shared by all pages; in their own file because the CSP forbids inline
// handlers like onsubmit="return confirm(...)":
// - data-confirm asks before the form is sent, e.g. deleting a setlist or score set
// - data-warn-unsaved asks before leaving the page with changes that were not saved
// - shown.bs.modal focuses the [autofocus] field of the opened modal
(function () {
  "use strict";
  document.addEventListener("submit", (event) => {
    const form = event.target.closest("form[data-confirm]");
    if (form && !window.confirm(form.dataset.confirm)) {
      event.preventDefault();
    }
  });

  // Bootstrap moves the focus to the dialog itself, so autofocus needs this nudge.
  document.addEventListener("shown.bs.modal", (event) => {
    const field = event.target.querySelector("[autofocus]");
    if (field) {
      field.focus();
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
