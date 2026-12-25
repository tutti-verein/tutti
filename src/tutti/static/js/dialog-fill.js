// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * One dialog for many rows (#693): the button of a row carries what its dialog shows.
 *
 * A page with a long list (70 ledger accounts) would need a dialog per row. Instead the modal is
 * marked with `data-nw-fill` and the button that opens it brings, as `data-*`:
 *
 * - `data-action`: action of the form,
 * - `data-heading`: title of the dialog, also the one after which a dialog for "new" and "edit" is told apart,
 * - `data-values`: JSON of the fields by name; a boolean sets a checkbox,
 * - `data-texts`: JSON of texts for the elements `[data-text="<name>"]`,
 * - `data-parts`: names of the parts `[data-part="<name>"]` to show, separated by spaces; fields in a hidden part
 *   are disabled, so they are neither sent nor checked,
 * - `data-locked`: names of the fields that are shown but cannot be changed; they are sent all the same.
 *
 * A dialog the server refused opens again with the typed values (modal-retry.js); then only what the button decides
 * besides the values is set again. In its own file because the CSP forbids inline scripts.
 */
(function () {
  "use strict";

  /** Reads JSON of a data attribute, an empty object without one. */
  function readJson(text) {
    return text ? JSON.parse(text) : {};
  }

  /** Splits a list of names. */
  function names(text) {
    return (text || "").split(" ").filter(Boolean);
  }

  /** Sets the dialog; `restored` keeps the values the user had typed. */
  function fill(modal, data, restored) {
    const form = modal.querySelector("form");
    if (!restored) {
      form.reset();
      form.setAttribute("action", data.action || "");
    }
    if (data.heading) { modal.querySelector(".modal-title").textContent = data.heading; }
    const parts = names(data.parts);
    modal.querySelectorAll("[data-part]").forEach(function (part) {
      const shown = parts.includes(part.dataset.part);
      part.hidden = !shown;
      part.querySelectorAll("input, select, textarea, button").forEach(function (control) {
        control.disabled = !shown;
      });
    });
    const texts = readJson(data.texts);
    modal.querySelectorAll("[data-text]").forEach(function (element) {
      element.textContent = texts[element.dataset.text] || "";
    });
    if (!restored) {
      Object.entries(readJson(data.values)).forEach(function (entry) {
        const control = form.elements.namedItem(entry[0]);
        if (!control) { return; }
        if (typeof entry[1] === "boolean") {
          control.checked = entry[1];
        } else {
          control.value = entry[1];
        }
      });
    }
    const locked = names(data.locked);
    form.querySelectorAll("input:not([type=hidden]), select").forEach(function (control) {
      const fixed = locked.includes(control.name);
      if (control.tagName === "SELECT") {
        // A select knows no readonly: the other choices are closed instead
        Array.from(control.options).forEach(function (option) {
          option.disabled = fixed && !option.selected;
        });
      } else {
        control.readOnly = fixed;
      }
    });
  }

  document.addEventListener("show.bs.modal", function (event) {
    if (event.target.matches("[data-nw-fill]") && event.relatedTarget) {
      fill(event.target, event.relatedTarget.dataset, false);
    }
  });
  document.addEventListener("nw:modal-restored", function (event) {
    if (event.target.matches("[data-nw-fill]")) {
      fill(event.target, event.detail.trigger || {}, true);
    }
  }, true);
})();
