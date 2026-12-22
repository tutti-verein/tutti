// SPDX-License-Identifier: AGPL-3.0-or-later
// Big lineup of a score set (#904, scores/_parts.html): the field "Instrument suchen" filters the instrument rows by
// name, shows how many are left and unfolds the register sections that have a hit. A section without a hit is hidden.
// Without JavaScript the field stays hidden (attribute "hidden" in the page) and every row is visible. A link to a
// row inside a folded section ("Abgedeckt durch", the anchor after editing a part) unfolds the section first.
(function () {
  "use strict";

  var box = document.querySelector("[data-parts-filter]");
  var list = document.getElementById("parts-list");
  if (!list) { return; }
  var rows = Array.prototype.slice.call(list.querySelectorAll("[data-parts-row]"));
  var sections = Array.prototype.slice.call(list.querySelectorAll("[data-parts-section]"));

  /**
   * Unfolds every <details> around an element so it can be seen and scrolled to.
   *
   * @param {Element} element Target of a link.
   * @returns {void}
   */
  function reveal(element) {
    for (var node = element.parentElement; node && node !== document.body; node = node.parentElement) {
      if (node.tagName === "DETAILS") { node.open = true; }
    }
  }

  /**
   * Unfolds and scrolls to the row named by the URL fragment (also after a ``hashchange``), so a link into a folded
   * register section shows its target. Only ids inside the parts list are touched.
   *
   * @returns {void}
   */
  function revealHash() {
    if (!window.location.hash) { return; }
    var target = document.getElementById(decodeURIComponent(window.location.hash.slice(1)));
    if (target && list.contains(target)) {
      reveal(target);
      target.scrollIntoView();
    }
  }

  window.addEventListener("hashchange", revealHash);
  revealHash();

  if (!box) { return; }
  var input = box.querySelector("[data-parts-filter-input]");
  var count = box.querySelector("[data-parts-filter-count]");
  var empty = document.querySelector("[data-parts-filter-empty]");
  // The state of the sections before the first search, restored when the field is cleared
  var wasOpen = null;
  box.hidden = false;

  /**
   * Hides the rows that do not contain the search text and updates the count, the empty message and the sections.
   *
   * @returns {void}
   */
  function apply() {
    var query = input.value.trim().toLowerCase();
    var shown = 0;
    rows.forEach(function (row) {
      var match = query === "" || (row.getAttribute("data-parts-name") || "").indexOf(query) !== -1;
      row.hidden = !match;
      if (match) { shown += 1; }
    });
    if (query !== "" && wasOpen === null) {
      wasOpen = sections.map(function (section) { return section.open; });
    }
    sections.forEach(function (section, index) {
      var hits = section.querySelectorAll("[data-parts-row]:not([hidden])").length;
      section.hidden = hits === 0;
      if (query !== "") {
        section.open = hits > 0;
      } else if (wasOpen !== null) {
        section.open = wasOpen[index];
      }
    });
    if (query === "") { wasOpen = null; }
    if (count) {
      count.textContent = query === ""
        ? ""
        : (count.getAttribute("data-template") || "").replace("{shown}", String(shown));
    }
    if (empty) { empty.hidden = shown !== 0; }
  }

  input.addEventListener("input", apply);
  // The browser may restore the typed text when the page comes back from the history
  window.addEventListener("pageshow", apply);
  apply();
})();
