// SPDX-License-Identifier: AGPL-3.0-or-later
// Highlights the save button of a form once something changed (#510): the button marked data-save-button starts as an
// outline button and turns into the primary button on the first input, change or added or removed chip. Without
// JavaScript the button simply stays an outline button and saves as before.
(function () {
  "use strict";

  /**
   * Turns the save button of one form into the primary button.
   *
   * @param {HTMLFormElement} form Form marked with data-highlight-save.
   * @returns {void}
   */
  function highlight(form) {
    form.querySelectorAll("[data-save-button]").forEach(function (button) {
      button.classList.remove("btn-outline-secondary");
      button.classList.add("btn-primary");
    });
  }

  document.querySelectorAll("form[data-highlight-save]").forEach(function (form) {
    form.addEventListener("input", function () { highlight(form); });
    form.addEventListener("change", function () { highlight(form); });
    // Chips are added and removed by inventory-tags.js without an input event of their own
    new MutationObserver(function () { highlight(form); }).observe(form, { childList: true, subtree: true });
  });
})();
