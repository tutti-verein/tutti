// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Shows the user what the server refused: opens a modal form again (#790), marks the field and
 * moves the focus there, in modals and in forms on a page of their own (#1264).
 *
 * A form in a modal is a plain POST. When the server refuses the entry it answers with a redirect
 * and a red toast the route marked as a refusal (`data-nw-refused`, see `tutti.flash`) or with an
 * error page (400, 409, 422). Without this file the modal is closed then and everything the user
 * typed is gone. With it:
 *
 * 1. On submit the values of the form are kept in `sessionStorage` (this tab only, gone with the
 *    tab), together with the id of the modal, the page and the `data-*` of the button that opened
 *    the modal. Passwords, files and CSRF tokens are never kept, only which fields had a file. The values do not pass through
 *    the server: the session cookie holds only a few kilobytes, and a description is longer.
 *    An entry nobody picked up (the submit led to a download) is dropped after MAX_AGE_MS.
 * 2. The next page load takes the entry out in any case, so it is used once. If the page shows a
 *    refusal toast and has the modal, the modal opens again with the values, and each message stands
 *    at its field (`data-field` of the toast, `is-invalid` and `invalid-feedback`) or, without a
 *    field, in an alert at the top of the modal. The first faulty field gets the focus. Without the
 *    modal the toasts stay as they are. A field whose file is gone says that it has to be chosen again
 *    (`data-nw-file-again` of the body, #1324), unless the server stores each file on its own and names the
 *    refused ones (`data-nw-files-kept`). What was added to the dialog is removed when it closes.
 * 3. An error page (`data-nw-form-error`) leads back to the page of the form first, with the message
 *    in the entry, so the user sees the form and not the error page. If that page has no such modal
 *    the message appears as a toast (`nwShowError` of `toasts.js`).
 *
 * A form outside of a modal is refused in one of two ways:
 *
 * - The server renders the page with the form again and marks the field (`_field_error.html`). Each message
 *   stands at its field and in an alert on top (`data-nw-refusal`, the id of the message at the field). An
 *   alert whose message the reader sees at a marked field goes, so only messages without one stay on top, and
 *   the first faulty field gets the focus. The same for a part of a page htmx swaps in. Such a form carries
 *   `data-nw-no-retry`: the server has the values, nothing is kept in the browser.
 * - It redirects with a refusal toast or answers with an error page, like for a modal. When the message names
 *   a field and the page the user comes back to has it, the values go back into the form and the message to
 *   the field. Otherwise nothing changes: the toast or the error page stays. Such a form with bank data
 *   in it keeps no value, only its message finds the field. Nothing at all is kept on a page that answers a POST
 *   (`data-nw-posted`): its address may show something else or nothing, so there is no way back to it.
 *
 * A successful entry shows no refusal toast, so nothing is restored. The modal must be on the page
 * the user comes back to (same path and query), else the entry is dropped. Modules adapt a dialog
 * that a script fills per row on the event `nw:modal-restored` (on the modal; `detail.trigger` holds
 * the `data-*` of the button that opened it, `detail.entry` the entry): it must set the mode but not
 * overwrite the restored values. A dialog with lines the user added itself (the same field names
 * repeated, each kept with its slot) creates the missing lines on `nw:modal-restore`, before the values
 * go in. A refusal can name one of repeated fields as `name#index` (counted from 0). A refusal that
 * names the hidden field `version` tells of another save in between (#1300): a form with
 * `data-nw-renew-version` then takes the version of the fresh page, so sending it again replaces that
 * save, which its message has to say. Without the attribute and after any other refusal the version
 * comes back like every value, or a save in between would go unnoticed. A form can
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
  // A form with more fields outside of a modal is a list (the review of an import), its values are not kept
  const MAX_PAGE_FIELDS = 500;
  // Fields that are never kept: secrets and what the server hands out per page
  const SECRET_NAME = /passw|secret|token|csrf|pin$/i;
  // Bank data, never kept from a form on a page of its own. An empty IBAN often means "as stored", so a form that
  // comes back without it alone would drop the new one in silence: such a form keeps nothing. A dialog keeps them
  const BANK_NAME = /^(iban|bic)$|(^|_)holder/i;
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

  /** True when a form holds the number or the holder of a bank account. */
  function hasBankData(form) {
    return Array.prototype.some.call(form.elements, function (control) {
      return BANK_NAME.test(control.name) && control.value !== "";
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

  /** The names of the file fields the user chose something in: a script cannot put a file back (#1324). */
  function chosenFiles(form) {
    return Array.prototype.filter.call(form.elements, function (control) {
      return control.type === "file" && control.name && !control.disabled && control.files.length > 0;
    }).map(function (control) { return control.name; });
  }

  /** The forms of the page outside of modals that go to this address, in their order. */
  function pageForms(action) {
    return Array.prototype.filter.call(document.forms, function (form) {
      return !form.closest(".modal") && form.getAttribute("action") === action;
    });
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
    if ((modal && !modal.id) || form.method.toLowerCase() !== "post" || "nwNoRetry" in form.dataset) {
      clearEntry();
      return;
    }
    // Outside of a modal the page must be one the user can come back to
    if (!modal && (form.elements.length > MAX_PAGE_FIELDS || "nwPosted" in document.body.dataset)) {
      clearEntry();
      return;
    }
    const formaction = event.submitter ? event.submitter.getAttribute("formaction") : null;
    // A button that sends the form elsewhere (formaction) must stay on this site as well
    if (!sameOrigin(form.getAttribute("action") || page()) || (formaction && !sameOrigin(formaction))) {
      clearEntry();
      return;
    }
    const title = modal ? modal.querySelector(".modal-title") : null;
    const at = Date.now();
    writeEntry({
      modal: modal ? modal.id : null,
      page: page(),
      action: form.getAttribute("action"),
      title: title ? title.textContent : null,
      place: modal ? 0 : pageForms(form.getAttribute("action")).indexOf(form),
      trigger: triggers.get(modal) || {},
      values: !modal && hasBankData(form) ? [] : collect(form),
      files: chosenFiles(form),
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

  /** Puts the kept values back, but not the version when the form takes the one of the fresh page (#1300). */
  function fillAgain(form, entry, errors) {
    const outdated = form.hasAttribute("data-nw-renew-version")
      && errors.some(function (error) { return error.field === "version"; });
    fill(form, (entry.values || []).filter(function (item) {
      return !outdated || item.name !== "version";
    }));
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

  /** True when the reader sees the element or could: only a closed `<details>` may hide it, it is opened. */
  function reveal(element) {
    for (let box = element.closest("details:not([open])"); box; box = box.parentElement.closest("details:not([open])")) {
      box.open = true;
    }
    return element.getClientRects().length > 0;
  }

  /** Moves the focus to a faulty field, with room for its label above and its message below it. */
  function focusField(control) {
    control.focus({ preventScroll: true });
    control.scrollIntoView({ block: "center" });
  }

  /** Has a note read out with its field. Returns the function that takes the note away again. */
  function describe(control, note) {
    const described = control.getAttribute("aria-describedby");
    control.setAttribute("aria-describedby", described ? described + " " + note.id : note.id);
    return function () {
      const rest = (control.getAttribute("aria-describedby") || "").split(/\s+/).filter(function (id) {
        return id && id !== note.id;
      });
      if (rest.length > 0) {
        control.setAttribute("aria-describedby", rest.join(" "));
      } else {
        control.removeAttribute("aria-describedby");
      }
      note.remove();
    };
  }

  /**
   * Marks a field and puts the message below it (below the group it belongs to, if it has one).
   * Returns the function that takes everything this added away again.
   */
  function markField(control, message, index) {
    const anchor = control.closest(".input-group, .form-check, .btn-group, .nw-tag-add") || control;
    const note = document.createElement("div");
    note.className = "invalid-feedback d-block";
    note.id = "nw-retry-" + index;
    note.textContent = message;
    anchor.insertAdjacentElement("afterend", note);
    control.classList.add("is-invalid");
    control.setAttribute("aria-invalid", "true");
    const undescribe = describe(control, note);
    const undo = function () {
      control.classList.remove("is-invalid");
      control.removeAttribute("aria-invalid");
      undescribe();
      control.removeEventListener("input", undo);
      control.removeEventListener("change", undo);
    };
    control.addEventListener("input", undo);
    control.addEventListener("change", undo);
    return undo;
  }

  /**
   * Says at each file field that lost its file that it has to be chosen again, until something is chosen.
   * A field that is refused itself has its message already. Returns the function that takes the notes away.
   */
  function noteFiles(form, entry, errors) {
    const undos = [];
    if (form.hasAttribute("data-nw-files-kept")) { return function () {}; }
    (entry.files || []).forEach(function (name, index) {
      const control = findControl(form, name);
      if (!control || errors.some(function (error) { return error.field === name; })) { return; }
      const note = document.createElement("div");
      note.className = "alert alert-warning mt-2 mb-0";
      note.setAttribute("role", "status");
      note.id = "nw-file-again-" + index;
      note.textContent = document.body.dataset.nwFileAgain;
      control.insertAdjacentElement("afterend", note);
      const undo = describe(control, note);
      control.addEventListener("change", undo, { once: true });
      undos.push(undo);
    });
    return function () { undos.forEach(function (undo) { undo(); }); };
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
    fillAgain(form, entry, errors);
    const undos = [noteFiles(form, entry, errors)];
    const marked = [];
    errors.forEach(function (error, index) {
      const control = findControl(form, error.field);
      if (control) {
        const undo = markField(control, error.message, index);
        undos.push(undo);
        marked.push({ control: control, message: error.message, undo: undo });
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
    // After confirm.js, which focuses [autofocus] on the same event. Only now it shows whether the dialog
    // hides a field (another choice needs it): its message goes on top then
    document.addEventListener("shown.bs.modal", function (event) {
      if (event.target !== modal) { return; }
      const seen = marked.filter(function (item) {
        if (reveal(item.control)) { return true; }
        item.undo();
        undos.push(showAlert(modal, item.message));
        return false;
      });
      if (seen.length > 0) { focusField(seen[0].control); }
    }, { once: true });
    window.bootstrap.Modal.getOrCreateInstance(modal).show();
  }

  /**
   * Puts the values back into a form outside of a modal and each message to its field.
   * Returns the errors that found no field the reader can see. With none found the form stays as it is, only
   * after an error page the values go back all the same: the user was taken away from it.
   */
  function restorePage(form, entry, errors) {
    const found = errors.map(function (error) { return findControl(form, error.field); });
    const seen = found.some(function (control) { return control && reveal(control); });
    if (!seen && !entry.errors) { return errors; }
    fillAgain(form, entry, errors);
    // The page was left with changes nobody saved: whoever leaves it is asked again (confirm.js)
    form.dispatchEvent(new Event("input", { bubbles: true }));
    noteFiles(form, entry, errors);
    const left = [];
    let first = null;
    errors.forEach(function (error, index) {
      const control = found[index];
      if (!control || !reveal(control)) {
        left.push(error);
        return;
      }
      markField(control, error.message, index);
      first = first || control;
    });
    if (first) { focusField(first); }
    return left;
  }

  /**
   * Tidies up a form the server rendered with its refusals (`_field_error.html`): takes away what stands on
   * top although the reader sees it at its field, and moves the focus to the first faulty field, without one
   * to the message on top. A message no marked field refers to stays on top: the focus could not lead to it.
   */
  function showRefusals(root) {
    root.querySelectorAll("[data-nw-refusal]").forEach(function (alert) {
      const note = document.getElementById(alert.dataset.nwRefusal);
      const marked = note && document.querySelector(
        '[aria-invalid="true"][aria-describedby~="' + CSS.escape(note.id) + '"]'
      );
      if (marked && reveal(note)) { alert.remove(); }
    });
    const first = Array.prototype.find.call(root.querySelectorAll('[aria-invalid="true"]'), reveal);
    const alert = root.querySelector("[data-nw-refusal]");
    if (first || alert) { focusField(first || alert); }
  }

  // Once for the page: a part htmx swaps in brings no listeners along and leaves none behind
  document.addEventListener("htmx:afterSettle", function (event) {
    if (event.target instanceof Element) { showRefusals(event.target); }
  });

  document.addEventListener("DOMContentLoaded", function () {
    showRefusals(document);
    const entry = readEntry();
    clearEntry();
    if (!entry || Date.now() - entry.at > MAX_AGE_MS) { return; }
    const errorPage = document.querySelector("[data-nw-form-error]");
    if (errorPage) {
      // Back to the form with the message; once, so a page that fails again does not loop
      if (entry.errors || !sameOrigin(entry.page)) { return; }
      // Without a field the page of the form has nothing to add to the error page
      if (!entry.modal && !errorPage.dataset.field) { return; }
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
    if (!entry.modal) {
      const pageForm = pageForms(entry.action)[entry.place];
      const left = pageForm ? restorePage(pageForm, entry, errors) : errors;
      errors.forEach(function (error, index) {
        if (left.indexOf(error) === -1) {
          if (toasts[index]) { toasts[index].remove(); }
        } else if (entry.errors) {
          window.nwShowError(error.message);
        }
      });
      return;
    }
    const modal = document.getElementById(entry.modal);
    const form = modal ? formOf(modal, entry.action) : null;
    if (!form) {
      // No dialog to show it in: the message must not get lost on the way back from the error page
      if (entry.errors) { entry.errors.forEach(function (error) { window.nwShowError(error.message); }); }
      return;
    }
    // The dialog says it better (at the field); the toasts go only now that it is there
    toasts.forEach(function (toast) { toast.remove(); });
    restore(modal, form, entry, errors);
  });
})();
