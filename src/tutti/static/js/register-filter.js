// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * The list filter by a custom field (#716): one select chooses the field, and the page holds one
 * value control per field (text, number, date, yes/no or the options of a choice), all named
 * `field_value`. Only the control of the chosen field is shown and sent; the others stay disabled
 * so the form submits exactly one value. Without a chosen field a disabled text box stands in. In
 * its own file because the CSP forbids inline scripts.
 */
(function () {
  "use strict";

  const select = document.querySelector("select[data-field-filter]");
  if (!select) { return; }
  const controls = Array.prototype.slice.call(document.querySelectorAll("[data-field-value]"));

  function sync() {
    controls.forEach(function (control) {
      const active = control.getAttribute("data-field-value") === select.value;
      control.hidden = !active;
      control.disabled = !active || select.value === "";
    });
  }

  select.addEventListener("change", sync);
  sync();
})();
