// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Dialogs "Aufgabe" and "Beschluss" of the committee (#597).
 *
 * One dialog of each kind serves every row of a page. The button that opens it carries what to
 * fill in: `data-task` / `data-decision` (JSON of the row, to change it) or `data-new-task` /
 * `data-new-decision` (the path to post to, to add one) plus `data-item`, `data-due` and
 * `data-return` (the page and anchor to come back to). The form is a plain form, so saving works
 * without more script; this file only fills it before it opens. In the dialog "Beschluss" the
 * fragment below the votes (htmx, #754) proposes the result; its button ticks the result.
 */
(function () {
  "use strict";

  /** Sets a field of the form from a value; checkboxes and radios by their value. */
  function fill(form, name, value) {
    form.querySelectorAll('[data-field="' + name + '"]').forEach(function (field) {
      if (field.type === "checkbox") {
        field.checked = value === true || value === "1";
      } else if (field.type === "radio") {
        field.checked = field.value === value;
      } else {
        field.value = value == null ? "" : value;
      }
    });
  }

  /** Ticks the boxes of a group (`data-multi`) whose value is in the list. */
  function tick(form, group, values) {
    form.querySelectorAll('[data-multi="' + group + '"]').forEach(function (box) {
      box.checked = values.indexOf(box.value) !== -1;
    });
  }

  function setMode(modal, editing) {
    const title = modal.querySelector(".modal-title");
    title.textContent = editing ? title.dataset.titleEdit : title.dataset.titleNew;
    modal.querySelectorAll("[data-edit-only]").forEach(function (part) {
      part.hidden = !editing;
      part.querySelectorAll("select, input").forEach(function (field) { field.disabled = !editing; });
    });
    // Hints that only make sense when adding (e.g. the preset day of the next meeting)
    modal.querySelectorAll("[data-new-only]").forEach(function (part) { part.hidden = editing; });
  }

  /** The mode of the task dialog: new or change, and what a locked task allows. */
  function taskMode(modal, form, data) {
    const hint = modal.querySelector("[data-locked-hint]");
    const title = form.querySelector('[data-field="title"]');
    const task = data.task ? JSON.parse(data.task) : null;
    title.readOnly = Boolean(task && task.locked);
    hint.hidden = !(task && task.locked);
    setMode(modal, task !== null);
  }

  function openTask(modal, form, data) {
    form.reset();
    taskMode(modal, form, data);
    if (data.task) {
      const task = JSON.parse(data.task);
      form.action = task.action;
      ["title", "note", "due_on", "names", "tentative", "status", "item"].forEach(function (key) {
        fill(form, key, task[key]);
      });
      tick(form, "member", task.member);
      tick(form, "seat", task.seat);
    } else {
      form.action = data.newTask;
      fill(form, "item", data.item || "");
      fill(form, "due_on", data.due || "");
    }
    fill(form, "return_to", data.return || "");
  }

  /** Shows the fields that belong to the kind of a decision of a general meeting (#755). */
  function showKindParts(form) {
    const kind = form.querySelector("[data-decision-kind]");
    if (!kind) { return; }
    form.querySelectorAll("[data-kind-part]").forEach(function (part) {
      part.hidden = part.dataset.kindPart !== kind.value;
    });
  }

  /** The mode of the decision dialog: new or change, and which decisions can be replaced. */
  function decisionMode(modal, form, data) {
    const decision = data.decision ? JSON.parse(data.decision) : null;
    const own = decision ? decision.id : "";
    setMode(modal, decision !== null);
    // A decision cannot replace itself, and one that another decision replaces already is taken
    let offered = 0;
    form.querySelectorAll("[data-candidate]").forEach(function (row) {
      const other = row.dataset.replacedBy;
      row.hidden = row.dataset.candidate === own || (other !== "" && other !== own);
      if (!row.hidden) { offered += 1; }
    });
    // Without anything to choose the whole section goes
    form.querySelectorAll("[data-candidates]").forEach(function (part) { part.hidden = offered === 0; });
    showKindParts(form);
  }

  function openDecision(modal, form, data) {
    form.reset();
    decisionMode(modal, form, data);
    let replaces = [];
    if (data.decision) {
      const decision = JSON.parse(data.decision);
      form.action = decision.action;
      ["text", "result", "majority", "casting_vote", "votes_yes", "votes_no", "votes_abstain", "amount", "condition", "item", "kind", "discharge_body", "bylaw_version", "announced"].forEach(
        function (key) { fill(form, key, decision[key]); }
      );
      replaces = decision.replaces;
    } else {
      form.action = data.newDecision;
      fill(form, "item", data.item || "");
    }
    tick(form, "replaces", replaces);
    fill(form, "return_to", data.return || "");
    showKindParts(form);
    // The fragment under the votes (proposal, hint without a quorum) reloads for the values just filled in
    form.dispatchEvent(new Event("change", { bubbles: true }));
  }

  // "übernehmen" in the proposal of the dialog "Beschluss" (#754): ticks the result the votes suggest
  document.addEventListener("click", function (event) {
    const button = event.target.closest("[data-apply-result]");
    if (!button) { return; }
    const form = button.closest("form");
    fill(form, "result", button.dataset.applyResult);
  });

  // The fields of the kind of a decision follow the choice; the majority stays as the meeting sets it
  document.addEventListener("change", function (event) {
    const kind = event.target.closest("[data-decision-kind]");
    if (!kind) { return; }
    showKindParts(kind.closest("form"));
  });

  document.querySelectorAll("[data-work-modal]").forEach(function (modal) {
    const form = modal.querySelector("[data-work-form]");
    modal.addEventListener("show.bs.modal", function (event) {
      const trigger = event.relatedTarget;
      if (!trigger) { return; }
      if (modal.dataset.workModal === "task") {
        openTask(modal, form, trigger.dataset);
      } else {
        openDecision(modal, form, trigger.dataset);
      }
    });
    // After a refused entry the dialog opens again with the typed values (modal-retry.js, #790):
    // only the mode is set again, the values stay
    modal.addEventListener("nw:modal-restored", function (event) {
      if (modal.dataset.workModal === "task") {
        taskMode(modal, form, event.detail.trigger);
      } else {
        decisionMode(modal, form, event.detail.trigger);
      }
    });
  });

  // The dialog "An Projekt übergeben" of the page "Aufgaben"
  const handover = document.getElementById("handover-modal");
  if (handover) {
    handover.addEventListener("show.bs.modal", function (event) {
      const trigger = event.relatedTarget;
      if (!trigger) { return; }
      const form = handover.querySelector("form");
      form.action = trigger.dataset.handover;
      form.querySelector('[name="return_to"]').value = trigger.dataset.return || "";
      handover.querySelector("[data-handover-name]").textContent = trigger.dataset.handoverTitle || "";
    });
    // Refused: the name of the task comes from the button again, the form keeps its values (#790)
    handover.addEventListener("nw:modal-restored", function (event) {
      handover.querySelector("[data-handover-name]").textContent = event.detail.trigger.handoverTitle || "";
    });
  }
})();
