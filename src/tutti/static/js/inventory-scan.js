// SPDX-License-Identifier: AGPL-3.0-or-later
// Camera for the page "Ausgabe per Scan" (#219, inventory/scan.html): reads QR codes continuously
// and adds each one to the list by sending the form, like a hand scanner typing the address and
// Enter. The browser's BarcodeDetector reads the codes where it exists; elsewhere (Firefox,
// Safari on older iOS) the vendored jsQR does, loaded only then. The form is swapped by htmx, the
// video stays outside it and keeps running. One scan at a time: scans made while a request runs
// wait and go one after the other, so no answer can drop an item added just before.
(function () {
  "use strict";

  const panel = document.querySelector("[data-scan-camera]");
  if (!panel) {
    return;
  }
  const video = panel.querySelector("video");
  const startButton = panel.querySelector("[data-scan-start]");
  const stopButton = panel.querySelector("[data-scan-stop]");
  const status = panel.querySelector("[data-scan-status]");
  // Texts for the user come from the template as data-msg-* attributes, translated there; the
  // German text is the fallback when an attribute is missing
  const MESSAGES = {
    cameraUnsupported:
      "Dieser Browser gibt die Kamera nicht frei. Die Inventarnummer lässt sich eintippen.",
    cameraFailed: "Die Kamera ließ sich nicht starten. Die Inventarnummer lässt sich eintippen.",
    cameraOn: "Kamera läuft. Etikett vor die Kamera halten.",
    notLabel: "Dieser QR-Code ist kein Etikett des Inventars.",
    busy: "Einen Moment, der letzte Scan läuft noch.",
    forbidden: "Das ist hier nicht erlaubt, die Liste bleibt.",
    failed: "Das hat nicht geklappt, die Liste bleibt. Bitte noch einmal versuchen.",
    lost: "%(count)s weitere Scans wurden nicht gesendet.",
  };

  /**
   * Looks up a message of the page.
   * @param {string} key Key of MESSAGES, the attribute is data-msg-<key in kebab case>.
   * @returns {string} The translated text of the template, else the German fallback.
   */
  function message(key) {
    const name = "msg" + key.charAt(0).toUpperCase() + key.slice(1);
    return panel.dataset[name] || MESSAGES[key];
  }
  // The same code again counts only after this pause, so a label held in view is added once
  const REPEAT_MS = 3000;

  let stream = null;
  let detect = null;
  let busy = false;
  let lastCode = "";
  let lastTime = 0;
  let canvas = null;

  /**
   * Shows a short state below the video.
   * @param {string} text German text.
   */
  function say(text) {
    status.textContent = text;
  }

  /**
   * Loads jsQR from the vendor folder once.
   * @returns {Promise<Function>} The decoder function.
   */
  function loadJsQr() {
    if (window.jsQR) {
      return Promise.resolve(window.jsQR);
    }
    return new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = panel.dataset.jsqr;
      script.onload = () => resolve(window.jsQR);
      script.onerror = reject;
      document.head.appendChild(script);
    });
  }

  /**
   * Picks the way to read codes from the video.
   * @returns {Promise<Function>} Resolves to a function returning the text of a code or "".
   */
  async function makeDetector() {
    if ("BarcodeDetector" in window) {
      try {
        const formats = await window.BarcodeDetector.getSupportedFormats();
        if (formats.includes("qr_code")) {
          const detector = new window.BarcodeDetector({ formats: ["qr_code"] });
          return async () => {
            const codes = await detector.detect(video);
            return codes.length ? codes[0].rawValue : "";
          };
        }
      } catch (error) {
        // Falls back to jsQR below
      }
    }
    const jsQR = await loadJsQr();
    canvas = canvas || document.createElement("canvas");
    const context = canvas.getContext("2d", { willReadFrequently: true });
    return async () => {
      const width = video.videoWidth;
      const height = video.videoHeight;
      if (!width || !height) {
        return "";
      }
      // A smaller picture is read faster and is still sharp enough for a label
      const scale = Math.min(1, 640 / Math.max(width, height));
      canvas.width = Math.round(width * scale);
      canvas.height = Math.round(height * scale);
      context.drawImage(video, 0, 0, canvas.width, canvas.height);
      const image = context.getImageData(0, 0, canvas.width, canvas.height);
      const code = jsQR(image.data, image.width, image.height, { inversionAttempts: "dontInvert" });
      return code ? code.data : "";
    };
  }

  /**
   * Sends a read code with the form, unless it was just sent or a request is running.
   * @param {string} text Text of the QR code.
   */
  function submit(text) {
    const now = Date.now();
    if (busy || !text || (text === lastCode && now - lastTime < REPEAT_MS)) {
      return;
    }
    lastCode = text;
    lastTime = now;
    const form = document.getElementById("scan-form");
    const input = document.getElementById("scan-code");
    const add = document.getElementById("scan-add");
    if (!form || !input || !add) {
      return;
    }
    // Longer texts are no label of the inventory (a vCard, a payment code); the limit is the
    // one of the input
    if (input.maxLength > 0 && text.length > input.maxLength) {
      say(message("notLabel"));
      return;
    }
    input.value = text;
    if (navigator.vibrate) {
      navigator.vibrate(60);
    }
    form.requestSubmit(add);
  }

  /** Reads the video about five times a second while the camera runs. */
  async function loop() {
    if (!stream) {
      return;
    }
    try {
      submit(await detect());
    } catch (error) {
      // A frame that cannot be read is skipped
    }
    window.setTimeout(loop, 200);
  }

  /** Starts the back camera and the reading. */
  async function start() {
    if (startButton.disabled || stream) {
      return;
    }
    startButton.disabled = true;
    try {
      await open();
    } finally {
      startButton.disabled = false;
    }
  }

  /** Asks for the camera and starts reading; a refusal leaves the typed input. */
  async function open() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      say(message("cameraUnsupported"));
      return;
    }
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: "environment" },
        audio: false,
      });
      video.srcObject = stream;
      await video.play();
      detect = await makeDetector();
    } catch (error) {
      stop();
      say(message("cameraFailed"));
      return;
    }
    panel.classList.add("nw-scan-camera-on");
    startButton.hidden = true;
    stopButton.hidden = false;
    say(message("cameraOn"));
    loop();
  }

  /** Stops the camera. */
  function stop() {
    if (stream) {
      stream.getTracks().forEach((track) => track.stop());
    }
    stream = null;
    video.srcObject = null;
    panel.classList.remove("nw-scan-camera-on");
    startButton.hidden = false;
    stopButton.hidden = true;
    say("");
  }

  startButton.addEventListener("click", start);
  stopButton.addEventListener("click", stop);
  window.addEventListener("pagehide", stop);

  /**
   * Tells whether an htmx event belongs to the scan form.
   * @param {Event} event The event.
   * @returns {boolean} True for the form or an element inside it.
   */
  function ofForm(event) {
    const target = event.detail && event.detail.elt ? event.detail.elt : event.target;
    return Boolean(target && target.closest && target.closest("#scan-form"));
  }

  /** Puts the cursor into the scan input when the camera is off (hand scanner, typing). */
  function focusInput() {
    const input = document.getElementById("scan-code");
    const nothingFocused = !document.activeElement || document.activeElement === document.body;
    if (input && !stream && nothingFocused) {
      input.focus();
    }
  }

  // Scans sent while a request runs wait here; htmx would drop them, since the form they belong
  // to is swapped before their turn comes
  const waiting = [];
  // The waiting scan the next request sends instead of the input, which may hold new typing
  let queued = null;
  // What the hand scanner typed during a request; it goes into the new input right after the swap
  let typed = "";
  // Whether the answer of the running request replaces the form (then afterSettle follows)
  let swapping = false;

  /**
   * Gives up the scans still waiting after a request failed, and says so.
   * @param {string} text Reason, already translated.
   */
  function failed(text) {
    const lost = waiting.length;
    waiting.length = 0;
    queued = null;
    busy = false;
    say(lost ? `${text} ${message("lost").replace("%(count)s", lost)}` : text);
  }

  document.addEventListener(
    "submit",
    (event) => {
      if (!busy || event.target.id !== "scan-form") {
        return;
      }
      event.preventDefault();
      event.stopImmediatePropagation();
      const input = document.getElementById("scan-code");
      const submitter = event.submitter;
      if (!submitter || submitter.id === "scan-add") {
        if (input && input.value.trim()) {
          waiting.push(input.value);
          input.value = "";
        }
      } else {
        say(message("busy"));
      }
    },
    true,
  );
  document.body.addEventListener("htmx:configRequest", (event) => {
    if (ofForm(event) && queued !== null) {
      event.detail.parameters.code = queued;
    }
  });
  document.body.addEventListener("htmx:beforeRequest", (event) => {
    if (!ofForm(event)) {
      return;
    }
    busy = true;
    // The values are taken already; an empty input keeps the next scan apart from this one. A
    // waiting scan was sent without the input, whatever is in it now stays
    const input = document.getElementById("scan-code");
    if (input && queued === null) {
      input.value = "";
    }
    queued = null;
  });
  document.body.addEventListener("htmx:beforeSwap", (event) => {
    if (!ofForm(event)) {
      return;
    }
    const input = document.getElementById("scan-code");
    typed = input ? input.value : "";
    // Only an answer carrying the form replaces it, a refused scan (422) included; anything
    // else (an error, a login page after the session ran out) would remove the list
    const xhr = event.detail.xhr;
    if (xhr.responseText.includes('id="scan-form"')) {
      event.detail.shouldSwap = true;
      event.detail.isError = false;
    } else {
      event.detail.shouldSwap = false;
      typed = "";
      failed(
        xhr.status === 403
          ? message("forbidden")
          : message("failed"),
      );
    }
    swapping = event.detail.shouldSwap;
  });
  // The new input has the focus right after the swap; what was typed before goes in front
  document.body.addEventListener("htmx:afterSwap", () => {
    const input = document.getElementById("scan-code");
    if (input && typed) {
      input.value = typed + input.value;
    }
    typed = "";
  });
  document.body.addEventListener("htmx:sendError", (event) => {
    if (ofForm(event)) {
      failed("Keine Verbindung, die Liste bleibt. Bitte noch einmal versuchen.");
    }
  });
  document.body.addEventListener("htmx:afterRequest", (event) => {
    // Without a swap no afterSettle follows, the next scan may go now
    if (ofForm(event) && !swapping) {
      busy = false;
    }
    swapping = false;
  });
  document.body.addEventListener("htmx:afterSettle", (event) => {
    if (!document.getElementById("scan-form") || !ofForm(event)) {
      return;
    }
    busy = false;
    // The message of the swapped form lives in a new element; the lasting region reads it out.
    // Errors are read out already by their role="alert"
    const message = document.querySelector("#scan-form [data-scan-message]");
    say(message ? message.textContent.trim() : "");
    focusInput();
    const add = document.getElementById("scan-add");
    if (waiting.length && add) {
      queued = waiting.shift();
      document.getElementById("scan-form").requestSubmit(add);
    }
  });
  focusInput();
})();
