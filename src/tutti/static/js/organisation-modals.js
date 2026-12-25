// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Modals of the organisation module that one dialog serves for many rows (#764).
 *
 * The button that opens a dialog carries what to fill in as `data-*`; this file sets the dialog before it opens
 * (`show.bs.modal`, `event.relatedTarget`). The forms are plain forms, so saving needs no more script. A dialog that
 * the server refused opens again with the typed values (modal-retry.js, #790) on the event `nw:modal-restored`: then
 * only what the button decides (title, routes, parts) is set again and the typed values stay.
 *
 * - `#task-modal` (task rows): status, note and order of one task. The parts a task does not allow are hidden and
 *   their fields disabled, so a hidden `required` field cannot block the form. Each submit button names the route of
 *   its part with `data-formaction`, the key of the `data-*` that holds the path.
 * - `#document-modal`, `#contact-link-modal` (project page): title and task of a document, role of a contact.
 * - `#package-delete-modal`, `#document-delete-modal`, `#contact-link-remove-modal`: confirm to delete or remove;
 *   the path and the name come from the button.
 * - `#shift-assign-modal` (shift plan): htmx loads the forms of the shift into its body, here only the old content
 *   is replaced by a note while the new one comes, a failed load shows a short note, and after each swap the focus
 *   goes to the person field.
 * In its own file because the CSP forbids inline scripts.
 */
(function () {
  "use strict";

  /** "status-url" to "statusUrl", the key of the dataset. */
  function datasetKey(name) {
    return name.replace(/-([a-z])/g, function (match, letter) { return letter.toUpperCase(); });
  }

  /**
   * Calls `fill(data, restored)` with the `data-*` of the button when the dialog opens (`restored` false) and when
   * modal-retry.js opens it again after a refusal (`restored` true, the typed values are already in).
   */
  function onOpen(id, fill) {
    const modal = document.getElementById(id);
    if (!modal) { return; }
    modal.addEventListener("show.bs.modal", function (event) {
      if (event.relatedTarget && event.relatedTarget.dataset) {
        fill(modal, event.relatedTarget.dataset, false);
      }
    });
    modal.addEventListener("nw:modal-restored", function (event) {
      fill(modal, event.detail.trigger || {}, true);
    });
  }

  /** Shows a part of a dialog and enables its fields, or hides it and disables them. */
  function usePart(modal, part, used, data) {
    const section = modal.querySelector('[data-task-part="' + part + '"]');
    section.hidden = !used;
    section.querySelectorAll("select, textarea, button").forEach(function (control) {
      control.disabled = !used;
      if (used && control.dataset.formaction) {
        control.formAction = data[datasetKey(control.dataset.formaction)];
      }
    });
  }

  onOpen("task-modal", function (modal, data, restored) {
    const form = modal.querySelector("[data-task-form]");
    const title = modal.querySelector(".modal-title");
    if (!restored) {
      form.reset();
      title.textContent = data.taskTitle || title.dataset.titleFallback;
    }
    form.querySelector('[name="view"]').value = data.view || "project";
    usePart(modal, "status", Boolean(data.statusUrl), data);
    usePart(modal, "note", Boolean(data.noteUrl), data);
    usePart(modal, "order", Boolean(data.moveUrl), data);
    if (!restored && data.status) {
      form.querySelector('[name="status"]').value = data.status;
    }
  });

  onOpen("document-modal", function (modal, data, restored) {
    const form = modal.querySelector("form");
    const title = form.querySelector('[name="title"]');
    form.setAttribute("action", data.documentUrl);
    title.placeholder = data.documentFilename || "";
    modal.querySelector("[data-document-filename]").textContent = data.documentFilename || "";
    if (!restored) {
      title.value = data.documentTitle || "";
      const task = form.querySelector('[name="task_id"]');
      if (task) { task.value = data.documentTask || ""; }
    }
  });

  onOpen("contact-link-modal", function (modal, data, restored) {
    const form = modal.querySelector("form");
    form.setAttribute("action", data.linkUrl);
    modal.querySelector("[data-link-name]").textContent = data.linkName || "";
    if (!restored) {
      form.querySelector('[name="role"]').value = data.linkRole || "";
    }
  });

  ["package-delete-modal", "document-delete-modal", "contact-link-remove-modal"].forEach(function (id) {
    onOpen(id, function (modal, data) {
      modal.querySelector("form").setAttribute("action", data.deleteUrl);
      modal.querySelector("[data-delete-name]").textContent = data.deleteName || "";
    });
  });

  const assign = document.getElementById("shift-assign-modal");
  if (assign) {
    assign.addEventListener("show.bs.modal", function () {
      const body = document.getElementById("shift-assign-body");
      const note = document.createElement("p");
      note.className = "nw-muted mb-0";
      note.textContent = body.dataset.loading || "";
      body.replaceChildren(note);
    });
    // The elements that issue the requests (link, form) are outside or replaced, so the events are read on the document.
    // The forms of the shift could not be loaded: the note replaces "loading"; the text comes translated from the page
    const showLoadError = function (event) {
      const trigger = event.detail.requestConfig.elt;
      const body = document.getElementById("shift-assign-body");
      if (event.detail.requestConfig.verb !== "get" || !trigger.matches('[data-bs-target="#shift-assign-modal"]')) { return; }
      const note = document.createElement("p");
      note.className = "nw-muted mb-0";
      note.setAttribute("role", "alert");
      note.textContent = body.dataset.error || "";
      body.replaceChildren(note);
    };
    document.addEventListener("htmx:responseError", showLoadError);
    document.addEventListener("htmx:sendError", showLoadError);
    // After every swap into the modal the focus goes to the person field, so the keyboard continues where the forms are;
    // after a refusal modal-retry.js moves it to the faulty field
    document.addEventListener("htmx:afterSettle", function () {
      if (document.querySelector('#shift-assign-body [aria-invalid="true"]')) { return; }
      const field = document.querySelector('#shift-assign-body [id^="shift-edit-"] select[name="person_id"]');
      if (field && assign.classList.contains("show")) { field.focus(); }
    });
  }
})();
