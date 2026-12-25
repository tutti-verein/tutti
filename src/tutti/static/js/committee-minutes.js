// SPDX-License-Identifier: AGPL-3.0-or-later
// Page "Protokoll führen" of the committee (#595): saves the result of an item while the user types, keeps the text in
// the browser when the network drops and shows both versions when somebody else saved first. It also lets the
// attendance buttons work without reloading. Without this script every item has its own form with a save button and
// every attendance button is a form button, so nothing here is needed to use the page.
//
// Contract with templates/ausschuss/minutes.html: the root has data-minutes, data-csrf, data-storage-prefix and the
// data-msg-* texts (the storage prefix holds the group and the user, so drafts of one person never reach another on a
// shared browser; drafts older than a week are dropped and confirm.js deletes them all at logout); an item is [data-minute-item] with data-version and a form [data-minute-form] holding the textarea
// [data-result], the radio buttons name="outcome" and the conflict box [data-conflict]. The routes answer JSON when the
// request sends "Accept: application/json" (minutes_routes.py).
(function () {
  "use strict";

  const root = document.querySelector("[data-minutes]");
  if (!root) {
    return;
  }

  const PAUSE_MS = 1200;
  const RETRY_MS = 20000;
  const MAX_DRAFT_AGE_MS = 7 * 24 * 60 * 60 * 1000;
  const OUTCOMES = ["open", "done", "deferred"];
  const texts = {
    saved: root.dataset.msgSaved,
    saving: root.dataset.msgSaving,
    pending: root.dataset.msgPending,
    offline: root.dataset.msgOffline,
    conflict: root.dataset.msgConflict,
    locked: root.dataset.msgLocked,
    failed: root.dataset.msgFailed,
  };
  const ICONS = {
    saved: "bi-check-circle",
    saving: "bi-arrow-repeat",
    pending: "bi-pencil",
    offline: "bi-cloud-slash",
    conflict: "bi-exclamation-triangle",
    locked: "bi-lock",
    failed: "bi-x-octagon",
  };
  const headline = document.getElementById("minutes-status");
  const items = [];

  /**
   * Shows how many items have a result: the text and the bar above the outline.
   *
   * @returns {void}
   */
  function showProgress() {
    const box = document.querySelector("[data-progress]");
    if (!box) {
      return;
    }
    const total = document.querySelectorAll("[data-jump]").length;
    const done = document.querySelectorAll("[data-jump][data-done]").length;
    const label = box.querySelector("[data-progress-label]");
    if (label) {
      label.textContent = box.dataset.progressText.replace("{done}", String(done)).replace("{total}", String(total));
    }
    const bar = box.querySelector("[data-progress-bar]");
    if (bar) {
      bar.max = total;
      bar.value = done;
    }
  }

  /**
   * Puts line breaks in one form so texts compare equal whatever the browser sent.
   *
   * @param {string} text Text of a field.
   * @returns {string} Text with LF line breaks, without space at both ends.
   */
  function normalise(text) {
    return text.replace(/\r\n/g, "\n").trim();
  }

  /**
   * Writes the state of all items in the line at the top of the page.
   *
   * @returns {void}
   */
  function updateHeadline() {
    if (!headline) {
      return;
    }
    const order = ["locked", "conflict", "offline", "failed", "saving", "pending"];
    const state = order.find(function (name) {
      return items.some(function (item) { return item.state === name; });
    }) || "saved";
    headline.dataset.state = state;
    headline.querySelector("[data-status-text]").textContent = texts[state];
    headline.querySelector("i").className = "bi " + ICONS[state];
  }

  /**
   * One item of the minutes with its own save queue: one request at a time, always the newest text.
   *
   * @param {HTMLElement} element The article of the item.
   * @constructor
   */
  function MinuteItem(element) {
    this.element = element;
    this.form = element.querySelector("[data-minute-form]");
    this.area = this.form.querySelector("[data-result]");
    this.versionField = this.form.querySelector("[data-version-field]");
    this.statusLine = element.querySelector("[data-item-status]");
    this.conflictBox = this.form.querySelector("[data-conflict]");
    this.id = element.dataset.itemId;
    this.version = parseInt(element.dataset.version, 10);
    this.key = root.dataset.storagePrefix + ":" + this.id;
    this.serverResult = normalise(this.area.value);
    this.serverOutcome = this.outcome();
    this.state = "saved";
    this.dirty = false;
    this.busy = false;
    this.timer = null;
    this.retry = null;
    this.conflict = null;
    // Set after an answer that a repetition cannot change (403, 404, 422): nothing is sent until the text changes
    this.stopped = false;
    // Set once the server says that the minutes are closed: from then on nothing is kept or sent any more (#1038)
    this.closed = false;
    this.attempt = "";
    // Set by "Speichern und weiter": after the save has gone through, the next item without a result opens (#946)
    this.goNext = false;
    this.lockedBox = this.form.querySelector("[data-locked]");
    this.bind();
    this.restore();
  }

  MinuteItem.prototype = {
    /**
     * Reads the chosen outcome.
     *
     * @returns {string} open, done or deferred; empty when none is chosen.
     */
    outcome: function () {
      const chosen = this.form.querySelector("input[name=outcome]:checked");
      return chosen ? chosen.value : "";
    },

    /**
     * Describes what the form holds now, to tell whether a refused text changed.
     *
     * @returns {string} Text and outcome in one string.
     */
    signature: function () {
      return this.area.value + "\u0000" + this.outcome();
    },

    /**
     * Shows a state at the item and at the top of the page.
     *
     * @param {string} state One of the keys of the texts.
     * @returns {void}
     */
    show: function (state) {
      this.state = state;
      if (this.statusLine) {
        this.statusLine.textContent = state === "saved" ? "" : texts[state];
      }
      updateHeadline();
    },

    /**
     * Connects the fields of the item.
     *
     * @returns {void}
     */
    bind: function () {
      const self = this;
      this.area.addEventListener("input", function () { self.changed(false); });
      this.area.addEventListener("blur", function () { self.changed(true); });
      this.form.querySelectorAll("input[name=outcome]").forEach(function (radio) {
        radio.addEventListener("change", function () { self.changed(true); });
      });
      this.form.addEventListener("submit", function (event) {
        event.preventDefault();
        self.goNext = Boolean(event.submitter && event.submitter.hasAttribute("data-save-next"));
        self.dirty = true;
        self.stopped = false;
        self.send();
      });
      if (this.lockedBox) {
        // The text stays in the browser until the person has seen the hint
        this.lockedBox.querySelector("[data-locked-close]").addEventListener("click", function () {
          self.lockedBox.hidden = true;
          self.forget();
        });
      }
    },

    /**
     * Notes a change: keeps the text in the browser first, then saves after a pause or at once.
     *
     * @param {boolean} now Save without waiting (leaving the field, choosing an outcome).
     * @returns {void}
     */
    changed: function (now) {
      if (this.conflict || this.closed) {
        return;
      }
      const differs = normalise(this.area.value) !== this.serverResult || this.outcome() !== this.serverOutcome;
      if (!differs && !this.dirty) {
        return;
      }
      // After a refusal the same text is not sent again; leaving the field or a repeated click changes nothing
      if (this.stopped && this.attempt === this.signature()) {
        return;
      }
      this.dirty = true;
      this.stopped = false;
      this.keep();
      window.clearTimeout(this.timer);
      if (now) {
        this.send();
        return;
      }
      if (!this.busy && this.state !== "offline") {
        this.show("pending");
      }
      const self = this;
      this.timer = window.setTimeout(function () { self.send(); }, PAUSE_MS);
    },

    /**
     * Writes the unsaved text to localStorage, with the version it was written on.
     *
     * @returns {void}
     */
    keep: function () {
      try {
        window.localStorage.setItem(this.key, JSON.stringify({
          result: this.area.value, outcome: this.outcome(), version: this.version, saved: Date.now(),
        }));
      } catch (error) {
        // Storage full or blocked: saving to the server still works
      }
    },

    /**
     * Removes the kept text after the server has it.
     *
     * @returns {void}
     */
    forget: function () {
      try {
        window.localStorage.removeItem(this.key);
      } catch (error) {
        // nothing kept, nothing to remove
      }
    },

    /**
     * Takes up text that an earlier visit could not send and sends it now.
     *
     * @returns {void}
     */
    restore: function () {
      let kept = null;
      try {
        kept = JSON.parse(window.localStorage.getItem(this.key) || "null");
      } catch (error) {
        kept = null;
      }
      if (!kept || typeof kept.result !== "string") {
        return;
      }
      if (typeof kept.saved !== "number" || Date.now() - kept.saved > MAX_DRAFT_AGE_MS) {
        this.forget();
        return;
      }
      if (normalise(kept.result) === this.serverResult && (OUTCOMES.indexOf(kept.outcome) >= 0 ? kept.outcome : this.serverOutcome) === this.serverOutcome) {
        this.forget();
        return;
      }
      this.area.value = kept.result;
      // Only the three known values go into a selector, whatever the storage holds
      const keptOutcome = OUTCOMES.indexOf(kept.outcome) >= 0 ? kept.outcome : this.serverOutcome;
      const radio = this.form.querySelector("input[name=outcome][value=" + keptOutcome + "]");
      if (radio) {
        radio.checked = true;
      }
      // The text was written on the version of the kept note; a newer one on the server becomes a conflict
      this.version = Number.isInteger(kept.version) ? kept.version : this.version;
      this.dirty = true;
      this.show("offline");
      this.send();
    },

    /**
     * Sends the text to the server; later changes wait for the answer and go out in the next request.
     *
     * @returns {void}
     */
    send: function () {
      if (this.busy || !this.dirty || this.conflict || this.stopped || this.closed) {
        return;
      }
      const self = this;
      const sent = this.area.value;
      const sentOutcome = this.outcome();
      const body = new URLSearchParams();
      body.set("result", sent);
      body.set("outcome", sentOutcome);
      body.set("version", String(this.version));
      this.busy = true;
      this.attempt = this.signature();
      window.clearTimeout(this.timer);
      window.clearTimeout(this.retry);
      this.show("saving");
      fetch(this.form.action, {
        method: "POST",
        headers: {
          "Accept": "application/json",
          "Content-Type": "application/x-www-form-urlencoded",
          "X-CSRF-Token": root.dataset.csrf,
        },
        credentials: "same-origin",
        body: body.toString(),
      }).then(function (response) {
        return response.json().catch(function () { return {}; }).then(function (data) {
          self.busy = false;
          self.answered(response.status, data, sent, sentOutcome);
        });
      }).catch(function () {
        self.busy = false;
        self.failedToSend();
      });
    },

    /**
     * Handles the answer of the server.
     *
     * @param {number} status HTTP status.
     * @param {object} data Parsed JSON, empty when the body was no JSON.
     * @param {string} sent Text that was sent.
     * @param {string} sentOutcome Outcome that was sent.
     * @returns {void}
     */
    answered: function (status, data, sent, sentOutcome) {
      if (!(status === 200 && data.ok)) {
        this.goNext = false;
      }
      if (status === 200 && data.ok) {
        this.version = data.version;
        this.element.dataset.version = String(data.version);
        this.versionField.value = String(data.version);
        this.serverResult = normalise(sent);
        this.serverOutcome = sentOutcome;
        this.markDone();
        if (this.area.value !== sent || this.outcome() !== sentOutcome) {
          // Typed on while the request was out: send the newer text as well
          this.keep();
          this.send();
          return;
        }
        this.dirty = false;
        this.forget();
        this.show("saved");
        if (this.goNext) {
          this.goNext = false;
          this.advance();
        }
        return;
      }
      if (status === 409 && data.conflict) {
        this.showConflict(data.server, data.message);
        return;
      }
      if (status === 409 && data.locked) {
        // Keep the text visible and in the browser: the person copies it, then closes the hint
        this.keep();
        this.closed = true;
        this.area.readOnly = true;
        this.dirty = false;
        this.show("locked");
        if (this.lockedBox) {
          this.lockedBox.hidden = false;
        }
        return;
      }
      if (status >= 500) {
        this.failedToSend();
        return;
      }
      // 401, 403, 404, 422 and the like: sending again would give the same answer, so wait for the next change
      this.keep();
      this.stopped = true;
      this.show("failed");
      if (this.statusLine) {
        this.statusLine.textContent = typeof data.message === "string" && data.message ? data.message : texts.failed;
      }
    },

    /**
     * Keeps the text and tries again later: the network is gone or the server answered with an error of its own.
     *
     * @returns {void}
     */
    failedToSend: function () {
      this.goNext = false;
      this.keep();
      this.show("offline");
      const self = this;
      this.retry = window.setTimeout(function () { self.send(); }, RETRY_MS);
    },

    /**
     * Marks the item in the jump bar when it has a result and updates the progress above it.
     *
     * @returns {void}
     */
    markDone: function () {
      const link = document.querySelector("[data-jump='" + this.id + "']");
      if (!link) {
        return;
      }
      if (this.serverResult) {
        link.setAttribute("data-done", "");
      } else {
        link.removeAttribute("data-done");
      }
      showProgress();
    },

    /**
     * Opens the next item that has no result yet, else the one right after this one, else the closing section.
     *
     * @returns {void}
     */
    advance: function () {
      const index = items.indexOf(this);
      const later = items.slice(index + 1);
      const target = later.find(function (item) { return !item.serverResult; }) || later[0];
      if (!target) {
        const end = document.getElementById("abschluss");
        if (end) {
          end.scrollIntoView();
          if (window.history && window.history.replaceState) {
            window.history.replaceState(null, "", "#abschluss");
          }
        }
        return;
      }
      target.element.scrollIntoView();
      target.area.focus({ preventScroll: true });
      if (window.history && window.history.replaceState) {
        window.history.replaceState(null, "", "#item-" + target.id);
      }
    },

    /**
     * Shows the version of the server next to the own one and waits for a decision.
     *
     * @param {object} server Result, outcome, outcome_label and version of the server.
     * @param {string} message Text of the server.
     * @returns {void}
     */
    showConflict: function (server, message) {
      const self = this;
      this.conflict = server;
      this.area.readOnly = true;
      this.conflictBox.hidden = false;
      this.conflictBox.querySelector("[data-conflict-message]").textContent = message;
      this.conflictBox.querySelector("[data-conflict-server]").textContent =
        (server.result || "") + "\n— " + server.outcome_label;
      const label = this.form.querySelector("input[name=outcome]:checked");
      this.conflictBox.querySelector("[data-conflict-mine]").textContent =
        this.area.value + "\n— " + (label ? label.dataset.label : "");
      this.show("conflict");
      this.conflictBox.querySelector("[data-take-mine]").onclick = function () { self.takeMine(); };
      this.conflictBox.querySelector("[data-take-other]").onclick = function () { self.takeOther(); };
      this.conflictBox.querySelector("[data-take-mine]").focus();
    },

    /**
     * Closes the conflict box and lets the field be written again.
     *
     * @returns {void}
     */
    endConflict: function () {
      this.conflict = null;
      this.area.readOnly = false;
      this.conflictBox.hidden = true;
    },

    /**
     * Keeps the own text and saves it on top of the newer version, by choice of the user.
     *
     * @returns {void}
     */
    takeMine: function () {
      this.version = this.conflict.version;
      this.endConflict();
      this.dirty = true;
      this.keep();
      this.send();
    },

    /**
     * Drops the own text and shows the version of the server.
     *
     * @returns {void}
     */
    takeOther: function () {
      const server = this.conflict;
      this.endConflict();
      this.area.value = server.result || "";
      const radio = this.form.querySelector("input[name=outcome][value=" + server.outcome + "]");
      if (radio) {
        radio.checked = true;
      }
      this.version = server.version;
      this.element.dataset.version = String(server.version);
      this.versionField.value = String(server.version);
      this.serverResult = normalise(this.area.value);
      this.serverOutcome = server.outcome;
      this.dirty = false;
      this.forget();
      this.markDone();
      this.show("saved");
    },
  };

  document.querySelectorAll("[data-minute-item]").forEach(function (element) {
    if (element.querySelector("[data-minute-form]")) {
      items.push(new MinuteItem(element));
    }
  });

  // Back online: send everything that waits
  window.addEventListener("online", function () {
    items.forEach(function (item) { item.send(); });
  });
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "hidden") {
      items.forEach(function (item) { item.send(); });
    }
  });

  // --- Attendance: a button saves at once, without reloading the page ---
  document.querySelectorAll("[data-attendance-form]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      const button = event.submitter;
      if (!button || !button.name) {
        return;
      }
      event.preventDefault();
      const body = new URLSearchParams(new FormData(form));
      body.set(button.name, button.value);
      fetch(form.action, {
        method: "POST",
        headers: {
          "Accept": "application/json",
          "Content-Type": "application/x-www-form-urlencoded",
          "X-CSRF-Token": root.dataset.csrf,
        },
        credentials: "same-origin",
        body: body.toString(),
      }).then(function (response) {
        return response.json().catch(function () { return {}; }).then(function (data) {
          if (!response.ok || !data.ok) {
            throw new Error(data.message || "failed");
          }
          if (data.removed) {
            form.closest("[data-attendance-row]").remove();
            return;
          }
          form.querySelectorAll("[data-choice]").forEach(function (choice) {
            const chosen = choice === button;
            choice.setAttribute("aria-pressed", chosen ? "true" : "false");
            choice.classList.toggle("btn-primary", chosen);
            choice.classList.toggle("btn-outline-secondary", !chosen);
          });
        }).then(function () {
          // The header "beschlussfähig" (htmx, #754) reloads itself on this event
          document.body.dispatchEvent(new CustomEvent("attendance-changed"));
        });
      }).catch(function () {
        if (headline) {
          headline.dataset.state = "failed";
          headline.querySelector("[data-status-text]").textContent = texts.failed;
          headline.querySelector("i").className = "bi " + ICONS.failed;
        }
      });
    });
  });
})();
