// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Forms of a donation and of a donor (#700, buchhaltung/donation_form.html and donor_form.html).
 *
 * Shows only what applies: the fields of a new donor once "Neuer Spender" is chosen, name and address only for
 * somebody who is not taken from the member register, and per kind of donation its own fields. What is hidden is also
 * disabled, so the browser neither checks nor sends it. Without this file everything still works, the server ignores
 * what does not apply. In its own file because the CSP forbids inline scripts.
 */
(function () {
  "use strict";

  const form = document.querySelector("[data-donation-form]");
  if (!form) { return; }

  const donor = form.querySelector("[data-donor]");
  const added = form.querySelector("[data-new-donor]");
  const person = form.querySelector("[data-donor-person]");
  const name = form.querySelector("#donor-name");

  /**
   * Shows or hides a part of the form with its fields.
   *
   * @param {Element} part The part.
   * @param {boolean} shown Whether it applies.
   */
  function show(part, shown) {
    part.hidden = !shown;
    part.querySelectorAll("input, select, textarea").forEach(function (field) { field.disabled = !shown; });
  }

  /** Shows what fits the choices; the inner parts come last, they also decide about their fields. */
  function update() {
    const entering = !added || donor.value === added.dataset.newDonor;
    if (added) { show(added, entering); }
    form.querySelectorAll("[data-donor-address]").forEach(function (part) {
      show(part, entering && !(person && person.value));
    });
    name.required = entering;
    const kind = form.querySelector("[name=kind]:checked");
    if (!kind) { return; }
    form.querySelectorAll("[data-kind]").forEach(function (part) {
      show(part, part.dataset.kind.split(" ").includes(kind.value));
    });
  }

  form.addEventListener("change", update);
  // The browser restores the choices of a page it goes back to
  window.addEventListener("pageshow", update);
  update();
})();
