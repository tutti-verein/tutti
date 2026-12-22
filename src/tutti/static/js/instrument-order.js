// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * Drag and drop order of the instrument list (admin/instruments.html, #904).
 *
 * After a drag the new order of the instrument ids is put into the hidden form
 * ``[data-instrument-order]`` and posted, so the server renumbers the whole list in one
 * transaction. Without JavaScript the up/down buttons of each row post to the server on their own.
 * After such a move the server redirects to ``#instrument-<id>``; the script then puts the focus back on the
 * same arrow button of that row, so keyboard users keep their place.
 */
(function () {
  "use strict";

  const STORAGE_KEY = "instrument-move";

  /**
   * Remembers which arrow was used, so the page after the redirect can focus it again.
   */
  for (const button of document.querySelectorAll("[data-move]")) {
    button.addEventListener("click", function () {
      try {
        sessionStorage.setItem(STORAGE_KEY, button.dataset.move);
      } catch (error) {
        // Storage may be blocked; the focus is then simply not restored
      }
    });
  }

  /**
   * Focuses the arrow button of the moved row named by the URL fragment. A button that is disabled now (the row
   * reached the top or the end) is replaced by the other arrow.
   */
  function restoreFocus() {
    let direction = null;
    try {
      direction = sessionStorage.getItem(STORAGE_KEY);
      sessionStorage.removeItem(STORAGE_KEY);
    } catch (error) {
      return;
    }
    if (!direction || !window.location.hash.startsWith("#instrument-")) {
      return;
    }
    const row = document.getElementById(window.location.hash.slice(1));
    if (!row) {
      return;
    }
    const other = direction === "up" ? "down" : "up";
    const button = [direction, other]
      .map(function (name) { return row.querySelector('[data-move="' + name + '"]'); })
      .find(function (candidate) { return candidate && !candidate.disabled; });
    if (button) {
      button.focus();
    }
  }
  // The browser scrolls to the fragment while the page loads and drops a focus set before that, so the focus
  // follows once loading is done
  if (document.readyState === "complete") {
    window.setTimeout(restoreFocus, 0);
  } else {
    window.addEventListener("load", function () { window.setTimeout(restoreFocus, 0); });
  }

  const list = document.querySelector("[data-instrument-list]");
  const form = document.querySelector("[data-instrument-order]");
  if (!list || !form || typeof Sortable === "undefined") {
    return;
  }

  /**
   * Posts the order of the rows as they stand in the page now.
   */
  function save() {
    for (const old of form.querySelectorAll('input[name="ids"]')) {
      old.remove();
    }
    for (const row of list.querySelectorAll(":scope > [data-instrument-id]")) {
      const input = document.createElement("input");
      input.type = "hidden";
      input.name = "ids";
      input.value = row.dataset.instrumentId;
      form.appendChild(input);
    }
    form.submit();
  }

  Sortable.create(list, {
    handle: "[data-drag-handle]",
    animation: 150,
    onEnd(event) {
      if (event.oldIndex !== event.newIndex) {
        save();
      }
    },
  });
})();
