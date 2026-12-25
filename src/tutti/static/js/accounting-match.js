// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Adds up what is ticked on the page of a transaction of the bank (#696, buchhaltung/bank_transaction.html).
 *
 * Both sides of an assignment have to come to the same amount. The server checks it, this file only shows the sums
 * while ticking and keeps the button off until they are equal. Without it everything still works. In its own file
 * because the CSP forbids inline scripts.
 */
(function () {
  "use strict";

  const form = document.querySelector("[data-match]");
  if (!form) { return; }

  const line = form.querySelector("[data-match-sum]");
  const button = form.querySelector("[data-match-submit]");
  const money = new Intl.NumberFormat(document.documentElement.lang || "de", { style: "currency", currency: "EUR" });

  /** Turns the amount of a data attribute ("-12.50") into whole cents. */
  function cents(text) { return Math.round(Number(text) * 100); }

  /** Writes whole cents as euros. */
  function euros(amount) { return money.format(amount / 100); }

  /** Adds up the ticked boxes that carry an attribute. */
  function ticked(name) {
    return Array.from(form.querySelectorAll(`[data-${name}]:checked`)).reduce(function (sum, box) {
      return sum + cents(box.dataset[name]);
    }, 0);
  }

  /** Shows both sums and whether they are equal. */
  function show() {
    const chosen = form.querySelectorAll("[data-booked]:checked").length;
    const paid = cents(form.dataset.paid) + ticked("more");
    const booked = ticked("booked");
    const even = chosen > 0 && paid === booked;
    const state = even ? line.dataset.even : line.dataset.left.replace("{rest}", euros(paid - booked));
    line.textContent = `${line.dataset.text.replace("{paid}", euros(paid)).replace("{booked}", euros(booked))} · ${state}`;
    button.disabled = !even;
  }

  form.addEventListener("change", show);
  // The browser restores the ticks of a page it goes back to
  window.addEventListener("pageshow", show);
  show();
})();
