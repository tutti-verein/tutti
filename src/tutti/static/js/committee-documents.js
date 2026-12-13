// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Dialogs "Dokument hinzufügen" and "An Ausschuss senden" of the committee (#599).
 *
 * One dialog of each kind serves every button of a page. The button that opens it carries
 * `data-item` (the item the document belongs to, empty for the meeting) and `data-return` (the
 * page and anchor to come back to). The forms are plain forms, so sending works without more
 * script; this file only fills them before they open.
 */
(function () {
  "use strict";

  document.querySelectorAll("[data-document-modal]").forEach(function (modal) {
    modal.addEventListener("show.bs.modal", function (event) {
      var button = event.relatedTarget;
      if (!button) {
        return;
      }
      var back = modal.querySelector('[data-field="return_to"]');
      if (back) {
        back.value = button.getAttribute("data-return") || "";
      }
      var item = modal.querySelector('[data-field="item"]');
      if (item) {
        item.value = button.getAttribute("data-item") || "";
      }
    });
  });
})();
