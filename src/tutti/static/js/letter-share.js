// SPDX-License-Identifier: AGPL-3.0-or-later
// Buttons "Teilen" on the page of a letter (#1433): hand the PDF to the apps of the device, e.g. its mail program.
// Tutti sends no letters itself. A button [data-letter-share="<url of the PDF>"] with data-filename and data-title is
// hidden until the browser says it can share a PDF; everywhere else "PDF ansehen" and the mailto: link remain.
//
// A browser lets a page share only shortly after a tap. When loading the PDF takes longer, it refuses with
// NotAllowedError: the file is then kept and the button asks for a second tap (data-again), which shares at once.
(function () {
  "use strict";

  const TYPE = "application/pdf";

  /**
   * Tells whether the browser can share a PDF file.
   *
   * @returns {boolean} False without the Web Share API or without files in it.
   */
  function canShare() {
    if (typeof navigator.share !== "function" || typeof navigator.canShare !== "function") {
      return false;
    }
    return navigator.canShare({ files: [new File(["%PDF"], "test.pdf", { type: TYPE })] });
  }

  /**
   * Loads the PDF of a button.
   *
   * @param {HTMLElement} button Button with data-letter-share and data-filename.
   * @returns {Promise<File>} The PDF under its name.
   * @throws {Error} When the server answers with something else, e.g. after the session ended.
   */
  async function load(button) {
    const answer = await fetch(button.dataset.letterShare, { credentials: "same-origin" });
    const type = answer.headers.get("Content-Type") || "";
    if (!answer.ok || !type.startsWith(TYPE)) {
      throw new Error("no PDF");
    }
    return new File([await answer.blob()], button.dataset.filename, { type: TYPE });
  }

  /**
   * Shows or hides the message above the letter.
   *
   * @param {string} text Text to show, empty to hide it.
   * @returns {void}
   */
  function tell(text) {
    const message = document.querySelector("[data-letter-share-message]");
    if (message) {
      message.textContent = text;
      message.hidden = !text;
    }
  }

  /**
   * Shares the PDF of a button.
   *
   * @param {HTMLButtonElement} button The button that was tapped.
   * @param {Map<HTMLElement, File>} ready Files loaded for a second tap.
   * @returns {Promise<void>}
   */
  async function share(button, ready) {
    const label = button.querySelector("[data-label]");
    const name = button.dataset.name || label.textContent;
    button.dataset.name = name;
    button.disabled = true;
    tell("");
    try {
      const file = ready.get(button) || await load(button);
      ready.set(button, file);
      await navigator.share({ files: [file], title: button.dataset.title });
      ready.delete(button);
      label.textContent = name;
    } catch (error) {
      if (error.name === "NotAllowedError" && ready.has(button) && label.textContent === name) {
        label.textContent = button.dataset.again;
      } else {
        ready.delete(button);
        label.textContent = name;
        // AbortError: the user closed the dialog of the device
        if (error.name !== "AbortError") {
          tell(button.dataset.failed);
        }
      }
    } finally {
      button.disabled = false;
    }
  }

  if (!canShare()) {
    return;
  }
  const ready = new Map();
  document.querySelectorAll("[data-letter-share]").forEach(function (button) {
    button.hidden = false;
    button.addEventListener("click", function () {
      share(button, ready);
    });
  });
})();
