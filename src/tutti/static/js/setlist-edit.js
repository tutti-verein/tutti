// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * Edit mode of a setlist (setlists/edit.html).
 *
 * All changes stay in the page until "Speichern" posts the whole form: lines are reordered by
 * dragging (SortableJS) or with the arrow buttons, removed, and added from the search results
 * or as headings. The form order is the setlist order, so nothing else has to be tracked.
 * Leaving the page with unsaved changes asks first.
 */
(function () {
  "use strict";

  const form = document.querySelector("[data-setlist-edit]");
  if (!form) {
    return;
  }
  const list = form.querySelector("[data-edit-entries]");
  const emptyHint = form.querySelector("[data-empty-entries]");
  const unsavedHint = form.querySelector("[data-unsaved-hint]");
  const count = form.querySelector("[data-entry-count]");
  // Folders ("Mappen") list each score set only once; the server checks as well
  const uniquePieces = form.hasAttribute("data-unique-pieces");
  let dirty = false;

  /**
   * Remembers that something changed and shows the hint next to "Speichern".
   */
  function markDirty() {
    dirty = true;
    unsavedHint.hidden = false;
  }

  /**
   * Numbers the pieces like the display mode does and updates the counter and empty hint.
   */
  function refresh() {
    let number = 0;
    const entries = list.querySelectorAll("[data-entry]");
    for (const entry of entries) {
      const label = entry.querySelector("[data-entry-number]");
      if (label) {
        number += 1;
        label.textContent = number + ". ";
      }
    }
    // The template translates both texts: data-label-one and data-label-many with %(count)s
    const one = count.dataset.labelOne || "1 Stück";
    const many = count.dataset.labelMany || "%(count)s Stücke";
    count.textContent = number === 1 ? one : many.replace("%(count)s", number);
    emptyHint.hidden = entries.length > 0;
  }

  /**
   * Creates a new line from one of the templates at the end of the page.
   *
   * @param {string} kind - "piece" or "heading".
   * @returns {HTMLElement} The line, not yet inserted.
   */
  function fromTemplate(kind) {
    const template = document.querySelector('template[data-template="' + kind + '"]');
    return template.content.firstElementChild.cloneNode(true);
  }

  /**
   * Appends a line, scrolls it into view and marks the form as changed.
   *
   * @param {HTMLElement} entry - Line to append.
   */
  function append(entry) {
    list.appendChild(entry);
    refresh();
    markDirty();
    entry.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }

  /**
   * Finds an already listed piece line by its score set id.
   *
   * @param {string} id - Score set id.
   * @returns {HTMLElement|null} The line or null.
   */
  function findPiece(id) {
    for (const input of list.querySelectorAll('input[name="entry_kind"][value="piece"] ~ [data-entry-value]')) {
      if (input.value === id) {
        return input.closest("[data-entry]");
      }
    }
    return null;
  }

  /**
   * Scrolls to a line and highlights it briefly (folders list each piece only once).
   *
   * @param {HTMLElement} entry - Line to show.
   */
  function highlight(entry) {
    entry.scrollIntoView({ block: "center", behavior: "smooth" });
    entry.classList.add("nw-entry-flash");
    window.setTimeout(() => entry.classList.remove("nw-entry-flash"), 1800);
  }

  document.addEventListener("click", (event) => {
    const addPiece = event.target.closest("[data-add-piece]");
    if (addPiece) {
      if (uniquePieces) {
        const existing = findPiece(addPiece.dataset.id);
        if (existing) {
          highlight(existing);
          return;
        }
      }
      const entry = fromTemplate("piece");
      entry.querySelector("[data-entry-value]").value = addPiece.dataset.id;
      entry.querySelector("[data-entry-title]").textContent = addPiece.dataset.title;
      entry.querySelector("[data-entry-subtitle]").textContent = addPiece.dataset.subtitle;
      append(entry);
      return;
    }
    if (event.target.closest("[data-add-heading]")) {
      const input = document.querySelector("[data-new-heading]");
      const text = input.value.trim();
      if (!text) {
        input.focus();
        return;
      }
      const entry = fromTemplate("heading");
      entry.querySelector("[data-entry-value]").value = text;
      input.value = "";
      append(entry);
      return;
    }
    const entry = event.target.closest("[data-entry]");
    if (!entry) {
      return;
    }
    if (event.target.closest("[data-remove]")) {
      entry.remove();
      refresh();
      markDirty();
      return;
    }
    const move = event.target.closest("[data-move]");
    if (move) {
      const sibling = move.dataset.move === "up" ? entry.previousElementSibling : entry.nextElementSibling;
      if (sibling) {
        if (move.dataset.move === "up") {
          sibling.before(entry);
        } else {
          sibling.after(entry);
        }
        move.focus();
        refresh();
        markDirty();
      }
    }
  });

  // Enter in the heading field adds the heading instead of saving the setlist
  document.querySelector("[data-new-heading]").addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      document.querySelector("[data-add-heading]").click();
    }
  });

  form.addEventListener("input", markDirty);
  form.addEventListener("change", markDirty);
  form.addEventListener("submit", () => {
    dirty = false;
  });
  window.addEventListener("beforeunload", (event) => {
    if (dirty) {
      // Browsers show their own text; setting returnValue is what triggers the question
      event.preventDefault();
      event.returnValue = "";
    }
  });

  Sortable.create(list, {
    handle: "[data-drag-handle]",
    animation: 150,
    onEnd() {
      refresh();
      markDirty();
    },
  });
  refresh();
  // A save the server refused comes back with its changes, they are not stored yet
  if (form.hasAttribute("data-unsaved")) {
    markDirty();
  }
})();
