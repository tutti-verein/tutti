// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * Opens the Gantt chart of a schedule (#446) at today instead of at the start of the project.
 *
 * The chart is drawn on the server and scrolls sideways in its box on narrow screens. Without
 * this script it opens at the first day of the project, which on a phone is often weeks before
 * today. The box carries the position of today's line in pixels (data-gantt-today); the box
 * scrolls so that the line stands at a third of its width. Nothing else changes: the chart
 * works without JavaScript.
 */

/**
 * Scrolls one chart box so that today's line is in view.
 *
 * @param {HTMLElement} box Scroll box with the data-gantt-today attribute.
 */
function scrollToToday(box) {
  const today = Number(box.dataset.ganttToday);
  if (!Number.isFinite(today) || box.scrollWidth <= box.clientWidth) {
    return;
  }
  box.scrollLeft = Math.max(0, today - box.clientWidth / 3);
}

document.querySelectorAll("[data-gantt-today]").forEach(scrollToToday);
