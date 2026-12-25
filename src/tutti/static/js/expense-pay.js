// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Adds up the ticked rows of a payment: expense claims (#699, buchhaltung/expenses.html) and fees (#720,
 * mitglieder/fee_charges.html).
 *
 * The dialog shows how many go into it and what they come to, and its button is off while none is ticked.
 * The server checks it all again. In its own file because the CSP forbids inline scripts.
 */
(function () {
  "use strict";

  const line = document.querySelector("[data-pay-sum]");
  if (!line) { return; }

  const boxes = Array.from(document.querySelectorAll("[data-pay-amount]"));
  const buttons = document.querySelectorAll("[data-pay-submit]");
  const money = new Intl.NumberFormat(document.documentElement.lang || "de", { style: "currency", currency: "EUR" });

  /** Shows number and sum of the ticked claims. */
  function show() {
    const ticked = boxes.filter(function (box) { return box.checked; });
    const cents = ticked.reduce(function (sum, box) { return sum + Math.round(Number(box.dataset.payAmount) * 100); }, 0);
    const text = ticked.length === 0 ? line.dataset.none : ticked.length === 1 ? line.dataset.one : line.dataset.many;
    line.textContent = text.replace("{count}", String(ticked.length)).replace("{sum}", money.format(cents / 100));
    buttons.forEach(function (button) { button.disabled = ticked.length === 0; });
  }

  boxes.forEach(function (box) { box.addEventListener("change", show); });
  // The browser restores the ticks of a page it goes back to
  window.addEventListener("pageshow", show);
  show();
})();
