// Context menus ---------------------------------------------------------------

let menuEl = null;
let menuClosed = { el: null, at: 0 };

// With refocus, focus goes back to the button that opened the menu, so keyboard users keep their place.
function closeMenu(refocus = false) {
  if (!menuEl) return;
  const hadFocus = menuEl.contains(document.activeElement);
  menuEl.remove();
  menuEl = null;
  const target = document.querySelector(".menu-target");
  menuClosed = { el: target, at: Date.now() };
  for (const el of document.querySelectorAll(".menu-target")) {
    el.classList.remove("menu-target");
    if (el.matches(".edge")) markEdge(el);
    if (el.hasAttribute("aria-expanded")) el.setAttribute("aria-expanded", "false");
  }
  if (ui.link) { ui.link = null; applyFocus(); }
  if (refocus && hadFocus && target && target.isConnected && target.matches("button")) target.focus({ preventScroll: true });
}

// Items are { label, icon, run, danger }, { head }, { node } or "sep". With alignRight, x is the menu's right edge.
// A "dialog" holds other controls than menu items: Tab moves between them instead of closing it.
function openMenu(x, y, items, target, { alignRight = false, role = "menu", label = null, cls = "" } = {}) {
  closeMenu();
  const list = items.filter(Boolean).filter((it, i, all) => !(it === "sep" && (i === 0 || i === all.length - 1 || all[i - 1] === "sep")));
  menuEl = h("div", { class: `ctx-menu ${cls}`.trim(), role, tabindex: "-1", "aria-label": label }, list.map((it) => {
    if (it === "sep") return h("div", { class: "sep", role: "separator" });
    if (it.head) return h("div", { class: "ctx-head" }, it.head);
    if (it.node) return it.node;
    // Items with `checked` are choices, and say which one is current.
    const role = it.checked == null ? "menuitem" : "menuitemradio", checked = it.checked == null ? null : String(it.checked);
    if (it.href) {
      const go = (e) => { if (e.button || e.ctrlKey || e.metaKey || e.shiftKey) return; e.preventDefault(); closeMenu(); it.run(); };
      return h("a", { role, "aria-checked": checked, class: "item", href: it.href, onclick: go }, icon(it.icon), h("span", { class: "lbl" }, it.label));
    }
    return h("button", { role, "aria-checked": checked, class: it.danger ? "danger" : null, onclick: () => { closeMenu(true); it.run(); } }, icon(it.icon), h("span", { class: "lbl" }, it.label));
  }));
  menuEl.addEventListener("keydown", (e) => {
    e.stopPropagation();
    const controls = [...menuEl.querySelectorAll("button:not([disabled]), input, a[href]")];
    const n = controls.length, i = controls.indexOf(document.activeElement);
    const move = (d) => { e.preventDefault(); if (n) controls[i < 0 ? (d > 0 ? 0 : n - 1) : (i + d + n) % n].focus(); };
    if (e.key === "Escape") { e.preventDefault(); closeMenu(true); }
    else if (e.key === "Tab") { if (role === "menu") closeMenu(true); else move(e.shiftKey ? -1 : 1); }
    else if ((e.key === "ArrowDown" || e.key === "ArrowUp") && document.activeElement.type !== "range") move(e.key === "ArrowDown" ? 1 : -1);
  });
  menuEl.addEventListener("contextmenu", (e) => e.preventDefault());
  document.body.append(menuEl);
  // Offset sizes leave out the scale of the opening animation.
  const r = { width: menuEl.offsetWidth, height: menuEl.offsetHeight };
  menuEl.style.left = `${Math.max(4, Math.min(alignRight ? x - r.width : x, innerWidth - r.width - 4))}px`;
  menuEl.style.top = `${Math.max(4, Math.min(y, innerHeight - r.height - 4))}px`;
  if (target) {
    target.classList.add("menu-target");
    if (target.hasAttribute("aria-haspopup")) target.setAttribute("aria-expanded", "true");
  }
  menuEl.focus({ preventScroll: true });
}

// A menu under a button. Pressing the button again closes it, since the press already closed the menu.
function dropdown(btn, items, { alignRight = false, cls = "", gap = 6, role = "menu", label = null } = {}) {
  if (menuClosed.el === btn && Date.now() - menuClosed.at < 400) return;
  const r = btn.getBoundingClientRect();
  openMenu(alignRight ? r.right : r.left, r.bottom + gap, items, btn, { alignRight, role, label, cls });
}

