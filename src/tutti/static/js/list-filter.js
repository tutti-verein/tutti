// SPDX-License-Identifier: AGPL-3.0-or-later
// Shows whether the filter form of a people list is applied (#609, organisation/_list_filter.html). The page
// renders the applied filter as the default state of the fields; as soon as a field differs from it, the button
// "Filtern" turns into the primary button and reads "Filter anwenden", so the color is not the only sign. Back on
// the applied state it is a grey outline button again. Without JavaScript the button stays "Filtern" and the form
// submits as a plain GET form; the "Suchen" key of the on-screen keyboard submits it either way.
(function () {
  "use strict";

  /**
   * Tells whether one field differs from the state the page was rendered with.
   *
   * @param {Element} field Input or select of the form.
   * @returns {boolean} True when the value, choice or tick changed.
   */
  function changed(field) {
    if (field instanceof HTMLSelectElement) {
      // A single select without a "selected" option starts on its first option ("Alle")
      var initial = 0;
      Array.prototype.forEach.call(field.options, function (option, index) {
        if (option.defaultSelected) { initial = index; }
      });
      return field.selectedIndex !== initial;
    }
    if (field instanceof HTMLInputElement) {
      if (field.type === "checkbox" || field.type === "radio") {
        return field.checked !== field.defaultChecked;
      }
      if (field.type === "hidden") {
        return false;
      }
      // Spaces around the search text do not change the filter, the server trims them too
      return field.value.trim() !== field.defaultValue.trim();
    }
    return false;
  }

  /**
   * Switches the button of one form between "Filtern" (applied) and "Filter anwenden" (pending).
   *
   * @param {HTMLFormElement} form Form marked with data-list-filter.
   * @returns {void}
   */
  function update(form) {
    var pending = Array.prototype.some.call(form.elements, changed);
    form.querySelectorAll("[data-list-filter-button]").forEach(function (button) {
      button.classList.toggle("btn-primary", pending);
      button.classList.toggle("btn-outline-secondary", !pending);
      button.querySelectorAll("[data-list-filter-clean]").forEach(function (label) { label.hidden = pending; });
      button.querySelectorAll("[data-list-filter-dirty]").forEach(function (label) { label.hidden = !pending; });
    });
  }

  document.querySelectorAll("form[data-list-filter]").forEach(function (form) {
    form.addEventListener("input", function () { update(form); });
    form.addEventListener("change", function () { update(form); });
    // The browser may restore typed values when the page comes back from the history (bfcache)
    window.addEventListener("pageshow", function () { update(form); });
    update(form);
  });
})();
