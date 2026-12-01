// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * Print button and A4 fit of the setlist print view.
 *
 * The Content Security Policy forbids inline handlers like onclick, so the button is
 * marked with data-print and wired up here.
 *
 * A long setlist must still end up on one A4 page: the content is measured against the
 * printable height (297 mm minus the @page margins, 16 mm top and 18 mm bottom) and scaled
 * down with CSS zoom until it fits. Below MIN_ZOOM the text would be too small to read, then
 * the list simply continues on a second page.
 */
const PRINTABLE_HEIGHT = "263mm";
const MIN_ZOOM = 0.55;
const MAX_CORRECTIONS = 8;

/**
 * Scales the sheet content so that it fits on one A4 page, if possible.
 *
 * @param {HTMLElement} content Block inside the sheet that holds header, table and total.
 */
function fitToPage(content) {
  content.style.setProperty("--fit-zoom", "1");
  const probe = document.createElement("div");
  probe.style.height = PRINTABLE_HEIGHT;
  probe.style.position = "absolute";
  probe.style.visibility = "hidden";
  document.body.append(probe);
  const available = probe.offsetHeight;
  probe.remove();

  const needed = content.offsetHeight;
  if (needed <= available) {
    return;
  }
  let zoom = Math.max(MIN_ZOOM, Math.floor((available / needed) * 100) / 100);
  content.style.setProperty("--fit-zoom", String(zoom));

  // The height does not shrink exactly in proportion (borders, line breaks), so measure again
  // and correct a few times until the content fits or the lower limit is reached
  for (let attempt = 0; attempt < MAX_CORRECTIONS && zoom > MIN_ZOOM; attempt++) {
    const height = content.getBoundingClientRect().height;
    if (height <= available) {
      return;
    }
    zoom = Math.max(MIN_ZOOM, Math.floor((zoom * available / height) * 100) / 100 - 0.01);
    content.style.setProperty("--fit-zoom", String(zoom));
  }
}

document.querySelector("[data-print]")?.addEventListener("click", () => window.print());

const content = document.querySelector("[data-fit]");
if (content) {
  // On a phone the sheet is not A4 wide and its height says nothing about the printed page,
  // so the sheet is measured there only right before printing
  const sheetIsA4Wide = window.matchMedia("(min-width: 801px)");
  const refit = () => fitToPage(content);
  const refitOnScreen = () => {
    if (sheetIsA4Wide.matches) {
      refit();
    }
  };
  refitOnScreen();
  // Fonts of the group load after the first layout and change the line heights
  document.fonts?.ready.then(refitOnScreen);
  window.addEventListener("beforeprint", refit);
  window.addEventListener("resize", refitOnScreen);
}
