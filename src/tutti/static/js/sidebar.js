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
    root.setAttribute("data-nw-drawer", open ? "open" : "closed");
    document.querySelectorAll("[data-nw-drawer-open]").forEach(function (button) {
      button.setAttribute("aria-expanded", open ? "true" : "false");
    });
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
   * Scrolls the active tab of a tab row (the areas of the inventory, #466) into view. On phones
   * the row scrolls sideways and a tab further right would otherwise be cut off.
   */
  function showActiveTab() {
    var active = document.querySelector(".nw-area-tabs [aria-current='page']");
    if (active && active.scrollIntoView) {
      active.scrollIntoView({ block: "nearest", inline: "nearest" });
    }
  }
  document.addEventListener("DOMContentLoaded", showActiveTab);
  // Fonts and icons widen the tabs after DOMContentLoaded, so the tab is placed again once loaded.
  window.addEventListener("load", showActiveTab);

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
