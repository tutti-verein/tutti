// SPDX-License-Identifier: AGPL-3.0-or-later
// Master sheet of the card index, section "Beziehungen" (#716): after a search for a person (a
// plain GET that reloads the sheet) the dialog "Beziehung hinzufügen" opens again with the hits,
// and the dialog "Beziehung entfernen" learns the action and the name of its row. In its own file
// because the CSP forbids inline scripts.
(function () {
  "use strict";

  document.addEventListener("DOMContentLoaded", () => {
    const add = document.getElementById("relation-modal");
    if (add && add.dataset.openOnSearch && window.bootstrap) {
      window.bootstrap.Modal.getOrCreateInstance(add).show();
    }
    const remove = document.getElementById("relation-delete-modal");
    if (remove) {
      remove.addEventListener("show.bs.modal", (event) => {
        const trigger = event.relatedTarget;
        if (!trigger) {
          return;
        }
        remove.querySelector("form").action = trigger.dataset.action || "";
        remove.querySelector("[data-relation-name]").textContent = trigger.dataset.name || "";
      });
    }
  });
})();
