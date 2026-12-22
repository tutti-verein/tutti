// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Dialogs of "Meine Daten" (#715, mitglieder/own.html and _own_dialogs.html).
 *
 * One dialog serves adding and changing a contact: the button that opens it carries the title, the
 * address of the form and, when changing, the values of the contact in data attributes; on
 * `show.bs.modal` this script puts them into the form. A second dialog confirms deleting a contact
 * and gets its address and the value the same way. After a refused entry modal-retry.js opens the
 * dialog again without a trigger and puts the values and the address back itself. In its own file
 * because the CSP forbids inline scripts.
 */
(function () {
  "use strict";

  /**
   * Sets a named field of the form if it exists.
   * @param {HTMLFormElement} form The form.
   * @param {string} name Name of the field.
   * @param {string} value New value.
   */
  function setField(form, name, value) {
    const control = form.elements[name];
    if (control) { control.value = value; }
  }

  const contact = document.querySelector("[data-own-contact-modal]");
  if (contact) {
    const form = contact.querySelector("form");
    contact.addEventListener("show.bs.modal", function (event) {
      const trigger = event.relatedTarget;
      // A restore after a refusal has no trigger: values and address are put back by modal-retry.js
      if (!trigger) { return; }
      const data = trigger.dataset;
      const edit = data.mode === "edit";
      form.setAttribute("action", data.action);
      contact.querySelector(".modal-title").textContent = data.title || "";
      setField(form, "kind", edit ? data.kind || "" : form.elements.kind.options[0].value);
      setField(form, "scope", edit ? data.scope || "" : form.elements.scope.options[0].value);
      setField(form, "value", edit ? data.value || "" : "");
      setField(form, "remark", edit ? data.remark || "" : "");
      setField(form, "sharing", edit ? data.sharing || "" : "intern");
    });
  }

  const remove = document.querySelector("[data-own-contact-delete]");
  if (remove) {
    remove.addEventListener("show.bs.modal", function (event) {
      const trigger = event.relatedTarget;
      if (!trigger) { return; }
      remove.querySelector("form").setAttribute("action", trigger.dataset.action);
      remove.querySelector("[data-delete-name]").textContent = trigger.dataset.name || "";
    });
  }
})();
