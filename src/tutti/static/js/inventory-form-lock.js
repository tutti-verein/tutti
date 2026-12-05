// SPDX-License-Identifier: AGPL-3.0-or-later
// Form of a new inventory item (#514): the sections after the first block stay disabled until the item has a name
// and a category, because the listed fields (size, colour, cut, inspection) only fill once the category is known.
// Without JavaScript nothing is locked and the server checks the form as before.
(function () {
  "use strict";

  /**
   * Locks or unlocks the dependent sections of one form.
   *
   * @param {HTMLFormElement} form Form marked with data-lock-until-category.
   * @param {boolean} touched Whether the category was chosen by hand (also "– ohne –").
   * @returns {void}
   */
  function update(form, touched) {
    var name = form.querySelector("#name");
    var category = form.querySelector("#category_id");
    var ready = name.value.trim() !== "" && (touched || category.value !== "");
    form.querySelectorAll("[data-locked-section]").forEach(function (section) {
      section.disabled = !ready;
    });
    var hint = form.querySelector("[data-lock-hint]");
    if (hint) hint.hidden = ready;
  }

  document.querySelectorAll("form[data-lock-until-category]").forEach(function (form) {
    var touched = false;
    form.querySelector("#name").addEventListener("input", function () { update(form, touched); });
    form.querySelector("#category_id").addEventListener("change", function () { touched = true; update(form, touched); });
    update(form, touched);
  });
})();
