// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Dialogs of the histories on the master sheet of a person (#712, mitglieder/person.html and
 * _period_dialogs.html).
 *
 * The page holds one dialog per history (status, areas, functions, instruments) that serves three
 * modes: "add", "switch" (Wechsel: the running period ends the day before the cut-off day) and
 * "edit". The button that opens it carries the mode, the address and, for "edit", the values of the
 * period in data attributes; on `show.bs.modal` this script puts them into the form and shows only
 * the fields marked `data-only` for that mode (hidden and disabled, so they are not sent). A
 * second dialog confirms deleting a period and gets its address and name the same way.
 *
 * After a refused entry modal-retry.js (#790) opens the dialog again without a trigger: the mode
 * comes from the kept trigger (`nw:modal-restore`, before the values go in), the values and the
 * address from the entry. In its own file because the CSP forbids inline scripts.
 */
(function () {
  "use strict";

  /**
   * Shows the fields of a mode and hides the others; hidden fields are disabled so they are not sent.
   * @param {HTMLElement} modal Dialog of a history.
   * @param {string} mode One of "add", "switch", "edit".
   */
  function applyMode(modal, mode) {
    modal.dataset.mode = mode;
    modal.querySelectorAll("[data-only]").forEach(function (box) {
      const show = box.dataset.only.split(" ").indexOf(mode) !== -1;
      box.hidden = !show;
      box.querySelectorAll("input, select, textarea").forEach(function (control) {
        control.disabled = !show;
      });
    });
  }

  /**
   * Sets a named field of the form if it exists.
   * @param {HTMLFormElement} form The form.
   * @param {string} name Name of the field.
   * @param {string} value New value.
   */
  function setField(form, name, value) {
    const control = form.elements[name];
    if (control) { control.value = value; }
  }

  /**
   * Offers an archived value only when editing a period that already has it: a new or switched
   * period must not get one (the server refuses it), so those options stay disabled.
   * @param {HTMLFormElement} form The form of the dialog.
   * @param {string} refName Name of the select with the value.
   * @param {string} mode One of "add", "switch", "edit".
   * @param {string} current Id of the value the edited period has, empty otherwise.
   */
  function allowArchived(form, refName, mode, current) {
    const select = form.elements[refName];
    if (!select || !select.options) { return; }
    Array.prototype.forEach.call(select.options, function (option) {
      if ("archived" in option.dataset) {
        option.disabled = !(mode === "edit" && option.value === current);
      }
    });
  }

  /**
   * Tells whether the chosen status counts for the honours by default (Aushilfe and Gast do not).
   * @param {HTMLFormElement} form The form of the dialog.
   * @param {string} refName Name of the select with the value.
   * @return {boolean} False only when the chosen option carries an empty `data-counts-default`.
   */
  function defaultHonours(form, refName) {
    const select = form.elements[refName];
    const option = select && select.selectedOptions && select.selectedOptions[0];
    return !(option && option.dataset.countsDefault === "");
  }

  /**
   * Shows what a leaving ends besides the histories (#1224) while such a status is chosen. A leaving
   * that holds already ended everything when it was entered, so changing it shows nothing, unless a
   * planned one is moved to an earlier day or it turns into a death or back.
   * @param {HTMLElement} modal Dialog of a history.
   * @param {HTMLFormElement} form The form of the dialog.
   * @param {string} refName Name of the select with the value.
   */
  function hintLeaving(modal, form, refName) {
    const hint = modal.querySelector("[data-leave-hint]");
    if (!hint) { return; }
    const options = Array.from(form.elements[refName].options);
    const meaning = function (id) {
      const option = options.find(function (each) { return each.value === id; });
      return option && option.dataset.leaves;
    };
    const chosen = meaning(form.elements[refName].value);
    let ends = chosen !== undefined;
    if (ends && "left" in modal.dataset) {
      const planned = modal.dataset.left > modal.dataset.today;
      ends = chosen !== meaning(modal.dataset.leftRef)
        || (planned && form.elements.valid_from.value < modal.dataset.left);
    }
    hint.hidden = !ends;
  }

  /**
   * Takes over what the button says about a leaving and shows whether fees ended with it (#1224).
   * @param {HTMLElement} modal Dialog of a history, or the one that confirms deleting.
   * @param {Object<string, string>} data The `data-*` of the button that opened the dialog.
   */
  function applyLeaving(modal, data) {
    if ("left" in data) {
      modal.dataset.left = data.from || "";
      modal.dataset.leftRef = data.ref || "";
    } else {
      delete modal.dataset.left;
    }
    const hint = modal.querySelector("[data-ended-hint]");
    if (hint) { hint.hidden = !("endedFees" in data); }
  }

  document.querySelectorAll("[data-period-modal]").forEach(function (modal) {
    const form = modal.querySelector("form");
    const refName = modal.dataset.kind === "instruments" ? "instrument_id" : "value_id";

    const refSelect = form.elements[refName];
    const honoursBox = form.elements.counts_for_honours;
    // Choosing another status presets the checkbox; the person may still change it
    if (refSelect && honoursBox) {
      refSelect.addEventListener("change", function () {
        if (modal.dataset.mode !== "edit") { honoursBox.checked = defaultHonours(form, refName); }
      });
    }

    if (refSelect) {
      const hint = function () { hintLeaving(modal, form, refName); };
      refSelect.addEventListener("change", hint);
      form.elements.valid_from.addEventListener("input", hint);
      modal.addEventListener("nw:modal-restored", hint);
    }

    modal.addEventListener("show.bs.modal", function (event) {
      const trigger = event.relatedTarget;
      // A restore after a refusal has no trigger: values and address are put back by modal-retry.js
      if (!trigger) { return; }
      const data = trigger.dataset;
      const mode = data.mode || "add";
      applyMode(modal, mode);
      allowArchived(form, refName, mode, data.ref || "");
      form.setAttribute("action", data.action);
      modal.querySelector(".modal-title").textContent = data.title || "";
      const edit = mode === "edit";
      setField(form, refName, edit ? data.ref || "" : "");
      applyLeaving(modal, data);
      setField(form, "valid_from", edit ? data.from || "" : modal.dataset.today);
      hintLeaving(modal, form, refName);
      setField(form, "valid_to", edit ? data.to || "" : "");
      setField(form, "on", modal.dataset.today);
      setField(form, "period_id", "");
      setField(form, "remark", edit ? data.remark || "" : "");
      setField(form, "rank", edit ? data.rank || "" : "");
      const honours = form.elements.counts_for_honours;
      if (honours) { honours.checked = edit ? data.honours === "1" : defaultHonours(form, refName); }
      // Of an instrument hardly anybody knows the start day: none proposed when adding one
      if (modal.dataset.kind === "instruments" && mode === "add") { setField(form, "valid_from", ""); }
    });

    modal.addEventListener("nw:modal-restore", function (event) {
      const trigger = (event.detail.entry && event.detail.entry.trigger) || {};
      applyMode(modal, trigger.mode || "add");
      applyLeaving(modal, trigger);
      allowArchived(form, refName, trigger.mode || "add", trigger.ref || "");
    });
  });

  const remove = document.getElementById("period-delete-modal");
  if (remove) {
    remove.addEventListener("show.bs.modal", function (event) {
      const trigger = event.relatedTarget;
      if (!trigger) { return; }
      remove.querySelector("form").setAttribute("action", trigger.dataset.action);
      remove.querySelector("[data-period-delete-name]").textContent = trigger.dataset.name || "";
      applyLeaving(remove, trigger.dataset);
    });
  }
})();
