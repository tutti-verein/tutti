// SPDX-License-Identifier: AGPL-3.0-or-later
// Lists of values of the inventory (#485): chips on the page "Kategorien" and the
// selects with "Andere…" in the item form. Without JavaScript both still work: the buttons of
// the chips send the form, and the text field next to a select is always visible.
(function () {
  "use strict";

  // Value of the option "Andere…" in the selects of the item form
  const OTHER = "__other__";

  /**
   * Splits the text of the input of a list into values, separated by commas, semicolons or lines.
   *
   * @param {string} text Text typed into the input.
   * @returns {string[]} The values without surrounding spaces, without empty ones.
   */
  function split(text) {
    return text
      .split(/[,;\n]+/)
      .map(function (part) {
        return part.trim();
      })
      .filter(Boolean);
  }

  /**
   * Builds one chip with its hidden field and its button ×.
   *
   * @param {string} name Name of the hidden field, opt_<key>.
   * @param {string} value The value.
   * @returns {HTMLLIElement} The chip.
   */
  function chip(name, value) {
    const item = document.createElement("li");
    item.className = "nw-tag";
    const hidden = document.createElement("input");
    hidden.type = "hidden";
    hidden.name = name;
    hidden.value = value;
    const text = document.createElement("span");
    text.textContent = value;
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "nw-tag-remove";
    remove.setAttribute("aria-label", "„" + value + "“ entfernen");
    const icon = document.createElement("i");
    icon.className = "bi bi-x-lg";
    icon.setAttribute("aria-hidden", "true");
    remove.appendChild(icon);
    item.append(hidden, text, remove);
    return item;
  }

  /**
   * Adds the values typed into the input of an editor as chips, each once whatever the case.
   *
   * @param {HTMLElement} editor Element with data-tag-editor.
   * @returns {void}
   */
  function add(editor) {
    const input = editor.querySelector("input[name^='new_']");
    const list = editor.querySelector(".nw-tag-list");
    const name = editor.dataset.tagName;
    const max = Number(editor.dataset.tagMax || "100");
    const seen = new Set(
      Array.from(list.querySelectorAll("input[type=hidden]")).map(function (field) {
        return field.value.toLowerCase();
      })
    );
    const rest = [];
    split(input.value).forEach(function (value) {
      if (value.length > max) {
        rest.push(value);
      } else if (!seen.has(value.toLowerCase())) {
        seen.add(value.toLowerCase());
        list.appendChild(chip(name, value));
      }
    });
    // A value that is too long stays in the input, the server names the problem on saving
    input.value = rest.join(", ");
    input.focus();
  }

  /**
   * Wires the editors of the page: × removes a chip, "Hinzufügen" and Enter add values.
   *
   * @returns {void}
   */
  function wireEditors() {
    document.querySelectorAll("[data-tag-editor]").forEach(function (editor) {
      const button = editor.querySelector("[data-tag-add]");
      if (button) {
        button.type = "button";
        button.hidden = false;
        button.addEventListener("click", function () {
          add(editor);
        });
      }
      const input = editor.querySelector("input[name^='new_']");
      if (input) {
        input.addEventListener("keydown", function (event) {
          if (event.key === "Enter") {
            event.preventDefault();
            add(editor);
          }
        });
      }
      editor.addEventListener("click", function (event) {
        const remove = event.target.closest(".nw-tag-remove");
        if (remove && editor.contains(remove)) {
          event.preventDefault();
          const item = remove.closest(".nw-tag");
          if (item) {
            item.remove();
          }
          if (input) {
            input.focus();
          }
        }
      });
    });
  }

  /**
   * Shows the text field of a select with "Andere…" only while that option is chosen.
   *
   * @param {HTMLSelectElement} select Select with data-other-field.
   * @returns {void}
   */
  function syncOther(select) {
    const box = document.getElementById(select.dataset.otherField);
    if (!box) {
      return;
    }
    const other = select.value === OTHER;
    box.hidden = !other;
    const input = box.querySelector("input");
    if (input && !other) {
      // A hidden text would win over the chosen value on saving
      input.value = "";
    }
  }

  /**
   * Prepares the selects of listed fields inside an element, also after htmx swapped them in.
   *
   * @param {ParentNode} root Element to look in.
   * @returns {void}
   */
  function wireSelects(root) {
    root.querySelectorAll("select[data-other-field]").forEach(function (select) {
      const box = document.getElementById(select.dataset.otherField);
      const input = box ? box.querySelector("input") : null;
      // A value typed before stays chosen as "Andere…"
      if (input && input.value.trim()) {
        select.value = OTHER;
      }
      syncOther(select);
    });
  }

  document.addEventListener("change", function (event) {
    const select = event.target.closest && event.target.closest("select[data-other-field]");
    if (select) {
      syncOther(select);
      if (select.value === OTHER) {
        const box = document.getElementById(select.dataset.otherField);
        const input = box ? box.querySelector("input") : null;
        if (input) {
          input.focus();
        }
      }
    }
  });

  document.addEventListener("htmx:load", function (event) {
    wireSelects(event.target);
  });

  document.addEventListener("DOMContentLoaded", function () {
    wireEditors();
    wireSelects(document);
  });
})();
