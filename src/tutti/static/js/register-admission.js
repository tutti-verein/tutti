// SPDX-License-Identifier: AGPL-3.0-or-later
// Dialog "Aufnehmen" of the member page (#1375): the fields of a new person are shown, and sent, only while
// "Neue Person anlegen" is chosen. Loaded after dialog-fill.js, whose listeners set the choice of the row first.
// In its own file because the CSP forbids inline scripts.
(function () {
  "use strict";

  const NEW = "new";

  /** Shows the fields of a new person when the dialog asks for one; hidden ones are neither sent nor checked. */
  function update(modal) {
    const choice = modal.querySelector("select[name=person_id]");
    const block = modal.querySelector("[data-nw-new-person]");
    const shown = !choice.disabled && choice.value === NEW;
    block.hidden = !shown;
    block.querySelectorAll("input, select").forEach(function (control) { control.disabled = !shown; });
  }

  document.addEventListener("show.bs.modal", function (event) {
    if (event.target.id === "admission-modal") { update(event.target); }
  });
  document.addEventListener("nw:modal-restored", function (event) {
    if (event.target.id === "admission-modal") { update(event.target); }
  }, true);
  document.addEventListener("change", function (event) {
    const modal = event.target.closest("#admission-modal");
    if (modal && event.target.name === "person_id") { update(modal); }
  });
})();
