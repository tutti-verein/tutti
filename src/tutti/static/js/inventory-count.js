// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Dialog "Zustand und Bemerkung" of the stocktaking checklist (#763).
 *
 * A count can have hundreds of entries, so the page holds one dialog (#count-entry-modal) and this
 * script fills it from the data attributes of the button that opened it (`show.bs.modal`): the
 * address of the entry, its name as title, condition, remark and the quantity already counted. The
 * main button says "Da und speichern" for a single item that is not checked yet, else "Speichern".
 * `return_to` holds the page the user is on, so a refused entry leads back to the same page and
 * modal-retry.js (#790) can open the dialog again with the typed values. In its own file because the
 * CSP forbids inline scripts. Without JavaScript the dialog does not open, like every modal of the app.
 */
(function () {
  "use strict";

  const modal = document.getElementById("count-entry-modal");
  if (!modal) { return; }
  const form = modal.querySelector("form");
  const save = form.querySelector("[data-count-save]");

  /**
   * Sets the main button from the data of the entry: a single item still open is found by saving.
   * @param {boolean} found Whether saving checks the item off as found.
   */
  function setSaveButton(found) {
    save.value = found ? "found" : "save";
    save.textContent = found ? save.dataset.labelFound : save.dataset.labelSave;
  }

  modal.addEventListener("show.bs.modal", function (event) {
    const trigger = event.relatedTarget;
    // A restore after a refusal (modal-retry.js) has no trigger: action and values are put back there
    if (!trigger) { return; }
    const data = trigger.dataset;
    form.action = data.entryAction;
    form.elements.counted.value = data.counted || "";
    form.elements.condition.value = data.condition || "";
    form.elements.note.value = data.note || "";
    form.elements.return_to.value = window.location.pathname + window.location.search;
    modal.querySelector(".modal-title").textContent = data.entryTitle || "";
    setSaveButton(data.found === "true");
  });

  // After a refused entry the dialog opens again with the typed values: only the main button is set again
  modal.addEventListener("nw:modal-restored", function (event) {
    setSaveButton(event.detail.trigger.found === "true");
  });
})();
