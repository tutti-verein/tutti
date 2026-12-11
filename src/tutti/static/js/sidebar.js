// SPDX-License-Identifier: AGPL-3.0-or-later
// Sidebar (prototype): expanded or collapsed to an icon rail on tablet and desktop, an off-canvas
// drawer on phones. The state lives in two attributes on <html> (data-nw-sidebar, data-nw-drawer)
// that the CSS reads. Loaded without defer in the head, so the first paint already has the right
// width and nothing jumps. From 1200 px (desktop) the sidebar is fixed and always expanded. Below
// (iPad) it starts as the icon rail and can be expanded, that choice is kept in localStorage. On
// phones the CSS hides it behind the menu button.
(function () {
  "use strict";

  var KEY = "nw-sidebar";
  var root = document.documentElement;
  var wide = window.matchMedia("(min-width: 1200px)");

  /**
   * Reads the stored choice of the user.
   *
   * @returns {?string} "expanded", "collapsed" or null when the user never chose.
   */
  function stored() {
    try {
      var value = window.localStorage.getItem(KEY);
      return value === "expanded" || value === "collapsed" ? value : null;
    } catch (error) {
      return null;
    }
  }

  /**
   * Sets the state of the sidebar: fixed and expanded on desktop, below that the stored choice
   * of the user or the icon rail.
   */
  function apply() {
    root.setAttribute("data-nw-sidebar", wide.matches ? "expanded" : stored() || "collapsed");
  }

  /**
   * Opens or closes the drawer of a phone and keeps the buttons in sync.
   *
   * @param {boolean} open Whether the drawer is open afterwards.
   */
  function drawer(open) {
    var side = document.getElementById("nw-sidebar");
    var wasInside = !open && side && side.contains(document.activeElement);
    root.setAttribute("data-nw-drawer", open ? "open" : "closed");
    document.querySelectorAll("[data-nw-drawer-open]").forEach(function (button) {
      button.setAttribute("aria-expanded", open ? "true" : "false");
    });
    // The closed drawer is visibility: hidden (CSS, #741): move focus in on open, back to the menu button on close
    if (open) {
      var close = side && side.querySelector("[data-nw-drawer-close]");
      if (close && close.offsetParent !== null) {
        close.focus();
      }
    } else if (wasInside) {
      var opener = document.querySelector("[data-nw-drawer-open]");
      if (opener) {
        opener.focus();
      }
    }
  }

  /**
   * Shows the full name of the user when it fits and "M. Nachname" when it does not. What is
   * still too long ends with an ellipsis through the CSS. Without JavaScript the full name
   * stays and is cut by the CSS.
   *
   * @param {HTMLElement} element Name element with data-nw-name-full and data-nw-name-short.
   */
  function fitName(element) {
    element.textContent = element.getAttribute("data-nw-name-full");
    var short = element.getAttribute("data-nw-name-short");
    if (short && element.scrollWidth > element.clientWidth) {
      element.textContent = short;
    }
  }

  /**
   * Fits every name and measures again whenever the width of a name changes (sidebar expands,
   * window resizes, fonts arrive).
   */
  function watchNames() {
    document.querySelectorAll("[data-nw-name-full]").forEach(function (element) {
      fitName(element);
      if (window.ResizeObserver) {
        new ResizeObserver(function () { fitName(element); }).observe(element);
      }
    });
  }
  document.addEventListener("DOMContentLoaded", watchNames);

  /**
   * Scrolls the active entry into view inside the scrolling part of the sidebar (the sections of
   * the administration can be longer than a low screen), without moving the page.
   */
  function showActiveEntry() {
    var active = document.querySelector(".nw-sidebar-body [aria-current='page']");
    if (active && active.scrollIntoView) {
      active.scrollIntoView({ block: "nearest" });
    }
  }
  document.addEventListener("DOMContentLoaded", showActiveEntry);

  /**
   * Centres the active tab of a tab row (areas of the inventory #466, days of a shift plan #650) inside the row.
   * Only the row scrolls sideways: the scroll position is set directly, so the page never moves vertically.
   */
  function showActiveTab() {
    var active = document.querySelector(".nw-area-tabs [aria-current='page']");
    var row = active && active.closest(".nw-area-tabs");
    if (row && row.scrollWidth > row.clientWidth) {
      // Measured against the row itself, independent of which ancestor is positioned
      var offset = active.getBoundingClientRect().left - row.getBoundingClientRect().left + row.scrollLeft;
      var target = offset - (row.clientWidth - active.offsetWidth) / 2;
      row.scrollLeft = Math.max(0, target);
    }
  }

  /** Scroll containers that fade at an edge with more content: the day strip and tables marked nw-fade-scroll. */
  var FADE_SELECTOR = ".nw-area-tabs, .nw-fade-scroll";

  /**
   * Marks every overflowing scroll container (FADE_SELECTOR) with nw-fade-start / nw-fade-end while more
   * content lies beyond the left / right edge, so the CSS can fade that edge and hint that it scrolls (#650). Containers that fit get no class.
   */
  function updateTabFades() {
    var rows = document.querySelectorAll(FADE_SELECTOR);
    for (var i = 0; i < rows.length; i++) {
      var row = rows[i];
      var max = row.scrollWidth - row.clientWidth;
      row.classList.toggle("nw-fade-start", max > 1 && row.scrollLeft > 1);
      row.classList.toggle("nw-fade-end", max > 1 && row.scrollLeft < max - 1);
      if (!row.hasAttribute("data-nw-fade-bound")) {
        row.setAttribute("data-nw-fade-bound", "");
        row.addEventListener("scroll", updateTabFades, { passive: true });
      }
    }
  }

  /** Places the active tab and refreshes the fades; runs on load and after htmx swapped new content in. */
  function initTabs() {
    showActiveTab();
    updateTabFades();
  }
  document.addEventListener("DOMContentLoaded", initTabs);
  // Fonts and icons widen the tabs after DOMContentLoaded, so the tab is placed again once loaded.
  window.addEventListener("load", initTabs);
  window.addEventListener("resize", updateTabFades);
  document.addEventListener("htmx:afterSwap", initTabs);

  apply();
  drawer(false);
  if (wide.addEventListener) {
    wide.addEventListener("change", apply);
  }

  document.addEventListener("click", function (event) {
    var target = event.target.closest ? event.target : event.target.parentElement;
    if (!target) {
      return;
    }
    if (target.closest("[data-nw-sidebar-toggle]")) {
      var next = root.getAttribute("data-nw-sidebar") === "collapsed" ? "expanded" : "collapsed";
      root.setAttribute("data-nw-sidebar", next);
      try {
        window.localStorage.setItem(KEY, next);
      } catch (error) {
        // Private window: the choice only lasts for this page
      }
    } else if (target.closest("[data-nw-drawer-open]")) {
      drawer(true);
    } else if (target.closest("[data-nw-drawer-close]")) {
      drawer(false);
    }
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      drawer(false);
    }
  });
})();
