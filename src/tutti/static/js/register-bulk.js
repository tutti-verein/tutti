// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Bulk selection of the member list (#712, mitglieder/people.html).
 *
 * The rows carry a check box each (name="person_id", form="bulk-form"), once in the table and once in
 * the phone list, of which only one is visible. This script keeps the two in step (the same person is
 * checked in both), drives "Alle auswählen", shows the number selected and enables the button that
 * opens the dialog only while somebody is selected. In the dialog it shows the value list that fits
 * the kind (status or area) and the label of the day that fits the action; the list that is not shown
 * is disabled so it is not sent, and archived values are offered for "Beenden" only. In its own file because the CSP forbids inline scripts.
 */
(function () {
  "use strict";

  const bar = document.querySelector("[data-bulk-bar]");
  if (!bar) { return; }
  const BOXES = 'input[type="checkbox"][name="person_id"][form="bulk-form"]';
  const all = bar.querySelector("[data-bulk-all]");
  const count = bar.querySelector("[data-bulk-count]");
  const open = bar.querySelector("[data-bulk-open]");

  /**
   * Tells whether an element takes up space (the table or the list is hidden by a media query).
   * @param {Element} element Box to test.
   * @returns {boolean} True when shown.
   */
  function visible(element) {
    return element.getClientRects().length > 0;
  }

  /** Recomputes the count, the button and the state of "Alle auswählen" from the visible boxes. */
  function refresh() {
    const boxes = Array.prototype.filter.call(document.querySelectorAll(BOXES), visible);
    const checked = boxes.filter(function (box) { return box.checked; });
    count.textContent = checked.length > 0 ? count.dataset.text.replace("{n}", String(checked.length)) : "";
    open.disabled = checked.length === 0;
    all.checked = boxes.length > 0 && checked.length === boxes.length;
    all.indeterminate = checked.length > 0 && checked.length < boxes.length;
  }

  document.addEventListener("change", function (event) {
    const target = event.target;
    if (!(target instanceof HTMLInputElement)) { return; }
    if (target === all) {
      document.querySelectorAll(BOXES).forEach(function (box) { box.checked = all.checked; });
    } else if (target.matches(BOXES)) {
      // The same person in the other (hidden) layout follows, so a resize keeps the selection
      document.querySelectorAll(BOXES).forEach(function (box) {
        if (box.value === target.value) { box.checked = target.checked; }
      });
    } else {
      return;
    }
    refresh();
  });
  window.addEventListener("resize", refresh);
  // Back/forward restores the boxes the browser remembers
  window.addEventListener("pageshow", refresh);
  refresh();

  const modal = document.getElementById("bulk-modal");
  if (!modal) { return; }

  /** Shows the value list of the chosen kind and the label of the day of the chosen action. */
  function syncDialog() {
    const kind = modal.querySelector("[data-bulk-kind]").value;
    modal.querySelectorAll("[data-bulk-value]").forEach(function (box) {
      const show = box.dataset.bulkValue === kind;
      box.hidden = !show;
      box.querySelector("select").disabled = !show;
    });
    const ending = modal.querySelector("[data-bulk-action]").value === "end";
    // An archived value can only be ended, never given: its options are enabled for "Beenden" alone
    modal.querySelectorAll("option[data-archived]").forEach(function (option) {
      option.disabled = !ending;
      if (option.disabled && option.selected) { option.parentNode.value = ""; }
    });
    modal.querySelector("[data-bulk-day-assign]").hidden = ending;
    modal.querySelector("[data-bulk-day-end]").hidden = !ending;
    // A leaving also ends the fees (#1224)
    const status = modal.querySelector('[data-bulk-value="status"] select');
    const option = status.selectedOptions[0];
    modal.querySelector("[data-leave-hint]").hidden =
      ending || kind !== "status" || !(option && "leaves" in option.dataset);
  }

  modal.addEventListener("change", syncDialog);
  // After a refused entry the dialog opens again with the typed values: set what depends on them
  modal.addEventListener("nw:modal-restored", function () { syncDialog(); refresh(); });
  syncDialog();
})();
