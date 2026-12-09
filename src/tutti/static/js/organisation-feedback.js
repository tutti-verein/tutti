// SPDX-License-Identifier: AGPL-3.0-or-later
// Feedback of an event (#620, organisation/feedback.html and feedback_apply.html). In its own file because the CSP
// forbids inline scripts:
// - in the quick entry field Enter saves and Shift+Enter starts a new line, as in a chat on the phone; after htmx put
//   the empty form back the field gets the focus again, so the next thought can follow at once
// - on the page "In Vorlage übernehmen" only the fields of the chosen kind of change show; without JavaScript all
//   stay visible and the server reads the fields of the chosen kind
(function () {
  "use strict";

  document.addEventListener("keydown", function (event) {
    var field = event.target;
    if (!(field instanceof HTMLTextAreaElement) || !field.hasAttribute("data-feedback-input")) {
      return;
    }
    // An IME still composing a word uses Enter itself
    if (event.key !== "Enter" || event.shiftKey || event.altKey || event.ctrlKey || event.metaKey || event.isComposing) {
      return;
    }
    event.preventDefault();
    if (field.value.trim() && field.form) {
      field.form.requestSubmit();
    }
  });

  document.addEventListener("htmx:afterSettle", function (event) {
    var form = event.target;
    if (form && form.id === "feedback-capture") {
      var field = form.querySelector("[data-feedback-input]");
      if (field) {
        field.focus();
        // Puts the cursor after a text that came back with an error
        field.setSelectionRange(field.value.length, field.value.length);
      }
    }
  });

  /**
   * Shows the fieldsets of the chosen kind of change and hides the others.
   *
   * @param {HTMLFormElement} form The form "In Vorlage übernehmen".
   */
  function showKind(form) {
    var chosen = form.querySelector("[data-feedback-kind]:checked");
    var kind = chosen ? chosen.value : "";
    form.querySelectorAll("[data-feedback-kind-fields]").forEach(function (fieldset) {
      var kinds = fieldset.getAttribute("data-feedback-kind-fields").split(" ");
      fieldset.hidden = kinds.indexOf(kind) === -1;
    });
  }

  document.querySelectorAll("form[data-feedback-apply]").forEach(function (form) {
    showKind(form);
    form.addEventListener("change", function (event) {
      if (event.target.hasAttribute("data-feedback-kind")) {
        showKind(form);
      }
    });
  });
})();
