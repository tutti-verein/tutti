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
 */
const PRINTABLE_HEIGHT = "263mm";
const MIN_ZOOM = 0.55;
const MAX_CORRECTIONS = 8;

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
 * Scales a block so that it fits on one page, if possible.
 *
 * @param {HTMLElement} content Block that holds header, table and the rest of one page.
 */
function fitToPage(content) {
  content.style.setProperty("--fit-zoom", "1");
  showNote(content, true);
  const available = measure(content.dataset.fitHeight || PRINTABLE_HEIGHT);
  const minZoom = Number(content.dataset.fitMin) || MIN_ZOOM;

  const needed = content.offsetHeight;
  if (needed <= available) {
    return;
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
    }
  };
  refitOnScreen();
  // Fonts of the group load after the first layout and change the line heights
  document.fonts?.ready.then(refitOnScreen);
  window.addEventListener("beforeprint", refit);
  window.addEventListener("resize", refitOnScreen);
}
