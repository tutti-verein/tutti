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

document.querySelector("[data-print]")?.addEventListener("click", () => window.print());

const blocks = [...document.querySelectorAll("[data-fit]")];
if (blocks.length) {
  // On a phone the sheet is not as wide as the paper and its height says nothing about the
  // printed page, so the sheet is measured there only right before printing
  const sheetIsWide = window.matchMedia("(min-width: 801px)");
  const refit = () => blocks.forEach(fitToPage);
  const refitOnScreen = () => {
    if (sheetIsWide.matches) {
      refit();
    } else {
      // A phone shows the list in one column
      blocks.forEach(restoreColumns);
    }
  };
  refitOnScreen();
  // Fonts of the group load after the first layout and change the line heights
  document.fonts?.ready.then(refitOnScreen);
  window.addEventListener("beforeprint", refit);
  // The print layout of a phone (two columns, zoom) must not stay on the screen afterwards
  window.addEventListener("afterprint", () => {
    if (sheetIsWide.matches) {
      refitOnScreen();
    } else {
      blocks.forEach(restoreColumns);
      blocks.forEach((block) => block.style.setProperty("--fit-zoom", "1"));
    }
  });
  window.addEventListener("resize", refitOnScreen);
}
