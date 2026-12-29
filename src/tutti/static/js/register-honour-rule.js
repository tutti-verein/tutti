// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * The dialogs of the honours catalogue (#1404, mitglieder/honour_catalog.html): only the fields the
 * chosen basis uses are shown. `data-rule-for` of a box lists the bases it belongs to. The fields of
 * a hidden box are switched off, so what was typed for another basis is not sent. After a refused
 * entry modal-retry.js sets the values again and fires `nw:modal-restored` on the modal. In its own
 * file because the CSP forbids inline scripts.
 */
(function () {
  "use strict";

  /**
   * Shows the boxes of the chosen basis and hides the others.
   * @param {HTMLSelectElement} select The select with the basis.
   */
  function sync(select) {
    select.closest("form").querySelectorAll("[data-rule-for]").forEach(function (box) {
      const used = box.dataset.ruleFor.split(" ").indexOf(select.value) !== -1;
      box.hidden = !used;
      box.querySelectorAll("input, select").forEach(function (control) { control.disabled = !used; });
    });
  }

  document.querySelectorAll("select[data-rule-basis]").forEach(function (select) {
    select.addEventListener("change", function () { sync(select); });
    select.closest(".modal").addEventListener("nw:modal-restored", function () { sync(select); });
    sync(select);
  });
})();
