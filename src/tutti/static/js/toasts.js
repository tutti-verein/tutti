// SPDX-License-Identifier: AGPL-3.0-or-later
// Starts the toasts rendered by layout/_toasts.html: Bootstrap hides them after data-bs-delay,
// unless data-bs-autohide is false (errors and warnings stay until the user closes them).
// While a modal is open no toast may cover it: the toasts sit above the modal (z-index) and on a phone
// they cover the footer buttons of the dialog (#786). Confirmations (success, info) are obsolete once the
// user opens a dialog and are closed. Errors and warnings must not get lost, so they are only parked
// (hidden) and come back when the last modal has closed. The toasts are visible without this script
// as well, it only adds the fade-out and this. In its own file because the CSP forbids inline scripts.
//
// It also builds red toasts for errors only the browser knows (`window.nwShowError`): the one of a dialog
// that could not be opened again (modal-retry.js) and, for every page, the one of a failed htmx request
// (#1101). htmx swaps nothing when the server refuses or the phone has no connection, so without a message
// the user believes the entry is saved. A list or box changed for it falls back to its stored value.
// The texts come translated from the region (data-error-*). An element that shows its own message carries
// data-nw-own-error. Requests the page sends by itself (loading, polling) and searches while typing stay
// silent, nobody waits for their answer.
(function () {
  "use strict";
  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll(".nw-toasts .toast").forEach((element) => {
      window.bootstrap.Toast.getOrCreateInstance(element).show();
    });
  });
  document.addEventListener("show.bs.modal", () => {
    document.querySelectorAll(".nw-toasts .toast.show").forEach((element) => {
      if (element.dataset.bsAutohide === "false") {
        element.classList.add("nw-toast-parked");
        return;
      }
      window.bootstrap.Toast.getOrCreateInstance(element).hide();
    });
  });
  document.addEventListener("hidden.bs.modal", () => {
    if (document.querySelector(".modal.show")) {
      return;
    }
    document.querySelectorAll(".nw-toasts .nw-toast-parked").forEach((element) => {
      element.classList.remove("nw-toast-parked");
    });
  });

  /** Shows a message as a red toast, built like `layout/_toasts.html` (text only, no markup); never the same one twice. */
  function showError(message) {
    const region = document.querySelector(".nw-toasts");
    if (!region || !message) {
      return;
    }
    const shown = [...region.querySelectorAll(".toast.show.nw-toast-danger .nw-toast-body span")];
    if (shown.some((text) => text.textContent === message)) {
      return;
    }
    const toast = document.createElement("div");
    toast.className = "toast show nw-toast nw-toast-danger";
    toast.setAttribute("role", "alert");
    toast.setAttribute("aria-atomic", "true");
    toast.setAttribute("data-bs-autohide", "false");
    const body = document.createElement("div");
    body.className = "nw-toast-body";
    const icon = document.createElement("i");
    icon.className = "bi bi-x-octagon";
    icon.setAttribute("aria-hidden", "true");
    const text = document.createElement("span");
    text.textContent = message;
    const close = document.createElement("button");
    close.type = "button";
    close.className = "btn-close";
    close.setAttribute("data-bs-dismiss", "toast");
    close.setAttribute("aria-label", region.dataset.closeLabel || "");
    body.append(icon, text, close);
    toast.append(body);
    region.append(toast);
    window.bootstrap.Toast.getOrCreateInstance(toast).show();
  }
  window.nwShowError = showError;

  /** The reason of the server: the error page names it (`error.html`), a proxy in between gives none. */
  function reasonOf(xhr) {
    if (!xhr || !xhr.responseText || !xhr.responseText.includes("data-nw-reason")) {
      return "";
    }
    const page = new DOMParser().parseFromString(xhr.responseText, "text/html");
    const notice = page.querySelector("[data-nw-reason]");
    return notice ? notice.dataset.nwReason : "";
  }

  /** Puts a list or box back to the value the server rendered, the change was not saved. */
  function takeBack(control) {
    if (control instanceof HTMLSelectElement) {
      [...control.options].forEach((option) => {
        option.selected = option.defaultSelected;
      });
    } else if (control instanceof HTMLInputElement && ["checkbox", "radio"].includes(control.type)) {
      control.checked = control.defaultChecked;
    }
  }

  /** Tells that a request of htmx failed; `offline` when no answer came at all. */
  function requestFailed(event, offline) {
    const { requestConfig: config, xhr } = event.detail;
    const region = document.querySelector(".nw-toasts");
    if (!config || !region || config.elt.closest("[data-nw-own-error]")) {
      return;
    }
    const trigger = config.triggeringEvent;
    if (trigger && ["input", "search"].includes(trigger.type)) {
      return;
    }
    if (config.verb === "get") {
      if (trigger && ["click", "submit", "change"].includes(trigger.type)) {
        showError(offline ? region.dataset.errorOffline : region.dataset.errorLoad);
      }
      return;
    }
    if (trigger && trigger.type === "change") {
      takeBack(trigger.target);
    }
    showError(offline ? region.dataset.errorOffline : reasonOf(xhr) || region.dataset.errorSave);
  }
  document.addEventListener("htmx:responseError", (event) => requestFailed(event, false));
  document.addEventListener("htmx:sendError", (event) => requestFailed(event, true));
})();
