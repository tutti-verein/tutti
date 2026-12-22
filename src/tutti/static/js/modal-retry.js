// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Opens a modal form again after the server refused it (#790).
 *
 * A form in a modal is a plain POST. When the server refuses the entry it answers with a redirect
 * and a red toast the route marked as a refusal (`data-nw-refused`, see `tutti.flash`) or with an
 * error page (400, 409, 422). Without this file the modal is closed then and everything the user
 * typed is gone. With it:
 *
 * 1. On submit the values of the form are kept in `sessionStorage` (this tab only, gone with the
 *    tab), together with the id of the modal, the page and the `data-*` of the button that opened
 *    the modal. Passwords, files and CSRF tokens are never kept. The values do not pass through
 *    the server: the session cookie holds only a few kilobytes, and a description is longer.
 *    An entry nobody picked up (the submit led to a download) is dropped after MAX_AGE_MS.
 * 2. The next page load takes the entry out in any case, so it is used once. If the page shows a
 *    refusal toast and has the modal, the modal opens again with the values, and each message stands
 *    at its field (`data-field` of the toast, `is-invalid` and `invalid-feedback`) or, without a
 *    field, in an alert at the top of the modal. The first faulty field gets the focus. Without the
 *    modal the toasts stay as they are. What was added to the dialog is removed when it closes.
 * 3. An error page (`data-nw-form-error`) leads back to the page of the form first, with the message
 *    in the entry, so the user sees the form and not the error page. If that page has no such modal
 *    the message appears as a toast.
 *
 * A successful entry shows no refusal toast, so nothing is restored. The modal must be on the page
 * the user comes back to (same path and query), else the entry is dropped. Modules adapt a dialog
 * that a script fills per row on the event `nw:modal-restored` (on the modal; `detail.trigger` holds
 * the `data-*` of the button that opened it, `detail.entry` the entry): it must set the mode but not
 * overwrite the restored values. A dialog with lines the user added itself (the same field names
 * repeated, each kept with its slot) creates the missing lines on `nw:modal-restore`, before the values
 * go in. A refusal can name one of repeated fields as `name#index` (counted from 0). A form can
 * opt out with `data-nw-no-retry`. In its own file because
 * the CSP forbids inline scripts.
 */
(function () {
  "use strict";

  const KEY = "nw-modal-retry";
  // An entry older than this belongs to a submit that never came back (closed tab, download)
  const MAX_AGE_MS = 120000;
  // sessionStorage holds some megabytes; more than this is a pasted book, not a form
  const MAX_CHARS = 200000;
  // Fields that are never kept: secrets and what the server hands out per page
  const SECRET_NAME = /passw|secret|token|csrf|pin$/i;
  // data-* of the button that opened each modal, by modal element (the modals reopen it per row)
  const triggers = new Map();
  const SKIPPED_TYPES = ["password", "file", "submit", "button", "reset", "image"];

  function page() {
    return window.location.pathname + window.location.search;
  }

  /** True for a path or URL of this site only (no other origin, no javascript: URL). */
  function sameOrigin(target) {
    if (typeof target !== "string" || target === "") { return false; }
    try {
      return new URL(target, window.location.origin).origin === window.location.origin;
    } catch (error) {
      return false;
    }
  }

  function readEntry() {
    try {
      const raw = window.sessionStorage.getItem(KEY);
      return raw ? JSON.parse(raw) : null;
    } catch (error) {
      return null;
    }
  }

  function writeEntry(entry) {
    try {
      window.sessionStorage.setItem(KEY, JSON.stringify(entry));
    } catch (error) {
      // Storage blocked or full: the modal just stays closed, as before
    }
  }

  /** Drops the entry of this submit if the page is still here after MAX_AGE_MS (a download). */
  function expireLater(at) {
    window.setTimeout(function () {
      const entry = readEntry();
      if (entry && entry.at === at) { clearEntry(); }
    }, MAX_AGE_MS);
  }

  function clearEntry() {
    try {
      window.sessionStorage.removeItem(KEY);
    } catch (error) {
      // Nothing was kept
    }
  }

  /** True for a control that holds one text value (not a check, radio or multiple choice). */
  function isTextual(control) {
    return control.type !== "checkbox" && control.type !== "radio" && control.type !== "select-multiple";
  }

  /** The controls of a name that hold one text value, in form order (the same for collect and fill). */
  function textualControls(form, name) {
    return Array.prototype.filter.call(form.elements, function (control) {
      return control.name === name && isTextual(control);
    });
  }

  /** Reads what the user entered: one item per named control, in form order. */
  function collect(form) {
    const values = [];
    let size = 0;
    Array.prototype.forEach.call(form.elements, function (control) {
      if (!control.name || control.disabled || SECRET_NAME.test(control.name)) { return; }
      if (SKIPPED_TYPES.indexOf(control.type) !== -1) { return; }
      let item;
      if (control.type === "checkbox" || control.type === "radio") {
        item = { name: control.name, value: control.value, checked: control.checked };
      } else if (control.type === "select-multiple") {
        item = {
          name: control.name,
          selected: Array.prototype.filter.call(control.options, function (option) {
            return option.selected;
          }).map(function (option) { return option.value; }),
        };
      } else {
        item = { name: control.name, value: control.value };
        // Only a name that repeats (the lines of a list) remembers which of its fields this was;
        // a single field is restored exactly as before. Counted over all fields of the name,
        // also the ones skipped above, so fill() finds the same field again.
        const same = textualControls(form, control.name);
        if (same.length > 1) { item.slot = same.indexOf(control); }
      }
      size += JSON.stringify(item).length;
      if (size <= MAX_CHARS) { values.push(item); }
    });
    return values;
  }

  document.addEventListener("show.bs.modal", function (event) {
    if (event.relatedTarget && event.relatedTarget.dataset) {
      triggers.set(event.target, Object.assign({}, event.relatedTarget.dataset));
    }
  });

  document.addEventListener("submit", function (event) {
    const form = event.target;
    // After confirm.js: a form the user declined to send is not kept
    if (event.defaultPrevented || !form.matches || !form.matches("form")) { return; }
    const modal = form.closest(".modal");
    if (!modal || !modal.id || form.method.toLowerCase() !== "post" || "nwNoRetry" in form.dataset) {
      clearEntry();
      return;
    }
    const formaction = event.submitter ? event.submitter.getAttribute("formaction") : null;
    // A button that sends the form elsewhere (formaction) must stay on this site as well
    if (!sameOrigin(form.getAttribute("action") || page()) || (formaction && !sameOrigin(formaction))) {
      clearEntry();
      return;
    }
    const title = modal.querySelector(".modal-title");
    const at = Date.now();
    writeEntry({
      modal: modal.id,
      page: page(),
      action: form.getAttribute("action"),
      title: title ? title.textContent : null,
      trigger: triggers.get(modal) || {},
      values: collect(form),
      at: at,
    });
    expireLater(at);
  });

  /**
   * Puts the kept values back into the form of the modal.
   *
   * A name that repeats (the lines of a list) was kept with the `slot` of its field: the value goes
   * into exactly that field of the name, however many other fields the form has. Everything else
   * (single fields, checkboxes and radios by their value) works as before.
   */
  function fill(form, values) {
    values.forEach(function (item) {
      const controls = Array.prototype.filter.call(form.elements, function (control) {
        return control.name === item.name;
      });
      const textual = textualControls(form, item.name);
      controls.forEach(function (control) {
        if (control.type === "checkbox" || control.type === "radio") {
          if (control.value === item.value) { control.checked = item.checked; }
        } else if (control.type === "select-multiple") {
          Array.prototype.forEach.call(control.options, function (option) {
            option.selected = (item.selected || []).indexOf(option.value) !== -1;
          });
        } else if (control.type !== "file" && control.type !== "password") {
          if (item.slot === undefined || textual[item.slot] === control) { control.value = item.value; }
        }
      });
    });
  }

  /**
   * Finds the control a refusal names: `name` is the first field of that name, `name#2` the third
   * (counted from 0), for lists whose lines repeat the same names. Hidden fields never count.
   */
  function findControl(form, field) {
    if (!field) { return null; }
    const parts = field.split("#");
    const index = parts.length > 1 ? parseInt(parts[1], 10) : 0;
    const matches = Array.prototype.filter.call(form.elements, function (item) {
      return item.name === parts[0] && item.type !== "hidden";
    });
    return matches[index] || null;
  }

  /**
   * Marks a field and puts the message below it (below its input group or check, if it has one).
   * Returns the function that takes everything this added away again.
   */
  function markField(control, message, index) {
    const anchor = control.closest(".input-group, .form-check") || control;
    const note = document.createElement("div");
    note.className = "invalid-feedback d-block";
    note.id = "nw-retry-" + index;
    note.textContent = message;
    anchor.insertAdjacentElement("afterend", note);
    const described = control.getAttribute("aria-describedby");
    control.classList.add("is-invalid");
    control.setAttribute("aria-invalid", "true");
    control.setAttribute("aria-describedby", described ? described + " " + note.id : note.id);
    const undo = function () {
      control.classList.remove("is-invalid");
      control.removeAttribute("aria-invalid");
      const rest = (control.getAttribute("aria-describedby") || "").split(/\s+/).filter(function (id) {
        return id && id !== note.id;
      });
      if (rest.length > 0) {
        control.setAttribute("aria-describedby", rest.join(" "));
      } else {
        control.removeAttribute("aria-describedby");
      }
      note.remove();
      control.removeEventListener("input", undo);
      control.removeEventListener("change", undo);
    };
    control.addEventListener("input", undo);
    control.addEventListener("change", undo);
    return undo;
  }

  /** A message without a field (or with one the form does not have) goes on top of the dialog. */
  function showAlert(modal, message) {
    const box = document.createElement("div");
    box.className = "alert alert-danger";
    box.setAttribute("role", "alert");
    box.textContent = message;
    const body = modal.querySelector(".modal-body") || modal.querySelector("form");
    body.insertBefore(box, body.firstChild);
    return function () { box.remove(); };
  }

  /** The refusals the page shows: red toasts the route marked with `data-nw-refused`. */
  function refusalToasts() {
    return Array.prototype.slice.call(
      document.querySelectorAll(".nw-toasts .nw-toast-danger[data-nw-refused]")
    );
  }

  function readToast(toast) {
    const text = toast.querySelector(".nw-toast-body span");
    return { message: text ? text.textContent : "", field: toast.dataset.field || "" };
  }

  /** Shows a message as a red toast, built like `layout/_toasts.html` (text only, no markup). */
  function showToast(message) {
    const region = document.querySelector(".nw-toasts");
    if (!region || !message) { return; }
    const toast = document.createElement("div");
    toast.className = "toast show nw-toast nw-toast-danger";
    toast.setAttribute("role", "alert");
    toast.setAttribute("aria-atomic", "true");
    toast.setAttribute("data-bs-autohide", "false");
    const body = document.createElement("div");
    body.className = "nw-toast-body";
    const icon = document.createElement("i");
    icon.className = "bi bi-x-octagon";
    icon.setAttribute("aria-hidden", "true");
    const text = document.createElement("span");
    text.textContent = message;
    const close = document.createElement("button");
    close.type = "button";
    close.className = "btn-close";
    close.setAttribute("data-bs-dismiss", "toast");
    close.setAttribute("aria-label", region.dataset.closeLabel || "");
    body.append(icon, text, close);
    toast.append(body);
    region.append(toast);
    window.bootstrap.Toast.getOrCreateInstance(toast).show();
  }

  /** The form of the dialog that was sent: the one with that action, else the first (dialogs with one form). */
  function formOf(modal, action) {
    const forms = Array.prototype.slice.call(modal.querySelectorAll("form"));
    return forms.find(function (form) { return form.getAttribute("action") === action; }) || forms[0] || null;
  }

  function restore(modal, form, entry, errors) {
    // The action may have been set by the script of the page (one dialog for many rows)
    if (sameOrigin(entry.action)) { form.setAttribute("action", entry.action); }
    const title = modal.querySelector(".modal-title");
    if (title && entry.title) { title.textContent = entry.title; }
    // A module whose dialog has lines the user added can create them first (`detail.entry`)
    modal.dispatchEvent(new CustomEvent("nw:modal-restore", { detail: { entry: entry } }));
    fill(form, entry.values || []);
    const undos = [];
    let first = null;
    errors.forEach(function (error, index) {
      const control = findControl(form, error.field);
      if (control) {
        undos.push(markField(control, error.message, index));
        first = first || control;
      } else {
        undos.push(showAlert(modal, error.message));
      }
    });
    // What was added is not an error of the next entry: take it away when the dialog closes
    modal.addEventListener("hidden.bs.modal", function () {
      undos.forEach(function (undo) { undo(); });
    }, { once: true });
    // The dialog the user opened it with, for the next failed submit and for the module
    const trigger = entry.trigger || {};
    triggers.set(modal, trigger);
    modal.dispatchEvent(new CustomEvent("nw:modal-restored", { detail: { entry: entry, trigger: trigger } }));
    // After confirm.js, which focuses [autofocus] on the same event
    document.addEventListener("shown.bs.modal", function (event) {
      if (event.target === modal && first) { first.focus(); }
    }, { once: true });
    window.bootstrap.Modal.getOrCreateInstance(modal).show();
  }

  document.addEventListener("DOMContentLoaded", function () {
    const entry = readEntry();
    clearEntry();
    if (!entry || Date.now() - entry.at > MAX_AGE_MS) { return; }
    const errorPage = document.querySelector("[data-nw-form-error]");
    if (errorPage) {
      // Back to the form with the message; once, so a page that fails again does not loop
      if (entry.errors || !sameOrigin(entry.page)) { return; }
      entry.errors = [{
        message: errorPage.dataset.nwFormError,
        field: errorPage.dataset.field || "",
      }];
      writeEntry(entry);
      window.location.replace(entry.page);
      return;
    }
    if (entry.page !== page()) { return; }
    const toasts = entry.errors ? [] : refusalToasts();
    const errors = entry.errors || toasts.map(readToast);
    if (errors.length === 0) { return; }
    const modal = document.getElementById(entry.modal);
    const form = modal ? formOf(modal, entry.action) : null;
    if (!form) {
      // No dialog to show it in: the message must not get lost on the way back from the error page
      if (entry.errors) { entry.errors.forEach(function (error) { showToast(error.message); }); }
      return;
    }
    // The dialog says it better (at the field); the toasts go only now that it is there
    toasts.forEach(function (toast) { toast.remove(); });
    restore(modal, form, entry, errors);
  });
})();
