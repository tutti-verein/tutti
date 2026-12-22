// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * The dialog "Feld anlegen" of the custom fields (#716): the options of a field are asked for only
 * when its kind is "Auswahl". The kind of an existing field cannot change, so its dialog needs no
 * script. After a refused entry modal-retry.js sets the values again and fires `nw:modal-restored`
 * on the modal; the options are shown or hidden to match the kind then. In its own file because the
 * CSP forbids inline scripts.
 */
(function () {
  "use strict";

  function sync(select) {
    const box = select.closest("form").querySelector("[data-field-choices]");
    if (box) { box.hidden = select.value !== "choice"; }
  }

  document.querySelectorAll("select[data-field-kind]").forEach(function (select) {
    select.addEventListener("change", function () { sync(select); });
    const modal = select.closest(".modal");
    if (modal) {
      modal.addEventListener("nw:modal-restored", function () { sync(select); });
    }
    sync(select);
  });
})();
