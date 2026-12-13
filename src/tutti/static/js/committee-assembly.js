// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Pages of a general meeting (#755).
 *
 * The dialog "Wahlergebnis" is one for every result of a page: the button that opens it carries
 * `data-election` (JSON of the result, to change it) or `data-new-election` (the path to post to,
 * to add one) and `data-return` (page and anchor to come back to). The form is a plain form, so
 * saving works without more script; this file only fills it before it opens. A button with
 * `data-copy="<id>"` copies the text of that field (the invitation text for the gazette).
 */
(function () {
  "use strict";

  function fill(form, name, value) {
    form.querySelectorAll('[data-field="' + name + '"]').forEach(function (field) {
      if (field.type === "checkbox") {
        field.checked = value === true || value === "1";
      } else {
        field.value = value == null ? "" : value;
      }
    });
  }

  const modal = document.querySelector("[data-election-modal]");
  if (modal) {
    const form = modal.querySelector("[data-election-form]");
    const office = modal.querySelector("[data-election-office]");
    const title = modal.querySelector(".modal-title");
    const addButton = modal.querySelector("[data-add-candidate]");
    // Rows of candidates shown at first; the button shows the next hidden one (the form has eight)
    const MIN_ROWS = 3;
    function syncAddButton() {
      addButton.hidden = !form.querySelector("[data-candidate-row][hidden]");
    }
    addButton.addEventListener("click", function () {
      const next = form.querySelector("[data-candidate-row][hidden]");
      if (!next) { return; }
      next.hidden = false;
      syncAddButton();
      const field = next.querySelector('[data-cand="member"]');
      if (field) { field.focus(); }
    });
    modal.addEventListener("show.bs.modal", function (event) {
      const trigger = event.relatedTarget;
      if (!trigger) { return; }
      form.reset();
      const editing = Boolean(trigger.dataset.election);
      title.textContent = editing ? title.dataset.titleEdit : title.dataset.titleNew;
      modal.querySelectorAll("[data-new-only]").forEach(function (part) {
        part.hidden = editing;
        part.querySelectorAll("select, input").forEach(function (field) { field.disabled = editing; });
      });
      const rows = form.querySelectorAll("[data-candidate-row]");
      const shown = editing ? Math.max(MIN_ROWS, JSON.parse(trigger.dataset.election).candidates.length) : MIN_ROWS;
      rows.forEach(function (row, index) { row.hidden = index >= shown; });
      syncAddButton();
      if (editing) {
        const election = JSON.parse(trigger.dataset.election);
        form.action = election.action;
        office.textContent = election.office;
        office.hidden = false;
        fill(form, "accepted", election.accepted);
        fill(form, "term_starts_on", election.term_starts_on);
        fill(form, "by_election", election.by_election);
        election.candidates.forEach(function (candidate, index) {
          const row = rows[index];
          if (!row) { return; }
          row.querySelector('[data-cand="member"]').value = candidate.member;
          row.querySelector('[data-cand="name"]').value = candidate.name;
          row.querySelector('[data-cand="votes"]').value = candidate.votes;
          row.querySelector('[data-cand="elected"]').checked = candidate.elected;
        });
        if (election.candidates.some(function (candidate) { return candidate.elected; })) {
          form.querySelector('[data-cand="none"]').checked = false;
        }
      } else {
        form.action = trigger.dataset.newElection;
        office.textContent = "";
        office.hidden = true;
      }
      fill(form, "return_to", trigger.dataset.return || "");
    });
  }

  document.addEventListener("click", function (event) {
    const button = event.target.closest("[data-copy]");
    if (!button) { return; }
    const field = document.getElementById(button.dataset.copy);
    if (!field) { return; }
    field.select();
    if (navigator.clipboard) {
      navigator.clipboard.writeText(field.value);
    } else {
      document.execCommand("copy");
    }
    const done = button.querySelector("[data-copied]");
    if (done) { done.hidden = false; }
  });
})();
