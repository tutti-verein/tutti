// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Form of an expense claim (#699, buchhaltung/expense_form.html).
 *
 * Checks the IBAN while the form is still there: a refused form comes back without the receipt, no browser fills a
 * file field again. The server checks the same (`tutti.iban`). Whoever does without the money needs no bank account,
 * so those fields go away then. Without this file everything still works. In its own file because the CSP forbids
 * inline scripts.
 */
(function () {
  "use strict";

  const form = document.querySelector("[data-expense-form]");
  if (!form) { return; }

  const iban = form.querySelector("[data-iban]");
  const donate = form.querySelector("[data-donate]");
  const bank = form.querySelector("[data-bank]");

  /**
   * Checks length, characters and check digits of an IBAN (ISO 7064, mod 97).
   *
   * @param {string} text IBAN as typed, with or without spaces.
   * @returns {boolean} True when it is right.
   */
  function valid(text) {
    const plain = text.replace(/\s/g, "").toUpperCase();
    if (!/^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$/.test(plain)) { return false; }
    let rest = 0;
    for (const char of plain.slice(4) + plain.slice(0, 4)) {
      const value = parseInt(char, 36);
      rest = (rest * (value > 9 ? 100 : 10) + value) % 97;
    }
    return rest === 1;
  }

  /** Tells the browser whether the IBAN can be sent; an empty one can, the server knows whether it has to be there. */
  function check() {
    iban.setCustomValidity(!iban.disabled && iban.value.trim() && !valid(iban.value) ? iban.dataset.invalid : "");
  }

  /** Shows the bank account only while the member wants the money. */
  function toggle() {
    bank.hidden = donate.checked;
    bank.querySelectorAll("input").forEach(function (field) { field.disabled = donate.checked; });
    check();
  }

  iban.addEventListener("input", check);
  donate.addEventListener("change", toggle);
  // The browser restores the box of a page it goes back to
  window.addEventListener("pageshow", toggle);
  toggle();
})();
