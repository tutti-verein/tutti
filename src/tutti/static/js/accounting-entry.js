// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Form of an entry of the books (#694, buchhaltung/entry_form.html) and of a recurring entry (#1004,
 * buchhaltung/recurring_form.html), which has neither receipts nor days of the document and the service.
 *
 * The parts of the form depend on each other: a transfer has a second money account and no lines, an entry can be
 * split into lines, and the tax key and the sphere of a line follow from its ledger account and the VAT status of
 * the day. The rules stay on the server (`tax.py`): the form carries them as look-up tables in `data-accounting`
 * (`entry_form._script_data`), this file only looks them up and shows net and tax the way the server will compute
 * them. Without it the form still works with one line, the server applies the same defaults.
 *
 * All listeners sit on the form, so lines that come and go need none of their own. In its own file because the CSP
 * forbids inline scripts.
 */
(function () {
  "use strict";

  const form = document.querySelector("[data-entry-form]");
  if (!form) { return; }

  const data = JSON.parse(form.dataset.accounting);
  const lineBox = form.querySelector("[data-lines]");
  const template = form.querySelector("[data-line-template]");
  const money = new Intl.NumberFormat(document.documentElement.lang || "de", { style: "currency", currency: "EUR" });
  let nextIndex = lineBox.querySelectorAll("[data-line]").length;

  /** Puts values into a text of the page, `{name}` by `{name}`. */
  function fill(text, values) {
    return Object.keys(values).reduce(function (result, key) { return result.replace("{" + key + "}", values[key]); }, text);
  }

  /**
   * Reads an amount the way the server does (`reading.read_amount`).
   * @param {string} text What was typed, e.g. "1.234,56" or "12.5".
   * @returns {number|null} Whole cents, null when it is no amount.
   */
  function cents(text) {
    let plain = text.replace(/[\s\u00a0€]/g, "").replace("\u2212", "-");
    if (plain.includes(",") || /^-?[1-9]\d{0,2}(\.\d{3})+$/.test(plain)) {
      plain = plain.replace(/\./g, "").replace(",", ".");
    }
    return /^-?\d+(\.\d{0,2})?$/.test(plain) ? Math.round(Number(plain) * 100) : null;
  }

  /** Writes whole cents as euros. */
  function euros(amount) { return money.format(amount / 100); }

  /** Rounds half away from zero, like the server; the last bits of a float must not decide. */
  function round(value) { return Math.sign(value) * Math.round(Math.abs(value) + 1e-6); }

  /** Day that decides about VAT status and rate: of the service, else of the receipt, else of the payment. */
  function taxDay() {
    const fields = ["service", "document", "booked"].map(function (name) { return form.querySelector(`[data-day="${name}"]`); });
    const filled = fields.find(function (field) { return field && field.value; });
    return filled ? filled.value : "";
  }

  /** VAT status on a day; the periods come newest first. */
  function statusOn(day) {
    const period = data.periods.find(function (each) { return day && each.from <= day; });
    return period ? period.status : data.status;
  }

  /** Rate in percent of a tax key on a day. */
  function rateOn(key, day) {
    const rates = data.rates[data.keys[key].rate];
    if (!rates) { return 0; }
    const year = Number((day || "").slice(0, 4)) || data.first_year + rates.length - 1;
    return rates[Math.min(Math.max(year - data.first_year, 0), rates.length - 1)];
  }

  /** Name of a tax key with its rate on a day. */
  function keyName(key, day) {
    const rate = rateOn(key, day);
    return data.keys[key].label + (rate ? ` ${rate} %` : "");
  }

  /** All lines on the page. */
  function lines() { return Array.from(lineBox.querySelectorAll("[data-line]")); }

  /** Whether the entry is a transfer between two money accounts. */
  function isTransfer() { return form.elements.direction.value === "transfer"; }

  /**
   * Works out what each line amounts to: the single line without an amount gets the rest.
   * @returns {{amounts: (number|null)[], left: number|null, open: number}} Cents by line, what is not split yet, and how
   *   many lines have no amount.
   */
  function split() {
    const total = cents(form.querySelector("[data-amount]").value);
    const amounts = lines().map(function (line) { return cents(line.querySelector("[data-line-amount]").value); });
    const open = amounts.filter(function (amount) { return amount === null; }).length;
    const sum = amounts.reduce(function (result, amount) { return result + (amount || 0); }, 0);
    const left = total === null ? null : total - sum;
    return { amounts: amounts.map(function (amount) { return amount === null && open === 1 ? left : amount; }), left: left, open: open };
  }

  /** Fills the select of the tax key with the usual one and those allowed for the account on the day. */
  function fillKeys(select, ledger, status, day) {
    const chosen = select.value;
    const allowed = ledger ? data.allowed[ledger.kind][status] : [];
    const usual = ledger ? fill(form.dataset.textUsual, { name: keyName(ledger.keys[status], day) }) : form.dataset.textChoose;
    select.replaceChildren(new Option(usual, ""), ...allowed.map(function (key) { return new Option(keyName(key, day), key); }));
    // A key that does not fit any more gives way to the usual one, the server would refuse it
    select.value = allowed.includes(chosen) ? chosen : "";
  }

  /** Shows tax key, sphere, net and tax of a line. */
  function updateLine(line, amount, status, day) {
    const ledger = data.ledgers[line.querySelector("[data-ledger]").value];
    const tax = line.querySelector("[data-line-tax]");
    const sphere = line.querySelector("[data-line-sphere]");
    const summary = line.querySelector("[data-line-summary]");
    fillKeys(tax, ledger, status, day);
    const needsSphere = Boolean(ledger) && !ledger.sphere && !data.without_sphere.includes(ledger.kind);
    sphere.options[0].text = ledger && ledger.sphere ? fill(form.dataset.textUsual, { name: data.spheres[ledger.sphere] }) : form.dataset.textChoose;
    sphere.classList.toggle("nw-wanted", needsSphere && !sphere.value);
    if (needsSphere && !sphere.value) { line.querySelector("details").open = true; }
    if (!ledger) {
      summary.textContent = form.dataset.textLine;
      return;
    }
    const key = tax.value || ledger.keys[status];
    const parts = [keyName(key, day)];
    const rate = rateOn(key, day);
    if (rate && amount !== null) {
      if (data.keys[key].on_top) {
        parts.push(fill(form.dataset.textOnTop, { tax: euros(round(amount * rate / 100)) }));
      } else {
        const net = round(amount / (1 + rate / 100));
        parts.push(fill(form.dataset.textNet, { net: euros(net), tax: euros(amount - net) }));
      }
    }
    const name = data.spheres[sphere.value || ledger.sphere];
    if (name) { parts.push(name); }
    summary.textContent = parts.join(" · ");
  }

  /** Shows what still has to be split; a single line needs no amount of its own. */
  function updateSplit(result) {
    const all = lines();
    const single = all.length === 1;
    all.forEach(function (line, index) {
      const field = line.querySelector("[data-line-amount]");
      line.querySelector("[data-line-amount-box]").hidden = single && !field.value;
      line.querySelector("[data-line-remove]").hidden = single;
      const rest = field.value === "" && result.open === 1 && result.amounts[index] !== null;
      field.placeholder = rest ? fill(form.dataset.textRest, { amount: euros(result.amounts[index]) }) : "";
    });
    const note = form.querySelector("[data-line-rest]");
    const shown = !single && result.left !== null && result.open === 0;
    note.textContent = !shown ? "" : result.left === 0 ? form.dataset.textEven : fill(form.dataset.textLeft, { amount: euros(result.left) });
  }

  /** Brings every part of the form in line with what is chosen. */
  function update() {
    const transfer = isTransfer();
    form.querySelectorAll("[data-when]").forEach(function (part) { part.hidden = (part.dataset.when === "transfer") !== transfer; });
    const day = taxDay();
    const status = statusOn(day);
    const result = split();
    lines().forEach(function (line, index) { updateLine(line, result.amounts[index], status, day); });
    updateSplit(result);
    const reason = form.querySelector("[data-reason]");
    if (!reason) { return; }
    const receipt = form.querySelector("[data-document]:checked") || Array.from(form.querySelectorAll('input[type="file"]')).some(function (field) { return field.files.length; });
    // A refused or already given reason stays in sight
    reason.hidden = Boolean(receipt) && !reason.querySelector("input").value;
  }

  /** Puts the accounts that suit the direction at the top of the select, the others stay below. */
  function sortLedgers() {
    const income = form.elements.direction.value === "in";
    form.querySelectorAll("[data-ledger]").forEach(function (select) {
      const chosen = select.value;
      const first = select.querySelector(`optgroup[data-kind="${income ? "income" : "expense"}"]`);
      if (first) { select.options[0].after(first); }
      select.value = chosen;
    });
  }

  /** Adds an empty line at the end; it takes the cost center of the one before. */
  function addLine() {
    const holder = document.createElement("div");
    holder.append(template.content.cloneNode(true));
    const line = holder.firstElementChild;
    const index = nextIndex++;
    line.querySelectorAll("[id]").forEach(function (field) { field.id = field.id.replace("line-x-", `line-${index}-`); });
    line.querySelectorAll("label[for]").forEach(function (label) { label.htmlFor = label.htmlFor.replace("line-x-", `line-${index}-`); });
    const last = lines().at(-1);
    lineBox.append(line);
    if (last) { line.querySelector('[name="line_center"]').value = last.querySelector('[name="line_center"]').value; }
    sortLedgers();
    update();
    line.querySelector("[data-ledger]").focus();
  }

  form.addEventListener("click", function (event) {
    if (event.target.closest("[data-line-add]")) { addLine(); }
    const remove = event.target.closest("[data-line-remove]");
    if (remove) {
      remove.closest("[data-line]").remove();
      update();
      form.querySelector("[data-line-add]").focus();
    }
  });
  form.addEventListener("input", update);
  form.addEventListener("change", function (event) {
    if (event.target.name === "direction") { sortLedgers(); }
    if (event.target.matches("[data-ledger]")) {
      // Another account brings its own usual tax key and sphere along
      const line = event.target.closest("[data-line]");
      line.querySelector("[data-line-tax]").value = "";
      line.querySelector("[data-line-sphere]").value = "";
    }
    update();
  });

  // Back from the history of the browser: typed values are there again. confirm.js refuses a second tap
  // on "Buchen", it would book the same thing twice
  window.addEventListener("pageshow", update);

  sortLedgers();
  update();
})();
