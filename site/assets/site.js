/* The page menu: groups that open on a click, and a menu button on narrow screens. Then links into folded sections. */
(function () {
  var nav = document.getElementById("site-nav");
  var menu = document.querySelector(".menu-button");
  if (!nav || !menu) return;
  var groups = Array.prototype.slice.call(nav.querySelectorAll(".group > button"));
  function closeGroups(except) {
    groups.forEach(function (b) { if (b !== except) b.setAttribute("aria-expanded", "false"); });
  }
  groups.forEach(function (b) {
    b.addEventListener("click", function () {
      var open = b.getAttribute("aria-expanded") === "true";
      closeGroups(b);
      b.setAttribute("aria-expanded", String(!open));
    });
  });
  function setMenu(open) {
    menu.setAttribute("aria-expanded", String(open));
    nav.classList.toggle("open", open);
  }
  menu.addEventListener("click", function () { setMenu(menu.getAttribute("aria-expanded") !== "true"); });
  document.addEventListener("click", function (event) { if (!event.target.closest(".group")) closeGroups(); });
  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape") return;
    closeGroups();
    if (menu.getAttribute("aria-expanded") === "true") { setMenu(false); menu.focus(); }
  });
})();

/* A link to something inside a folded section opens that section first. */
(function () {
  function reveal() {
    var id = decodeURIComponent(location.hash.slice(1));
    var target = id && document.getElementById(id);
    if (!target) return;
    var box = target.closest("details");
    var opened = false;
    while (box) {
      if (!box.open) { box.open = true; opened = true; }
      box = box.parentElement && box.parentElement.closest("details");
    }
    if (opened) target.scrollIntoView();
  }
  window.addEventListener("hashchange", reveal);
  reveal();
})();

/* A table wider than the screen says so above it. */
(function () {
  if (!window.ResizeObserver) return;
  function mark(wrap) {
    var note = wrap.previousElementSibling;
    if (!note || !note.classList.contains("sideways")) {
      note = document.createElement("p");
      note.className = "note sideways";
      note.textContent = "Scroll the table sideways for more columns.";
      wrap.parentNode.insertBefore(note, wrap);
    }
    note.hidden = wrap.scrollWidth <= wrap.clientWidth + 4;
  }
  var watch = new ResizeObserver(function (entries) {
    entries.forEach(function (entry) { mark(entry.target.closest(".table-wrap")); });
  });
  document.querySelectorAll(".table-wrap").forEach(function (wrap) {
    watch.observe(wrap);
    if (wrap.firstElementChild) watch.observe(wrap.firstElementChild);
  });
})();
