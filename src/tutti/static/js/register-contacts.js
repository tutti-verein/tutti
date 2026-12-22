// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Repeatable contact lines of the dialog "Kontakte" on the master sheet of a person (#711).
 *
 * The page renders the existing lines plus one empty one (so the dialog works without this file
 * for at least one new contact). This script adds a line from the <template>, removes a line and
 * moves a line up or down; the order of the lines is the order the server stores. After a refused
 * entry modal-retry.js asks for the lines the user had (`nw:modal-restore`, `detail.entry.values`):
 * the number of lines is set to what was sent before the values go in. In its own file because
 * the CSP forbids inline scripts.
 */
(function () {
  "use strict";

  const modal = document.getElementById("contacts-modal");
  if (!modal) { return; }
  const list = modal.querySelector("[data-contact-rows]");
  const template = modal.querySelector("template[data-contact-template]");
  if (!list || !template) { return; }

  function rows() {
    return Array.prototype.slice.call(list.querySelectorAll("[data-contact-row]"));
  }

  function addRow() {
    const row = template.content.firstElementChild.cloneNode(true);
    list.appendChild(row);
    return row;
  }

  /** Makes sure exactly `count` lines exist (at least one), dropping or adding at the end. */
  function setRows(count) {
    const wanted = Math.max(1, count);
    while (rows().length > wanted) { list.removeChild(rows().pop()); }
    while (rows().length < wanted) { addRow(); }
  }

  modal.addEventListener("click", function (event) {
    const button = event.target.closest("button");
    if (!button) { return; }
    const row = button.closest("[data-contact-row]");
    if (button.hasAttribute("data-contact-add")) {
      const added = addRow();
      const field = added.querySelector("input[name=contact_value]");
      if (field) { field.focus(); }
    } else if (row && button.hasAttribute("data-contact-remove")) {
      row.remove();
      if (rows().length === 0) { addRow(); }
    } else if (row && button.hasAttribute("data-contact-up") && row.previousElementSibling) {
      list.insertBefore(row, row.previousElementSibling);
    } else if (row && button.hasAttribute("data-contact-down") && row.nextElementSibling) {
      list.insertBefore(row.nextElementSibling, row);
    }
  });

  modal.addEventListener("nw:modal-restore", function (event) {
    const values = (event.detail.entry && event.detail.entry.values) || [];
    setRows(values.filter(function (item) { return item.name === "contact_value"; }).length);
  });
})();
