// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Dialog "Thema" and the boxes to pick topics for an agenda (#598).
 *
 * One dialog serves every row of a page. The button that opens it carries what to fill in:
 * `data-topic` (JSON of the row, to change it) or `data-new-topic` (to submit one), plus
 * `data-return` (the page and anchor to come back to). The form is a plain form, so saving works
 * without more script; this file fills it before it opens and enables the button "Aufnehmen"
 * once at least one topic is ticked. A wish is a meeting or a month, so choosing one empties the
 * other.
 */
(function () {
  "use strict";

  /** Sets a field of the form from a value; a checkbox from a boolean. */
  function fill(form, name, value) {
    form.querySelectorAll('[data-field="' + name + '"]').forEach(function (field) {
      if (field.type === "checkbox") {
        field.checked = value === true;
      } else {
        field.value = value == null ? "" : value;
      }
    });
  }

  const modal = document.querySelector("[data-topic-modal]");
  if (modal) {
    const form = modal.querySelector("[data-topic-form]");
    const create = form.getAttribute("action");
    modal.addEventListener("show.bs.modal", function (event) {
      const trigger = event.relatedTarget;
      if (!trigger) { return; }
      form.reset();
      const title = modal.querySelector(".modal-title");
      if (trigger.dataset.topic) {
        const topic = JSON.parse(trigger.dataset.topic);
        form.action = topic.action;
        ["title", "description", "rubric", "wanted_meeting", "wanted_month", "confidential", "is_motion", "motion_by", "received_on"].forEach(
          function (key) { fill(form, key, topic[key]); }
        );
        title.textContent = title.dataset.titleEdit;
      } else {
        form.action = create;
        title.textContent = title.dataset.titleNew;
      }
      fill(form, "return_to", trigger.dataset.return || "");
    });
  }

  // The fields of a motion (#755) are hidden (and not sent) until the box is ticked
  const motionBox = document.querySelector('[data-field="is_motion"]');
  const motionFields = document.querySelectorAll("[data-motion-fields]");
  if (motionBox && motionFields.length) {
    const sync = function () {
      motionFields.forEach(function (part) {
        part.hidden = !motionBox.checked;
        part.querySelectorAll("input").forEach(function (field) { field.disabled = !motionBox.checked; });
      });
    };
    motionBox.addEventListener("change", sync);
    if (modal) {
      modal.addEventListener("show.bs.modal", function () { window.setTimeout(sync, 0); });
      modal.addEventListener("shown.bs.modal", sync);
    }
    sync();
  }

  // A wish is a meeting or a month: choosing one empties the other (the server refuses both)
  const wishMeeting = document.querySelector('[data-field="wanted_meeting"]');
  const wishMonth = document.querySelector('[data-field="wanted_month"]');
  if (wishMeeting && wishMonth) {
    wishMeeting.addEventListener("change", function () {
      if (wishMeeting.value) { wishMonth.value = ""; }
    });
    ["input", "change"].forEach(function (name) {
      wishMonth.addEventListener(name, function () {
        if (wishMonth.value) { wishMeeting.value = ""; }
      });
    });
  }

  // "Aufnehmen" waits for a ticked topic
  const picks = document.querySelectorAll("[data-topic-pick]");
  const take = document.querySelectorAll("[data-topic-take]");
  function update() {
    const any = Array.prototype.some.call(picks, function (box) { return box.checked; });
    take.forEach(function (button) { button.disabled = !any; });
  }
  picks.forEach(function (box) { box.addEventListener("change", update); });
  update();
})();
