// SPDX-License-Identifier: AGPL-3.0-or-later
// Drawing field for signing the minutes (#756). In its own file because the CSP forbids inline scripts.
//
// A form with [data-signature-form] holds a field [data-signature-pad] with an SVG ([data-signature-canvas])
// and a <path> ([data-signature-path]). Finger, pen and mouse draw through Pointer Events; the field does not
// scroll (touch-action: none in the stylesheet), the page around it does. The drawing is kept as strokes of points
// in the units of the viewBox (600 wide; the height follows the shape of the field, 240 without script) and written as an SVG path of absolute M and L commands only, with
// numbers of one decimal, the form the server accepts (signature_drawing.checked_drawing). The field uses the room
// the dialog has (a tall field on a phone held upright, a wide one sideways); the viewBox takes its height from the
// shape of the field as long as nothing is drawn, so the drawing never depends on the size of the display: pointer
// positions are converted to the units of the viewBox through the matrix of the SVG. No colour is stored: the
// stroke takes the colour of the text, so the drawing reads in the light and the dark theme.
//
// The submit button for a drawing stays disabled until the strokes are long enough (data-min-length, in drawing
// units); the button that confirms without a drawing ([data-signature-confirm]) is never blocked. On submit of a
// drawing the path is written into the hidden field [data-signature-value] (name "svg").
(function () {
  "use strict";

  const WIDTH = 600;
  // Height of the drawing area without script, and the limits when it follows the field
  const DEFAULT_HEIGHT = 240;
  const MIN_HEIGHT = 120;
  const MAX_HEIGHT = 1200;
  // Where the dashed baseline lies, as a share of the height
  const BASELINE = 0.82;
  // Points closer than this to the last one are dropped, so the path stays short
  const MIN_STEP = 1.5;
  // The server takes at most 40000 characters; stay well below
  const MAX_CHARS = 30000;
  // Fallback when the form names no minimum length
  const DEFAULT_MIN_LENGTH = 90;

  /**
   * Rounds a coordinate to one decimal, inside the field, as text the server accepts.
   *
   * @param {number} value Coordinate in drawing units.
   * @param {number} limit Largest value of the axis.
   * @returns {string} For example "12.3".
   */
  function format(value, limit) {
    return Math.min(Math.max(value, 0), limit).toFixed(1);
  }

  /**
   * Builds the path data from the strokes: "M x y L x y …" per stroke. A single point becomes a zero-length line,
   * which the round line caps draw as a dot.
   *
   * @param {Array<Array<[number, number]>>} strokes Strokes of points.
   * @param {number} height Height of the drawing area in units.
   * @returns {string} Path data, empty without a stroke.
   */
  function pathData(strokes, height) {
    const parts = [];
    for (const stroke of strokes) {
      const first = stroke[0];
      parts.push("M " + format(first[0], WIDTH) + " " + format(first[1], height));
      const rest = stroke.length > 1 ? stroke.slice(1) : [first];
      for (const point of rest) {
        parts.push("L " + format(point[0], WIDTH) + " " + format(point[1], height));
      }
    }
    return parts.join(" ");
  }

  /**
   * Adds up the lengths of all strokes.
   *
   * @param {Array<Array<[number, number]>>} strokes Strokes of points.
   * @returns {number} Length in drawing units.
   */
  function totalLength(strokes) {
    let length = 0;
    for (const stroke of strokes) {
      for (let index = 1; index < stroke.length; index += 1) {
        length += Math.hypot(
          stroke[index][0] - stroke[index - 1][0],
          stroke[index][1] - stroke[index - 1][1]
        );
      }
    }
    return length;
  }

  /**
   * Makes one form draw: pointer handling, clearing, the state of the buttons and the hidden field.
   *
   * @param {HTMLFormElement} form Form with [data-signature-form].
   * @returns {void}
   */
  function setup(form) {
    const canvas = form.querySelector("[data-signature-canvas]");
    const path = form.querySelector("[data-signature-path]");
    const value = form.querySelector("[data-signature-value]");
    const submit = form.querySelector("[data-signature-submit]");
    const clear = form.querySelector("[data-signature-clear]");
    const hint = form.querySelector("[data-signature-hint]");
    const baseline = form.querySelector(".nw-signature-baseline");
    if (!canvas || !path || !value || !submit) {
      return;
    }
    const minLength = Number(form.dataset.minLength) || DEFAULT_MIN_LENGTH;
    const strokes = [];
    let current = null;
    let activePointer = null;
    let chars = 0;
    let full = false;
    let height = DEFAULT_HEIGHT;

    /**
     * Gives the drawing area the shape of the field, as long as nothing is drawn.
     *
     * @returns {void}
     */
    function fit() {
      if (strokes.length) {
        return;
      }
      const box = canvas.getBoundingClientRect();
      if (!box.width || !box.height) {
        return;
      }
      height = Math.min(Math.max(Math.round((WIDTH * box.height) / box.width), MIN_HEIGHT), MAX_HEIGHT);
      canvas.setAttribute("viewBox", "0 0 " + WIDTH + " " + height);
      if (baseline) {
        const line = (height * BASELINE).toFixed(1);
        baseline.setAttribute("y1", line);
        baseline.setAttribute("y2", line);
      }
    }

    /**
     * Shows a hint under the field.
     *
     * @param {string|undefined} text Message; nothing is changed without one.
     * @returns {void}
     */
    function say(text) {
      if (hint && text) {
        hint.textContent = text;
      }
    }

    /**
     * Redraws the path and sets the state of the submit button and of the hint.
     *
     * @returns {void}
     */
    function refresh() {
      const data = pathData(strokes, height);
      chars = data.length;
      path.setAttribute("d", data);
      const ready = totalLength(strokes) >= minLength;
      submit.disabled = !ready;
      if (full) {
        say(form.dataset.fullHint);
      } else if (!strokes.length) {
        say(form.dataset.startHint);
      } else {
        say(ready ? form.dataset.readyHint : form.dataset.emptyHint);
      }
    }

    /**
     * Converts the position of a pointer to drawing units.
     *
     * @param {PointerEvent} event Pointer event on the field.
     * @returns {[number, number]} Position in the viewBox.
     */
    function position(event) {
      const matrix = canvas.getScreenCTM();
      if (matrix && canvas.createSVGPoint) {
        const point = canvas.createSVGPoint();
        point.x = event.clientX;
        point.y = event.clientY;
        const local = point.matrixTransform(matrix.inverse());
        return [local.x, local.y];
      }
      const box = canvas.getBoundingClientRect();
      return [
        ((event.clientX - box.left) * WIDTH) / box.width,
        ((event.clientY - box.top) * height) / box.height,
      ];
    }

    /**
     * Adds a point to the current stroke unless it is too close to the last one or the path is full.
     *
     * @param {[number, number]} point Position in the viewBox.
     * @returns {void}
     */
    function addPoint(point) {
      if (!current) {
        return;
      }
      if (chars > MAX_CHARS) {
        full = true;
        return;
      }
      const last = current[current.length - 1];
      if (Math.hypot(point[0] - last[0], point[1] - last[1]) < MIN_STEP) {
        return;
      }
      current.push(point);
    }

    canvas.addEventListener("pointerdown", function (event) {
      if (activePointer !== null || (event.pointerType === "mouse" && event.button !== 0)) {
        return;
      }
      event.preventDefault();
      activePointer = event.pointerId;
      if (canvas.setPointerCapture) {
        canvas.setPointerCapture(event.pointerId);
      }
      if (chars > MAX_CHARS) {
        full = true;
        refresh();
        return;
      }
      current = [position(event)];
      strokes.push(current);
      refresh();
    });

    canvas.addEventListener("pointermove", function (event) {
      if (event.pointerId !== activePointer || !current) {
        return;
      }
      event.preventDefault();
      const events = event.getCoalescedEvents ? event.getCoalescedEvents() : [];
      for (const each of events.length ? events : [event]) {
        addPoint(position(each));
      }
      refresh();
    });

    /**
     * Ends the stroke of the active pointer.
     *
     * @param {PointerEvent} event Pointer event that lifts or cancels the touch.
     * @returns {void}
     */
    function finish(event) {
      if (event.pointerId !== activePointer) {
        return;
      }
      activePointer = null;
      current = null;
      refresh();
    }
    canvas.addEventListener("pointerup", finish);
    canvas.addEventListener("pointercancel", finish);
    // No menu on a long press or a right click inside the field
    canvas.addEventListener("contextmenu", function (event) {
      event.preventDefault();
    });

    /**
     * Throws the drawing away.
     *
     * @returns {void}
     */
    function reset() {
      strokes.length = 0;
      current = null;
      activePointer = null;
      full = false;
      value.value = "";
      fit();
      refresh();
    }
    if (clear) {
      clear.addEventListener("click", reset);
    }
    // A closed dialog starts empty the next time
    const modal = form.closest(".modal");
    if (modal) {
      modal.addEventListener("hidden.bs.modal", reset);
      modal.addEventListener("shown.bs.modal", function () {
        fit();
        refresh();
      });
    }
    if (window.ResizeObserver) {
      new ResizeObserver(function () {
        fit();
        refresh();
      }).observe(canvas);
    }

    form.addEventListener("submit", function (event) {
      const button = event.submitter;
      if (button && button.hasAttribute("data-signature-confirm")) {
        value.value = "";
        return;
      }
      if (totalLength(strokes) < minLength) {
        event.preventDefault();
        say(form.dataset.emptyHint);
        return;
      }
      value.value = pathData(strokes, height);
    });

    refresh();
  }

  document.querySelectorAll("form[data-signature-form]").forEach(setup);
})();
