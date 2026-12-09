// SPDX-License-Identifier: AGPL-3.0-or-later
// Input help: fills the <datalist> of every input with data-suggest-url with existing values.
// The options come from the server as HTML (escaped there), first on focus and then while typing.
(function () {
  "use strict";

  /**
   * Loads the suggestions for the current value of an input into its datalist.
   *
   * @param {HTMLInputElement} input Input with data-suggest-url and a list attribute.
   * @returns {void}
   */
  function load(input) {
    const list = input.list;
    if (!list) {
      return;
    }
    const url = input.dataset.suggestUrl + "?q=" + encodeURIComponent(input.value);
    // Only the answer to the latest request may fill the list; older ones can arrive later
    const ticket = String(Number(input.dataset.suggestTicket || "0") + 1);
    input.dataset.suggestTicket = ticket;
    fetch(url, { credentials: "same-origin", headers: { Accept: "text/html" } })
      .then(function (response) {
        return response.ok && !response.redirected ? response.text() : null;
      })
      .then(function (html) {
        // A whole page (the login interim page after an expired session) is no list of options;
        // an empty answer is a valid empty list and clears old suggestions
        const page = html !== null && /<html[\s>]/i.test(html);
        if (input.dataset.suggestTicket === ticket && html !== null && !page) {
          list.innerHTML = html;
        }
      })
      .catch(function () {
        // Suggestions are only a help; without them the field works as before
      });
  }

  /**
   * Wires one input: load on first focus, then shortly after each change.
   *
   * @param {HTMLInputElement} input Input with data-suggest-url.
   * @returns {void}
   */
  function wire(input) {
    let timer = null;
    input.addEventListener("focus", function () {
      if (!input.dataset.suggestLoaded) {
        input.dataset.suggestLoaded = "1";
        load(input);
      }
    });
    input.addEventListener("input", function () {
      window.clearTimeout(timer);
      timer = window.setTimeout(function () {
        load(input);
      }, 200);
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("input[data-suggest-url]").forEach(wire);
  });
})();
