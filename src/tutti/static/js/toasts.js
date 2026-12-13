// SPDX-License-Identifier: AGPL-3.0-or-later
// Starts the toasts rendered by layout/_toasts.html: Bootstrap hides them after data-bs-delay,
// unless data-bs-autohide is false (errors and warnings stay until the user closes them).
// While a modal is open no toast may cover it: the toasts sit above the modal (z-index) and on a phone
// they cover the footer buttons of the dialog (#786). Confirmations (success, info) are obsolete once the
// user opens a dialog and are closed. Errors and warnings must not get lost, so they are only parked
// (hidden) and come back when the last modal has closed. The toasts are visible without this script
// as well, it only adds the fade-out and this. In its own file because the CSP forbids inline scripts.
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
})();
