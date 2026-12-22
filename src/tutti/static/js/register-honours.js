// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Selection on the page "Ehrungen" (#717, mitglieder/honours_due.html).
 *
 * Each list (the ones falling due and the planned ones) has a bar with "Alle auswählen", the number
 * selected and buttons. The boxes of the rows belong to the form of their list (name="pick",
 * form="<id>", the id stands in data-form of the bar). The buttons marked data-pick-needed are
 * enabled only while at least one box of the list is checked. In its own file because the CSP
 * forbids inline scripts.
 */
(function () {
  "use strict";

  /**
   * Wires one bar to the boxes of its form.
   * @param {HTMLElement} bar The element with data-pick-bar and data-form.
   */
  function wire(bar) {
    const boxes = () => Array.from(
      document.querySelectorAll('input[type="checkbox"][name="pick"][form="' + bar.dataset.form + '"]')
    );
    const all = bar.querySelector("[data-pick-all]");
    const count = bar.querySelector("[data-pick-count]");
    const needed = bar.querySelectorAll("[data-pick-needed]");

    /** Recomputes the count, the buttons and the state of "Alle auswählen". */
    function refresh() {
      const list = boxes();
      const checked = list.filter((box) => box.checked);
      count.textContent = checked.length > 0 ? count.dataset.text.replace("{n}", String(checked.length)) : "";
      needed.forEach((button) => { button.disabled = checked.length === 0; });
      all.checked = list.length > 0 && checked.length === list.length;
      all.indeterminate = checked.length > 0 && checked.length < list.length;
    }

    all.addEventListener("change", () => {
      boxes().forEach((box) => { box.checked = all.checked; });
      refresh();
    });
    document.addEventListener("change", (event) => {
      if (event.target instanceof HTMLInputElement && event.target.matches('[name="pick"]')) {
        refresh();
      }
    });
    refresh();
  }

  document.querySelectorAll("[data-pick-bar]").forEach(wire);
})();
