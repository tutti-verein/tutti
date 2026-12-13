// SPDX-License-Identifier: AGPL-3.0-or-later
// Two small form helpers shared by all pages; in their own file because the CSP forbids inline
// handlers like onsubmit="return confirm(...)":
// - data-confirm asks before the form is sent, e.g. deleting a setlist or score set
// - data-warn-unsaved asks before leaving the page with changes that were not saved
// - logout deletes the drafts of the committee minutes (tutti-minutes:*) that committee-minutes.js keeps in
//   localStorage, so they do not stay on a shared browser
// - shown.bs.modal focuses the [autofocus] field of the opened modal
(function () {
  "use strict";
  document.addEventListener("submit", (event) => {
    const form = event.target.closest("form[data-confirm]");
    if (form && !window.confirm(form.dataset.confirm)) {
      event.preventDefault();
    }
  });

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!form.matches || !form.matches("form[action='/auth/logout']")) {
      return;
    }
    try {
      Object.keys(window.localStorage)
        .filter((key) => key.startsWith("tutti-minutes:"))
        .forEach((key) => window.localStorage.removeItem(key));
    } catch (error) {
      // Storage blocked: nothing was kept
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
