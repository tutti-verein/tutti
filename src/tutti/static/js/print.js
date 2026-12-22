// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * Print button and page fit of the print views (setlist, shift plan).
 *
 * The Content Security Policy forbids inline handlers like onclick, so the button is
 * marked with data-print and wired up here.
 *
 * Every block marked data-fit should end up on one printed page: it is measured against
 * the printable height and scaled down with CSS zoom until it fits. The printable height is
 * data-fit-height (default 263 mm: A4 portrait minus the @page margins of the setlist, 16 mm
 * top and 18 mm bottom; the shift plan gives 190 mm for A4 landscape, 269 mm for A3 with its 14 mm margins). Below
 * data-fit-min (default MIN_ZOOM) the text would be too small to read, then the block simply
 * continues on a further page and its [data-fit-note] (the shift plan: "Samstag passt nicht
 * auf A4, drucke A3") is shown.
 *
 * A block that knows its printed width (data-fit-width, the setlist gives 178 mm: A4 210 mm minus
 * the 16 mm @page margins left and right of print.css) is always measured at exactly that width.
 * Otherwise the measurement would depend on the window: a browser or PDF export that applies the
 * print rules at the width of the window before "beforeprint" lays the sheet out much wider than the
 * paper, lines wrap less, the rows come out too short and the printed page overflows. A phone, whose
 * sheet is narrower than the paper, gets the same result. The width is set on the parent of the block
 * (the sheet) because the block itself is scaled by CSS zoom, which would scale the width as well; the
 * sheet gets it only while measuring. Without data-fit-width (the shift plan has its own page sizes)
 * the block is measured as laid out.
 *
 * A setlist with a narrow table (data-fit-columns="2", set by the template) may use two columns
 * (#852). Order of attempts: one column at normal size; two columns side by side at normal size;
 * both shrunk step by step down to TITLE_MIN_ZOOM (titles stay at about 9 pt); if that still does
 * not fit, one column at that size continues on a further page. The rows are split into two
 * tables at a balanced boundary computed here, never between a heading and its first piece, and
 * every row stays whole. The head of the table is repeated in the second column.
 *
 * Print cycle (#895): Safari on the Mac sometimes printed a blank sheet because "resize", the
 * loading of fonts or an early "afterprint" rebuilt the columns and the sheet while the print
 * preview was open. So a print computes the arrangement exactly once (on the click, or on the
 * first "beforeprint" for Cmd+P and the browser menu) and holds it: "resize" and fonts are ignored
 * while it is held. The hold ends at the first real user action on the page after "afterprint"
 * (pointer, key, wheel, touch, window focus), never on a timer: Safari fires "afterprint" early and
 * reports the print media query as matching only briefly, so any timer or media query can fire
 * while the dialog is still open, whereas the page gets no user input while the dialog is open.
 * Only then a phone gets its one-column screen layout back. A wide screen shows the print layout
 * on screen anyway, so nothing is rebuilt or measured again there. A click locks the button until
 * "afterprint" or the next user action (so that a blocked print cannot lock it for good). If a click
 * began the hold and the next user action comes without any "beforeprint", the print never
 * happened (Safari blocked it) and the hold ends there as well.
 */
// Printable area of the setlist on A4 portrait (@page in print.css: margin 16mm 16mm 18mm): 297 - 16 - 18 = 263 mm
// high and 210 - 16 - 16 = 178 mm wide. The width is given by the template as data-fit-width, see above.
const PRINTABLE_HEIGHT = "263mm";
const MIN_ZOOM = 0.55;
const MAX_CORRECTIONS = 8;
// Titles are 11 pt at zoom 1, so 0.8 keeps them at about 9 pt (print.css)
const TITLE_MIN_ZOOM = 0.8;

/**
 * Measures a CSS length in pixels.
 *
 * @param {string} length A height like "190mm".
 * @returns {number} The height in pixels.
 */
function measure(length) {
  const probe = document.createElement("div");
  probe.style.height = length;
  probe.style.position = "absolute";
  probe.style.visibility = "hidden";
  document.body.append(probe);
  const pixels = probe.offsetHeight;
  probe.remove();
  return pixels;
}

/**
 * Shows or hides the note of a block that does not fit on one page.
 *
 * @param {HTMLElement} content The block.
 * @param {boolean} fits Whether the block fits.
 */
function showNote(content, fits) {
  const note = content.querySelector("[data-fit-note]");
  if (note) {
    note.hidden = fits;
  }
}

/**
 * Puts the rows of a split table back into the first table and removes the second column.
 *
 * @param {HTMLElement} content Block that may hold a two-column table.
 */
function restoreColumns(content) {
  const wrapper = content.querySelector(".fit-columns");
  if (!wrapper) {
    return;
  }
  const [first, second] = wrapper.querySelectorAll("table");
  first.tBodies[0].append(...second.tBodies[0].rows);
  wrapper.replaceWith(first);
}

/**
 * Wraps the table of a block into two tables side by side, all rows still in the first one.
 *
 * @param {HTMLElement} table The table of the block.
 * @returns {HTMLTableElement[]} The first and the second table.
 */
function splitIntoTwoTables(table) {
  const wrapper = document.createElement("div");
  wrapper.className = "fit-columns";
  const second = table.cloneNode(false);
  second.append(table.tHead.cloneNode(true), document.createElement("tbody"));
  table.replaceWith(wrapper);
  wrapper.append(table, second);
  return [table, second];
}

/**
 * Distributes the rows over the two tables so that the taller column is as short as possible.
 * A heading row never ends the first column, it moves to the second one with its first piece.
 *
 * @param {HTMLTableElement[]} tables First and second table.
 * @returns {boolean} False when no row may start the second column; all rows then stay in the first.
 */
function balanceColumns([first, second]) {
  first.tBodies[0].append(...second.tBodies[0].rows);
  const rows = [...first.tBodies[0].rows];
  const heights = rows.map((row) => row.getBoundingClientRect().height);
  const total = heights.reduce((sum, height) => sum + height, 0);
  let best = rows.length;
  let bestCost = Infinity;
  let top = 0;
  for (let split = 1; split < rows.length; split++) {
    top += heights[split - 1];
    if (rows[split - 1].classList.contains("heading-row")) {
      continue;
    }
    const cost = Math.max(top, total - top);
    if (cost < bestCost) {
      bestCost = cost;
      best = split;
    }
  }
  if (best >= rows.length) {
    return false;
  }
  second.tBodies[0].append(...rows.slice(best));
  return true;
}

/**
 * Tries to fit a block on one page in two columns, shrinking down to the title limit.
 *
 * @param {HTMLElement} content Block with the table.
 * @param {number} available Printable height in pixels.
 * @param {number} minZoom Lowest zoom allowed.
 * @returns {boolean} Whether the block fits; the columns stay in place only then.
 */
function fitTwoColumns(content, available, minZoom) {
  const tables = splitIntoTwoTables(content.querySelector("table"));
  let zoom = 1;
  for (let attempt = 0; attempt <= MAX_CORRECTIONS; attempt++) {
    content.style.setProperty("--fit-zoom", String(zoom));
    if (!balanceColumns(tables)) {
      break;
    }
    const height = content.getBoundingClientRect().height;
    if (height <= available) {
      return true;
    }
    if (zoom <= minZoom) {
      break;
    }
    zoom = Math.max(minZoom, Math.floor((zoom * available / height) * 100) / 100 - 0.01);
  }
  restoreColumns(content);
  return false;
}

/**
 * Scales a block so that it fits on one page, if possible, measured at its printed width.
 *
 * @param {HTMLElement} content Block that holds header, table and the rest of one page.
 */
function fitToPage(content) {
  const sheet = content.parentElement;
  const width = content.dataset.fitWidth;
  if (!width || !sheet) {
    fitBlock(content);
    return;
  }
  // Content box of exactly the printable width, whatever the padding and width of the sheet on screen
  const saved = sheet.style.cssText;
  // Cancels the screen-only phone rules of print.css (hidden columns), the paper has them
  sheet.classList.add("fit-measuring");
  sheet.style.cssText += `;box-sizing:content-box;width:${width};max-width:none;padding:0`;
  try {
    fitBlock(content);
  } finally {
    sheet.classList.remove("fit-measuring");
    sheet.style.cssText = saved;
  }
}

/**
 * Scales a block so that it fits on one page, if possible, in the layout that is in place now.
 *
 * @param {HTMLElement} content Block that holds header, table and the rest of one page.
 */
function fitBlock(content) {
  restoreColumns(content);
  content.style.setProperty("--fit-zoom", "1");
  showNote(content, true);
  const available = measure(content.dataset.fitHeight || PRINTABLE_HEIGHT);
  let minZoom = Number(content.dataset.fitMin) || MIN_ZOOM;

  const needed = content.offsetHeight;
  if (needed <= available) {
    return;
  }
  if (content.dataset.fitColumns === "2" && content.querySelector("table")) {
    minZoom = Math.max(minZoom, TITLE_MIN_ZOOM);
    if (fitTwoColumns(content, available, minZoom)) {
      return;
    }
  }
  let zoom = Math.max(minZoom, Math.floor((available / needed) * 100) / 100);
  content.style.setProperty("--fit-zoom", String(zoom));

  // The height does not shrink exactly in proportion (borders, line breaks), so measure again
  // and correct a few times until the content fits or the lower limit is reached
  for (let attempt = 0; attempt < MAX_CORRECTIONS && zoom > minZoom; attempt++) {
    const height = content.getBoundingClientRect().height;
    if (height <= available) {
      return;
    }
    zoom = Math.max(minZoom, Math.floor((zoom * available / height) * 100) / 100 - 0.01);
    content.style.setProperty("--fit-zoom", String(zoom));
  }
  if (content.getBoundingClientRect().height > available) {
    // Shown at the smallest size; the note takes a line, so the page is not measured again
    showNote(content, false);
  }
}

const blocks = [...document.querySelectorAll("[data-fit]")];
// On a phone the sheet is not as wide as the paper and its height says nothing about the
// printed page, so the sheet is measured there only right before printing
const sheetIsWide = window.matchMedia("(min-width: 801px)");
const USER_ACTIONS = ["pointerdown", "pointermove", "keydown", "wheel", "touchstart", "focus"];
// True from the click or "beforeprint" until the first user action after "afterprint"
let holding = false;
// True once the print arrangement was computed for the current hold
let laidOut = false;
// True from a click until "afterprint" or the next user action
let clickLocked = false;
// True while the hold was begun by a click and no "beforeprint" has come yet
let awaitingBeforePrint = false;
let cancelHoldRelease = () => {};
let cancelClickRelease = () => {};

/**
 * Calls a function once at the next user action on the page.
 *
 * @param {Function} callback Called once, at the first of the user actions.
 * @returns {Function} Cancels the wait.
 */
function onceOnUserAction(callback) {
  const controller = new AbortController();
  const handler = () => {
    controller.abort();
    callback();
  };
  USER_ACTIONS.forEach((name) =>
    window.addEventListener(name, handler, { capture: true, signal: controller.signal }),
  );
  return () => controller.abort();
}

/**
 * Computes the print arrangement once per hold; later calls do nothing.
 */
function layoutForPrint() {
  cancelHoldRelease();
  holding = true;
  if (!laidOut && blocks.length) {
    blocks.forEach(fitToPage);
  }
  laidOut = true;
}

/**
 * Ends the hold; a phone gets the one-column screen layout back, a wide screen keeps its layout.
 */
function releaseHold() {
  cancelHoldRelease();
  awaitingBeforePrint = false;
  holding = false;
  laidOut = false;
  if (!sheetIsWide.matches) {
    blocks.forEach(restoreColumns);
    blocks.forEach((block) => block.style.setProperty("--fit-zoom", "1"));
  }
}

/**
 * Lifts the click lock, so that the button prints again.
 */
function releaseClickLock() {
  cancelClickRelease();
  clickLocked = false;
}

document.querySelector("[data-print]")?.addEventListener("click", () => {
  // A second click before "beforeprint"/"afterprint" would start a second print (Safari even
  // blocks it as automatic printing)
  if (clickLocked) {
    return;
  }
  clickLocked = true;
  awaitingBeforePrint = !holding;
  layoutForPrint();
  // Registered after this click, so the user action that caused it does not lift the lock again
  setTimeout(() => {
    if (clickLocked) {
      cancelClickRelease = onceOnUserAction(() => {
        releaseClickLock();
        // No "beforeprint" until the user is back: Safari blocked the print or it never happened
        if (awaitingBeforePrint) {
          releaseHold();
        }
      });
    }
  }, 0);
  window.print();
});

/**
 * Re-measures the screen layout; ignored while a print is held.
 */
function refitOnScreen() {
  // Safari fires "resize" and loads fonts while the print preview is open; rebuilding the
  // columns and the sheet then leaves a blank page (#895)
  if (holding) {
    return;
  }
  if (sheetIsWide.matches) {
    blocks.forEach(fitToPage);
  } else {
    // A phone shows the list in one column
    blocks.forEach(restoreColumns);
  }
}

if (blocks.length) {
  refitOnScreen();
  // Fonts of the group load after the first layout and change the line heights
  document.fonts?.ready.then(refitOnScreen);
  window.addEventListener("resize", refitOnScreen);
}

window.addEventListener("beforeprint", () => {
  // Also covers Cmd+P and the browser menu; a repeated beforeprint keeps the layout
  awaitingBeforePrint = false;
  layoutForPrint();
});
window.addEventListener("afterprint", () => {
  releaseClickLock();
  if (holding) {
    cancelHoldRelease();
    cancelHoldRelease = onceOnUserAction(releaseHold);
  }
});
