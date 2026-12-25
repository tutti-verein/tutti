// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Adds up while one types at a cash register (#698).
 *
 * - `form[data-cash-count]` (counting): each `[data-cash-value]` holds how many of a note or coin there are, its value
 *   in cents is in the attribute. The sum of each stands next to it, the sum of all in the bar `[data-cash-total-bar]`.
 * - `form[data-cash-split]` (splitting the income): `data-cash-split` is the income in cents. `[data-cash-rest]` says
 *   what is left to split; the button `[data-cash-fill]` of a line puts the rest into it.
 *
 * It only shows figures, the server adds up again. In its own file because the CSP forbids inline scripts.
 */
(function () {
  "use strict";

  const language = document.documentElement.lang || "de";
  const euros = new Intl.NumberFormat(language, { style: "currency", currency: "EUR" });

  /** Writes cents as euros. */
  function money(cents) {
    return euros.format(cents / 100);
  }

  /** Reads an amount as typed ("1.234,50", "12.5") in cents, null when it is none. */
  function readCents(text) {
    let value = text.replace(/[€\s]/g, "");
    if (!value) { return 0; }
    if (value.includes(",")) { value = value.replace(/\./g, "").replace(",", "."); }
    return /^\d+(\.\d{1,2})?$/.test(value) ? Math.round(Number(value) * 100) : null;
  }

  document.querySelectorAll("form[data-cash-count]").forEach(function (form) {
    const fields = Array.from(form.querySelectorAll("[data-cash-value]"));
    const bar = form.querySelector("[data-cash-total-bar]");
    const total = form.querySelector("[data-cash-total]");

    /** Shows the sums; what is no whole number counts as nothing, the server points it out. */
    function show() {
      let sum = 0;
      fields.forEach(function (field) {
        const number = /^\d+$/.test(field.value.trim()) ? Number(field.value) : 0;
        const part = number * Number(field.dataset.cashValue);
        sum += part;
        field.parentElement.querySelector("[data-cash-part]").textContent = part ? money(part) : "";
      });
      total.textContent = money(sum);
    }

    bar.hidden = false;
    form.addEventListener("input", show);
    show();
  });

  document.querySelectorAll("form[data-cash-split]").forEach(function (form) {
    const income = Number(form.dataset.cashSplit);
    const shares = Array.from(form.querySelectorAll('input[name="share"]'));
    const rest = form.querySelector("[data-cash-rest]");

    /** Adds up the shares without one field, null when one cannot be read. */
    function sumWithout(skipped) {
      return shares.reduce(function (sum, field) {
        const cents = field === skipped ? 0 : readCents(field.value);
        return sum === null || cents === null ? null : sum + cents;
      }, 0);
    }

    /** Says what is left or too much. */
    function show() {
      const sum = sumWithout(null);
      rest.textContent = sum === null ? "" : money(income - sum);
      rest.classList.toggle("text-danger", sum !== income);
    }

    form.querySelectorAll("[data-cash-fill]").forEach(function (button) {
      button.hidden = false;
      button.addEventListener("click", function () {
        const field = document.getElementById(button.dataset.cashFill);
        const others = sumWithout(field);
        if (others === null) { return; }
        field.value = (Math.max(0, income - others) / 100).toFixed(2).replace(".", ",");
        field.dispatchEvent(new Event("input", { bubbles: true }));
        field.focus();
      });
    });
    form.querySelector("[data-cash-rest-row]").hidden = false;
    form.addEventListener("input", show);
    show();
  });
})();
