// SPDX-License-Identifier: AGPL-3.0-or-later
// Starts the toasts rendered by layout/_toasts.html: Bootstrap hides them after data-bs-delay,
// unless data-bs-autohide is false (errors and warnings stay until the user closes them).
// The toasts are visible without this script as well, it only adds the fade-out. In its own file
// because the CSP forbids inline scripts.
(function () {
  "use strict";
  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll(".nw-toasts .toast").forEach((element) => {
      window.bootstrap.Toast.getOrCreateInstance(element).show();
    });
  });
})();
