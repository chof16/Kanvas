// Board view ---------------------------------------------------------------

function renderKanban() {
  const columns = VIEW_STATES.filter((s) => !(prefs.hideDone && s === "done") && (!ui.states.size || ui.states.has(s)));
  const tasks = boardOrder(board).filter(matches);
  $("#kanban").replaceChildren(...columns.map((s) => {
    const items = tasks.filter((t) => vstate(t) === s);
    const head = h("div", { class: "col-head" }, h("span", { class: "dot" }), LABEL[s], h("span", { class: "count" }, items.length));
    if (s === "proposed" && items.length && !store.readOnly) {
      head.append(h("button", { title: "Approve every proposal in this column", onclick: () => approveAll(items) }, icon("check"), "Approve all"));
    }
    const body = h("div", { class: "col-body", role: items.length ? "listbox" : null, "aria-label": items.length ? LABEL[s] : null },
      items.length ? items.map(kanbanCard) : h("div", { class: "col-empty" }, s === "blocked" ? "Nothing is blocked" : "Empty"));
    return acceptDrops(h("div", { class: `col s-${s}`, "data-state": s }, head, body), s);
  }));
  renderColTabs(columns, tasks);
  markPress();
}

// Columns, and on phones the states in the row above them, take the cards a mouse drags there.
function acceptDrops(el, s) {
  if (store.readOnly) return el;
  el.addEventListener("dragover", (e) => { if (e.dataTransfer.types.includes("text/kanvas-id")) { e.preventDefault(); el.classList.add("drop"); } });
  el.addEventListener("dragleave", (e) => { if (!el.contains(e.relatedTarget)) el.classList.remove("drop"); });
  el.addEventListener("drop", (e) => {
    e.preventDefault();
    el.classList.remove("drop");
    dropCard(e.dataTransfer.getData("text/kanvas-id"), s);
  });
  return el;
}

// A card dropped on the column of state `s`, by mouse, finger or pen. The Blocked column stands for To do.
function dropCard(id, s) {
  const t = get(id), target = s === "blocked" ? "todo" : s;
  if (t && t.state !== target) commit(ops.state(t.id, seenOf(t), target));
}

// The column that takes up most of the board's width on screen, the first of equals, or the last column once
// the board is scrolled to its end. An index into `spans` ([left, right] pairs), or -1 when none shows.
function columnInView(spans, from, to, atEnd = false) {
  if (atEnd && spans.length) return spans.length - 1;
  let best = -1, most = 0;
  spans.forEach(([left, right], i) => {
    const seen = Math.min(right, to) - Math.max(left, from);
    if (seen > most) { best = i; most = seen; }
  });
  return best;
}

// The row of states above the columns on phones. A tap scrolls to that column, and the row marks it
// from the start, while the scroll passes the columns between.
let colAim = null;

function renderColTabs(columns, tasks) {
  const count = (s) => tasks.filter((t) => vstate(t) === s).length;
  const tab = (s, n, mark, props) => h("button", { class: `s-${s}${n ? "" : " zero"}`, ...props },
    h("span", { class: "n" }, mark, h("b", {}, n)), h("span", { class: "lbl" }, LABEL[s]));
  const tabs = columns.map((s) => acceptDrops(tab(s, count(s), h("span", { class: "dot" }), { "data-state": s, "aria-label": `${LABEL[s]}: ${count(s)}`, onclick: () => showColumn(s) }), s));
  if (prefs.hideDone && (!ui.states.size || ui.states.has("done"))) {
    const n = count("done");
    tabs.push(tab("done", n, icon("eye-off"), { class: "s-done off", "aria-label": `Done: ${n} hidden. Show finished tasks`, onclick: () => { toggleDone(); showColumn("done"); } }));
  }
  $("#col-tabs").replaceChildren(...tabs);
  markColumn();
}

function showColumn(s) {
  const kb = $("#kanban"), col = kb.querySelector(`.col[data-state="${s}"]`);
  if (!col) return;
  colAim = s;
  const smooth = !matchMedia("(prefers-reduced-motion: reduce)").matches;
  kb.scrollTo({ left: col.offsetLeft - (parseFloat(getComputedStyle(kb).scrollPaddingLeft) || 0), behavior: smooth ? "smooth" : "auto" });
  markColumn();
}

function markColumn() {
  const kb = $("#kanban"), r = kb.getBoundingClientRect(), cols = [...kb.children];
  const atEnd = kb.scrollLeft > 0 && kb.scrollLeft >= kb.scrollWidth - kb.clientWidth - 1;
  const i = columnInView(cols.map((c) => { const b = c.getBoundingClientRect(); return [b.left, b.right]; }), r.left, r.right, atEnd);
  const cur = i < 0 ? null : cols[i].dataset.state;
  if (cur === colAim) colAim = null;
  for (const tab of $("#col-tabs").children) {
    const on = !!tab.dataset.state && tab.dataset.state === (colAim || cur);
    tab.classList.toggle("on", on);
    if (on) tab.setAttribute("aria-current", "true");
    else tab.removeAttribute("aria-current");
  }
}

function kanbanCard(t) {
  const vs = vstate(t), g = groupOf(t), asking = !!openQuestion(t);
  const el = h("div", {
    class: `kcard s-${vs}${asking ? " asking" : ""}${same(ui.selected, t.id) ? " sel" : ""}${multi.has(key(t.id)) ? " multi-on" : ""}`, "data-id": t.id, draggable: store.readOnly ? null : "true",
    role: "option", "aria-label": cardName(t),
    onclick: (e) => (picking ? pickToggle(t.id) : multiClick(e) ? toggleMulti(t.id) : select(t.id)),
  },
  h("div", { class: "card-head" }, h("span", { class: "cid" }, t.id), h("span", { class: "head-end" }, yoloTag(t),
    asking ? h("span", { class: "badge" }, "Waiting for you") : null,
    g ? h("span", { class: "gchip", title: g.name }, groupTag(groupColor(g)), h("span", {}, g.name)) : null)),
  h("div", { class: "card-title" }, t.title),
  cardFoot(t));
  el.addEventListener("dragstart", (e) => { e.dataTransfer.setData("text/kanvas-id", t.id); e.dataTransfer.effectAllowed = "move"; el.classList.add("dragging"); });
  el.addEventListener("dragend", () => el.classList.remove("dragging"));
  return el;
}

// Touch and pen, which HTML5 drag and drop leaves out: a card held still lifts, then drags to a column, or on
// a phone to a state in the row above the columns. Let go where it lifted, it opens the card's menu. A finger
// that moves sooner scrolls the board, and a tap opens the card.
let cardPress = null; // { id, pointerId, x, y: where it pressed, cx, cy: where it is, lifted, ghost, over, edge }
const EDGE = 32; // a lifted card this close to the board's side scrolls the board a column at a time
const DRAG_SLOP = 16; // a thumb rolls this far as it lets go, which still opens the menu

const kanbanCardEl = (id) => [...document.querySelectorAll("#kanban .kcard")].find((el) => same(el.dataset.id, id));

// The card under the finger may be drawn anew by a render while it is held.
function markPress() {
  const p = cardPress, el = p && kanbanCardEl(p.id);
  if (!el) return;
  el.draggable = false;
  el.classList.toggle("lifted", p.lifted && !p.ghost);
  el.classList.toggle("dragging", !!p.ghost);
  if (p.ghost) {
    if (p.over) p.over.classList.remove("drop");
    p.over = null;
    dragOver(p);
  }
}

function endPress() {
  const p = cardPress;
  if (!p) return null;
  cardPress = null;
  clearTimeout(p.timer);
  clearTimeout(p.edgeTimer);
  if (p.ghost) p.ghost.remove();
  if (p.over) p.over.classList.remove("drop");
  const el = kanbanCardEl(p.id);
  if (el) { el.draggable = true; el.classList.remove("lifted", "dragging"); }
  return p;
}

function dragOver(p) {
  const el = document.elementFromPoint(p.cx, p.cy), target = el && el.closest("#kanban .col[data-state], #col-tabs [data-state]");
  if (target === p.over) return;
  if (p.over) p.over.classList.remove("drop");
  if (target) target.classList.add("drop");
  p.over = target;
}

function setupBoardInput() {
  const kb = $("#kanban");
  kb.addEventListener("scroll", () => { markColumn(); if (cardPress && cardPress.ghost) dragOver(cardPress); }, { passive: true });
  // A finger or a wheel on the board takes over from a scroll the row started.
  for (const type of ["pointerdown", "wheel"]) kb.addEventListener(type, () => { colAim = null; }, { passive: true });
  window.addEventListener("resize", markColumn);

  // Some browsers follow a long press with a click, which would open the card, or press the menu item that
  // opened under the finger.
  let swallowUntil = 0;
  document.addEventListener("click", (e) => { if (Date.now() < swallowUntil) { swallowUntil = 0; e.stopPropagation(); e.preventDefault(); } }, true);
  document.addEventListener("pointerdown", () => { swallowUntil = 0; }, true);
  kb.addEventListener("pointerdown", (e) => {
    const el = e.target.closest(".kcard");
    if (!e.isPrimary || e.pointerType === "mouse" || !el || store.readOnly || picking || e.target.closest("button, a")) return;
    endPress();
    cardPress = { id: el.dataset.id, pointerId: e.pointerId, x: e.clientX, y: e.clientY, cx: e.clientX, cy: e.clientY, lifted: false, ghost: null, over: null, edge: 0 };
    cardPress.timer = setTimeout(() => {
      if (!cardPress) return;
      cardPress.lifted = true;
      longPress.at = Date.now();
      markPress();
      if (navigator.vibrate) navigator.vibrate(10);
    }, LONG_PRESS_MS);
    markPress();
  });
  // Only a lifted card keeps the finger from scrolling, which needs a listener that may cancel touchmove.
  kb.addEventListener("touchmove", (e) => { if (cardPress && cardPress.lifted) e.preventDefault(); }, { passive: false });
  document.addEventListener("pointermove", (e) => {
    const p = cardPress;
    if (!p || e.pointerId !== p.pointerId) return;
    p.cx = e.clientX;
    p.cy = e.clientY;
    const moved = Math.hypot(p.cx - p.x, p.cy - p.y);
    if (!p.lifted) { if (moved > 10) endPress(); return; }
    if (!p.ghost) {
      const el = kanbanCardEl(p.id);
      if (moved < DRAG_SLOP) return;
      if (!el) { endPress(); return; }
      const r = el.getBoundingClientRect();
      p.ghost = el.cloneNode(true);
      p.ghost.classList.remove("lifted", "sel", "flash", "menu-target");
      p.ghost.classList.add("ghost");
      p.ghost.setAttribute("aria-hidden", "true");
      Object.assign(p.ghost.style, { left: `${r.left}px`, top: `${r.top}px`, width: `${r.width}px` });
      p.gx = p.cx;
      p.gy = p.cy;
      document.body.append(p.ghost);
      markPress();
    }
    p.ghost.style.transform = `translate(${p.cx - p.gx}px, ${p.cy - p.gy}px)`;
    dragOver(p);
    const r = kb.getBoundingClientRect();
    const edge = p.cy < r.top || p.cy > r.bottom ? 0 : p.cx < r.left + EDGE ? -1 : p.cx > r.right - EDGE ? 1 : 0;
    if (edge === p.edge) return;
    clearTimeout(p.edgeTimer);
    p.edge = edge;
    const step = () => {
      const col = kb.querySelector(".col"), smooth = !matchMedia("(prefers-reduced-motion: reduce)").matches;
      if (col) kb.scrollBy({ left: edge * (col.offsetWidth + (parseFloat(getComputedStyle(kb).columnGap) || 0)), behavior: smooth ? "smooth" : "auto" });
      p.edgeTimer = setTimeout(step, 800);
    };
    if (edge) p.edgeTimer = setTimeout(step, 400);
  });
  const release = (e) => {
    if (!cardPress || e.pointerId !== cardPress.pointerId) return;
    const p = endPress();
    if (!p.lifted || e.type !== "pointerup") return;
    longPress.at = Date.now();
    swallowUntil = Date.now() + 600;
    if (p.ghost) { if (p.over) dropCard(p.id, p.over.dataset.state); }
    else if (kanbanCardEl(p.id)) contextMenuAt(kanbanCardEl(p.id), p.x, p.y);
  };
  document.addEventListener("pointerup", release);
  document.addEventListener("pointercancel", release);
}

