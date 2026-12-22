// SPDX-License-Identifier: AGPL-3.0-or-later
// Forwards the interim page for anonymous visitors (login_redirect.html, #589) to the login at once.
// The target is the href of the link marked data-login-redirect, so the checked "next" path of the
// server is the only source. replace() keeps the interim page out of the history, otherwise "back"
// from the login would bounce straight on again. Crawlers of messengers do not run scripts and
// read the preview tags of the page.
(function () {
  "use strict";

  var link = document.querySelector("a[data-login-redirect]");
  if (link) {
    window.location.replace(link.href);
  }
})();
