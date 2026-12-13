// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Lines of the recordings dialog of a setlist (#778).
 *
 * The form works without this file: it shows the saved lines and one empty one, and an emptied
 * line is dropped by the server. With it the buttons "Zeile hinzufügen" and "Zeile entfernen" appear
 * (they are `hidden` in the markup) and lines can be added up to `data-max-lines`. When a refused
 * entry reopens the dialog (modal-retry.js, event `nw:modal-restore`) it first creates or removes lines
 * to match what the user had, so every value finds its field. In its own file because the CSP forbids inline
 * scripts.
 */
(function () {
  "use strict";

  /**
   * Wires one recordings form.
   *
   * @param {HTMLFormElement} form Form with `data-recordings-form`.
   * @returns {void}
   */
  function setup(form) {
    const rows = form.querySelector("[data-recording-rows]");
    const template = form.querySelector("template[data-recording-template]");
    const addButton = form.querySelector("[data-recording-add]");
    const limitHint = form.querySelector("[data-recording-limit]");
    const maxLines = parseInt(form.dataset.maxLines, 10) || 10;
    if (!rows || !template || !addButton) { return; }
    // Ids of the lines created here continue after the ones of the server, so labels stay unique
    let counter = rows.querySelectorAll("[data-recording-row]").length;

    function lines() {
      return rows.querySelectorAll("[data-recording-row]");
    }

    /** Shows the add button only while there is room, and the hint once there is none. */
    function refresh() {
      const full = lines().length >= maxLines;
      addButton.hidden = full;
      if (limitHint) { limitHint.hidden = !full; }
    }

    /** Adds an empty line and returns it; `null` at the limit. */
    function addLine() {
      if (lines().length >= maxLines) { return null; }
      const html = template.innerHTML.split("__INDEX__").join("n" + counter);
      counter += 1;
      const holder = document.createElement("div");
      holder.innerHTML = html;
      const line = holder.firstElementChild;
      const remove = line.querySelector("[data-recording-remove]");
      if (remove) { remove.hidden = false; }
      rows.append(line);
      refresh();
      return line;
    }

    Array.prototype.forEach.call(form.querySelectorAll("[data-recording-remove]"), function (button) {
      button.hidden = false;
    });
    addButton.hidden = false;
    refresh();

    addButton.addEventListener("click", function () {
      const line = addLine();
      const field = line ? line.querySelector("input") : null;
      if (field) { field.focus(); }
    });

    form.addEventListener("click", function (event) {
      const button = event.target.closest("[data-recording-remove]");
      if (!button) { return; }
      const line = button.closest("[data-recording-row]");
      if (lines().length <= 1) {
        // The last line stays so there is always one to type in; it is only emptied
        Array.prototype.forEach.call(line.querySelectorAll("input"), function (input) { input.value = ""; });
        line.querySelector("input").focus();
        return;
      }
      const next = line.nextElementSibling || line.previousElementSibling;
      line.remove();
      refresh();
      const field = next ? next.querySelector("input") : addButton;
      if (field) { field.focus(); }
    });

    // A refused entry comes back: as many lines as the user had, before the values go in
    const modal = form.closest(".modal");
    if (modal) {
      modal.addEventListener("nw:modal-restore", function (event) {
        const values = (event.detail.entry && event.detail.entry.values) || [];
        const wanted = values.filter(function (item) { return item.name === "url"; }).length;
        const target = Math.max(1, Math.min(wanted, maxLines));
        while (lines().length < target) { addLine(); }
        // Lines removed before the submit must not come back: drop the surplus (one always stays)
        while (lines().length > target) { lines()[lines().length - 1].remove(); }
        refresh();
      });
    }
  }

  // The script is loaded with `defer`: the page is parsed, and this runs before DOMContentLoaded,
  // i.e. before modal-retry.js reopens the dialog and needs the listener of `nw:modal-restore`
  Array.prototype.forEach.call(document.querySelectorAll("[data-recordings-form]"), setup);
})();
