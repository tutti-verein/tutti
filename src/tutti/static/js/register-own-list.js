// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * The columns of a list the club makes itself (#1439, own_list_form.html): adds a line from the
 * <template>, removes one and moves one up or down. The order of the lines is the order of the
 * columns. Only an empty column has a heading of its own, so its field is hidden for the others;
 * it stays in the form, because the server reads one heading per line. Without this file the
 * empty line at the end takes one more column with every saving. In its own file because the CSP
 * forbids inline scripts.
 */
(function () {
  "use strict";

  const list = document.querySelector("[data-own-columns]");
  const template = document.querySelector("template[data-own-template]");
  const add = document.querySelector("[data-own-add]");
  if (!list || !template || !add) { return; }

  function sync(row) {
    const label = row.querySelector("[data-own-label]");
    label.hidden = row.querySelector("[data-own-choice]").value !== "blank";
  }

  function addRow() {
    const row = template.content.firstElementChild.cloneNode(true);
    list.appendChild(row);
    sync(row);
    return row;
  }

  add.addEventListener("click", function () {
    addRow().querySelector("[data-own-choice]").focus();
  });

  list.addEventListener("change", function (event) {
    if (event.target.matches("[data-own-choice]")) { sync(event.target.closest("[data-own-column]")); }
  });

  list.addEventListener("click", function (event) {
    const button = event.target.closest("button");
    if (!button) { return; }
    const row = button.closest("[data-own-column]");
    if (button.hasAttribute("data-own-remove")) {
      const next = row.nextElementSibling || row.previousElementSibling;
      row.remove();
      (next ? next.querySelector("[data-own-choice]") : add).focus();
    } else if (button.hasAttribute("data-own-up") && row.previousElementSibling) {
      list.insertBefore(row, row.previousElementSibling);
      button.focus();
    } else if (button.hasAttribute("data-own-down") && row.nextElementSibling) {
      list.insertBefore(row.nextElementSibling, row);
      button.focus();
    }
  });

  Array.prototype.forEach.call(list.children, sync);
})();
