// SPDX-License-Identifier: AGPL-3.0-or-later
// Small form helpers shared by all pages; in their own file because the CSP forbids inline
// handlers like onsubmit="return confirm(...)":
// - data-confirm asks before the form is sent, e.g. deleting a setlist or score set
// - data-warn-unsaved asks before leaving the page with changes that were not saved; data-unsaved on the form
//   marks one the server refused: it came back with its input, which is not stored yet
// - logout deletes the drafts of the committee minutes (tutti-minutes:*) that committee-minutes.js keeps in
//   localStorage, so they do not stay on a shared browser
// - a form that was sent is locked until the next page is there, so a second click on a slow line does not
//   save the entry twice (#1101). Forms that load a file keep their page and carry data-nw-download
// - shown.bs.modal focuses the [autofocus] field of the opened modal
(function () {
  "use strict";

  // Gives a form back when its page stays although nobody marked it as a download
  const LOCK_MS = 60000;
  // Sent forms with the button that sent them and the timer that gives them back
  const sent = new Map();

  function release(form) {
    const lock = sent.get(form);
    if (!lock) {
      return;
    }
    window.clearTimeout(lock.timer);
    if (lock.button) {
      lock.button.removeAttribute("aria-busy");
    }
    sent.delete(form);
  }

  // First of all listeners: a repeated submit must neither ask again nor reach the other scripts
  window.addEventListener("submit", (event) => {
    if (sent.has(event.target)) {
      event.preventDefault();
      event.stopImmediatePropagation();
    }
  }, true);

  // Last of all listeners: whoever keeps the form on the page (htmx, a question answered with no) has
  // prevented the submit by now. The button is not disabled, the browser would leave out its value
  window.addEventListener("submit", (event) => {
    const form = event.target;
    const button = event.submitter;
    const own = (name) => (button && button.getAttribute("form" + name)) || form.getAttribute(name) || "";
    if (event.defaultPrevented || own("method").toLowerCase() !== "post" || own("target") === "_blank"
        || form.matches("[data-nw-download]")) {
      return;
    }
    if (button) {
      button.setAttribute("aria-busy", "true");
    }
    sent.set(form, { button, timer: window.setTimeout(() => release(form), LOCK_MS) });
  });

  // "Zurück" shows the page as it was left, with its locks
  window.addEventListener("pageshow", () => [...sent.keys()].forEach(release));

  document.addEventListener("submit", (event) => {
    const form = event.target.closest("form[data-confirm]");
    if (form && !window.confirm(form.dataset.confirm)) {
      event.preventDefault();
    }
  });

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!form.matches || !form.matches("form[action='/auth/logout']")) {
      return;
    }
    try {
      Object.keys(window.localStorage)
        .filter((key) => key.startsWith("tutti-minutes:"))
        .forEach((key) => window.localStorage.removeItem(key));
    } catch (error) {
      // Storage blocked: nothing was kept
    }
  });

  // Bootstrap moves the focus to the dialog itself, so autofocus needs this nudge.
  document.addEventListener("shown.bs.modal", (event) => {
    const field = event.target.querySelector("[autofocus]");
    if (field) {
      field.focus();
    }
  });

  let unsaved = document.querySelector("form[data-warn-unsaved][data-unsaved]") !== null;
  document.addEventListener("input", (event) => {
    if (event.target.closest("form[data-warn-unsaved]")) {
      unsaved = true;
    }
  });
  document.addEventListener("submit", (event) => {
    if (event.target.closest("form[data-warn-unsaved]") && !event.defaultPrevented) {
      unsaved = false;
    }
  });
  window.addEventListener("beforeunload", (event) => {
    if (unsaved) {
      event.preventDefault();
      event.returnValue = "";
    }
    // Whoever is asked (also by setlist-edit.js) and stays on the page wants to go on
    window.setTimeout(() => {
      if (event.defaultPrevented) {
        [...sent.keys()].forEach(release);
      }
    }, 0);
  });
})();
