// SPDX-License-Identifier: AGPL-3.0-or-later
// Selection bar of a list: the score list (#730, scores/list.html and scores/_results.html) and the requests for
// printed parts (#1467, part_requests/list.html). The row checkboxes (name="id") belong to the filter form or to the
// form the bar names in data-form; this script counts the checked ones, shows the bar "N ausgewählt"
// with its buttons as soon as one is checked, and drives the header checkbox "select all on this page".
// Table and phone list both carry a box per score set but only one is visible, so the count is made of the
// distinct values of the visible boxes. htmx replaces the results while filtering, so everything listens on
// the document and the state is recomputed after each swap. The form uses hx-push-url, so htmx restores the whole
// body from its history cache on "Back": bar and counter are therefore looked up anew on every refresh and the
// clear button is handled by delegation, never by references taken once. The bar height goes into the custom
// property --nw-selbar-h so the page keeps room above the fixed phone bar. Without JavaScript the bar stays
// visible (no "nw-selbar-js" class) and the boxes and buttons work as plain form controls.
(function () {
  "use strict";

  var first = document.querySelector(".nw-selbar");
  if (!first) { return; }

  var BOXES = 'input[type="checkbox"][name="id"][form="' + (first.dataset.form || "score-filters") + '"]';

  /**
   * Tells whether an element is shown (the table or the list is hidden by a media query).
   *
   * @param {Element} element Checkbox to test.
   * @returns {boolean} True when it takes up space on the page.
   */
  function visible(element) {
    return element.getClientRects().length > 0;
  }

  /**
   * Lists the checkboxes of the rows that are currently displayed.
   *
   * @returns {HTMLInputElement[]} Visible row boxes in document order.
   */
  function rowBoxes() {
    return Array.prototype.filter.call(document.querySelectorAll(BOXES), visible);
  }

  /**
   * Recomputes count, bar visibility and the state of the header checkbox.
   *
   * @returns {void}
   */
  function refresh() {
    // Fresh lookups: after a history restore the old nodes are gone
    var bar = document.querySelector(".nw-selbar");
    if (!bar) { return; }
    var counter = bar.querySelector(".nw-selbar-count");
    var countText = bar.getAttribute("data-count-text") || "{n}";
    var boxes = rowBoxes();
    var checked = boxes.filter(function (box) { return box.checked; });
    var values = {};
    checked.forEach(function (box) { values[box.value] = true; });
    var count = Object.keys(values).length;
    counter.textContent = countText.replace("{n}", String(count));
    bar.classList.add("nw-selbar-js");
    bar.classList.toggle("is-active", count > 0);
    // Real height for the bottom padding of the page (only while the bar is shown)
    if (count > 0) {
      document.documentElement.style.setProperty("--nw-selbar-h", bar.offsetHeight + "px");
    } else {
      document.documentElement.style.removeProperty("--nw-selbar-h");
    }
    var all = document.querySelector("[data-select-all]");
    if (all) {
      all.checked = boxes.length > 0 && checked.length === boxes.length;
      all.indeterminate = checked.length > 0 && checked.length < boxes.length;
    }
  }

  document.addEventListener("change", function (event) {
    var target = event.target;
    if (!(target instanceof HTMLInputElement)) { return; }
    if (target.hasAttribute("data-select-all")) {
      // All boxes, table and phone list alike, so a resize keeps the selection
      Array.prototype.forEach.call(document.querySelectorAll(BOXES), function (box) { box.checked = target.checked; });
      refresh();
    } else if (target.matches(BOXES)) {
      // The same score set in the other (hidden) layout follows, so a resize keeps the selection
      Array.prototype.forEach.call(document.querySelectorAll(BOXES), function (box) {
        if (box.value === target.value) { box.checked = target.checked; }
      });
      refresh();
    }
  });

  document.addEventListener("click", function (event) {
    if (!(event.target instanceof Element) || !event.target.closest(".nw-selbar-clear")) { return; }
    Array.prototype.forEach.call(document.querySelectorAll(BOXES), function (box) { box.checked = false; });
    refresh();
  });

  document.addEventListener("htmx:afterSwap", refresh);
  document.addEventListener("htmx:historyRestore", refresh);
  window.addEventListener("resize", refresh);
  // Back/forward navigation restores ticked boxes without a change event
  window.addEventListener("pageshow", refresh);

  refresh();
})();
