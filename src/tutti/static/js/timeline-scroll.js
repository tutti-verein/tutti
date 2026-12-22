// SPDX-License-Identifier: AGPL-3.0-or-later
/*
 * Starts the time line of a person (#712, mitglieder/person.html) at its right end.
 *
 * The chart runs from the oldest year to today, and on a phone it is wider than the screen and
 * scrolls sideways. The present is what one wants to see first, so the box is scrolled to the end
 * once the page is loaded. In its own file because the CSP forbids inline scripts.
 */
(function () {
  "use strict";

  document.querySelectorAll(".nw-timeline-scroll").forEach(function (box) {
    box.scrollLeft = box.scrollWidth;
  });
})();
