// SPDX-License-Identifier: AGPL-3.0-or-later
// Copy buttons shared by all pages; in their own file because the CSP forbids inline handlers.
// A button names its text either directly (data-copy="<text>") or through the element that shows
// it (data-copy-target="<id>"). Without the Clipboard API (plain HTTP, old browsers) the text is
// selected so the user can copy it by hand.
(function () {
  "use strict";

  const RESET_MS = 2000;

  /**
   * Selects the text of an element so the user can copy it with the keyboard.
   *
   * @param {Element} element Element whose text is selected.
   * @returns {void}
   */
  function selectText(element) {
    const range = document.createRange();
    range.selectNodeContents(element);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
  }

  /**
   * Finds the text a button copies and the element that shows it, if any.
   *
   * @param {HTMLElement} button Button with data-copy or data-copy-target.
   * @returns {{text: string, source: Element|null}} Text to copy and its visible element.
   */
  function resolve(button) {
    const source = button.dataset.copyTarget
      ? document.getElementById(button.dataset.copyTarget)
      : null;
    const text = source ? source.textContent.trim() : (button.dataset.copy || "");
    return { text, source };
  }

  /**
   * Shows "Kopiert" with a check mark for a moment, then restores the button.
   *
   * @param {HTMLElement} button Button that was pressed.
   * @returns {void}
   */
  function confirmCopied(button) {
    const icon = button.querySelector("i.bi");
    const label = button.querySelector(".nw-copy-label");
    if (!icon || !label) {
      return;
    }
    const oldLabel = label.textContent;
    icon.classList.replace("bi-clipboard", "bi-check2");
    // The template translates the text: data-copied on the button
    label.textContent = button.dataset.copied || "Kopiert";
    window.setTimeout(() => {
      icon.classList.replace("bi-check2", "bi-clipboard");
      label.textContent = oldLabel;
    }, RESET_MS);
  }

  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-copy], [data-copy-target]");
    if (!button) {
      return;
    }
    const { text, source } = resolve(button);
    if (!text) {
      return;
    }
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(
        () => confirmCopied(button),
        () => source && selectText(source),
      );
    } else if (source) {
      selectText(source);
    }
  });
})();
