// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Dialog "Projekt verknüpfen" of the committee (#772).
 *
 * One dialog serves every button of a page. The button that opens it carries `data-project-target`
 * (`item` or `decision`), `data-project-id` (the id of that item or decision) and `data-return` (the
 * page and anchor to come back to). Before the dialog opens this fills the hidden fields of its
 * search form, clears the search text and asks htmx for the projects (the event `project-load`);
 * typing in the field searches again (htmx, `hx-trigger` of the form). Linking is a plain form post
 * of the fragment, so it works without more script.
 *
 * The box "Stand des Projekts" below an item is loaded by htmx when it is opened. htmx does not swap
 * an error answer (403, 404), so the box would stay on "Wird geladen …": for a failed request of such
 * a box the hint from its `data-stand-error` (translated by the template) replaces the text.
 */
(function () {
  "use strict";

  /**
   * Replaces "Wird geladen …" of a box by its hint when loading the state failed.
   *
   * @param {Event} event htmx:responseError or htmx:sendError, fired on the element that sent the request.
   */
  function showStandError(event) {
    const box = event.target instanceof Element ? event.target.closest("[data-stand-box]") : null;
    const content = box ? box.querySelector(".nw-stand-content") : null;
    if (!content) {
      return;
    }
    content.textContent = box.getAttribute("data-stand-error") || "";
  }

  document.addEventListener("htmx:responseError", showStandError);
  document.addEventListener("htmx:sendError", showStandError);

  document.querySelectorAll("[data-project-modal]").forEach(function (modal) {
    const form = modal.querySelector("[data-project-search]");
    const results = modal.querySelector("#project-results");

    modal.addEventListener("show.bs.modal", function (event) {
      const button = event.relatedTarget;
      if (!button) {
        return;
      }
      form.querySelector('[data-field="target"]').value = button.getAttribute("data-project-target") || "item";
      form.querySelector('[data-field="id"]').value = button.getAttribute("data-project-id") || "";
      form.querySelector('[data-field="return_to"]').value = button.getAttribute("data-return") || "";
      form.querySelector('[name="q"]').value = "";
      results.textContent = "";
      if (window.htmx) {
        window.htmx.trigger(form, "project-load");
      }
    });

    modal.addEventListener("shown.bs.modal", function () {
      form.querySelector('[name="q"]').focus();
    });
  });
})();
