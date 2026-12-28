// Boards ----------------------------------------------------------------------

// One Kanvas serves every open board at an address of its own, /<name>/, so each can also have a tab.
let openBoards = [];
let canManageBoards = false, closedBoard = false, closingBoard = false;
const boardHere = () => decodeURIComponent(location.pathname.split("/")[1] || "");
const boardUrl = (b) => `/${encodeURIComponent(b.name)}/`;
// A board without a title goes by the name in its address, as on the page that lists the boards. A file opened in
// the browser has no such name.
const boardLabel = () => board.title || (store?.kind === "server" ? boardHere() : store?.boardName) || "Kanvas";

async function refreshBoards() {
  if (store?.kind !== "server") return;
  try {
    const r = await fetch("/api/boards", { cache: "no-store" });
    if (r.ok) {
      const info = await r.json();
      openBoards = info.boards || [];
      canManageBoards = !!info.manage;
      const names = new Set(openBoards.map((b) => b.name));
      for (const name of others.keys()) if (!names.has(name)) others.delete(name);
      if (!names.has(boardHere())) setSync("bad", "this board was closed in Kanvas", true, true);
      renderInboxButton();
    }
  } catch (e) { /* the sync status already shows a lost connection */ }
}

async function goToBoard(b) {
  // A save still on its way would be cut off by leaving the page.
  for (let i = 0; pending && i < 100; i++) await new Promise((r) => setTimeout(r, 50));
  location.assign(boardUrl(b));
}

// Opens a task, or a board when `id` is null, on this board or another one open here.
async function goTask(name, id = null) {
  if (!name || name === boardHere()) {
    if (id && get(id)) { select(get(id).id); reveal(get(id).id); }
    else if (id) toast(`${id} is no longer on this board`);
    return;
  }
  for (let i = 0; pending && i < 100; i++) await new Promise((r) => setTimeout(r, 50));
  location.assign(`/${encodeURIComponent(name)}/${id ? `#${encodeURIComponent(id)}` : ""}`);
}

// The other boards open here, read every few seconds so their agents' activity shows on this page too.
const others = new Map(); // name -> { title, board, etag }
const OTHERS_MS = 3000;
async function watchOthers() {
  if (store?.kind === "server" && document.visibilityState === "visible") {
    const names = new Set(openBoards.map((b) => b.name));
    for (const name of others.keys()) if (!names.has(name)) others.delete(name);
    for (const info of openBoards) {
      if (info.name === boardHere()) continue;
      const seen = others.get(info.name);
      try {
        const r = await fetch(`/${encodeURIComponent(info.name)}/api/board`, { cache: "no-store", headers: seen?.etag ? { "If-None-Match": seen.etag } : {} });
        if (r.status === 304) { seen.title = info.title; continue; }
        if (!r.ok) continue;
        const fresh = normalize(JSON.parse(await r.text())), title = fresh.title || info.name;
        if (seen) {
          const before = new Map(seen.board.tasks.map((t) => [key(t.id), t])), now = new Set(fresh.tasks.map((t) => key(t.id)));
          const moves = fresh.tasks.filter((t) => moved(before.get(key(t.id)), t)).map((t) => [t, before.get(key(t.id))]);
          const withdrawn = [...before.values()].filter((t) => t.state === "proposed" && !now.has(key(t.id)));
          announce(moves, withdrawn, { name: info.name, title }, fresh);
        }
        others.set(info.name, { title, board: fresh, etag: r.headers.get("ETag") });
      } catch (e) { /* a board that cannot be read now is tried again next time */ }
    }
    renderInboxButton();
  }
  setTimeout(watchOthers, OTHERS_MS);
}

const waitingNote = (t) => openQuestion(t) || t.notes[t.notes.length - 1];

// What waits for the human, latest first: agents waiting for a reply in their chat, then work to review. Proposals
// stay out: plans bring many, often approved much later.
function waitingIn(b) {
  const lastAt = (t) => Date.parse(waitingNote(t)?.at) || 0;
  const latest = (x, y) => lastAt(y.t) - lastAt(x.t);
  return [
    ...b.tasks.filter(openQuestion).map((t) => ({ t, state: "ask" })).sort(latest),
    ...b.tasks.filter((t) => t.state === "review").map((t) => ({ t, state: "review" })).sort(latest),
  ];
}

// This board first, then the others in the order Kanvas lists them.
function inboxBoards() {
  if (!board) return [];
  const here = { name: boardHere(), title: boardLabel(), board, here: true };
  return [...(closedBoard ? [] : [here]), ...openBoards.filter((b) => b.name !== here.name && others.has(b.name)).map((b) => ({ name: b.name, ...others.get(b.name) }))];
}

// The inbox keeps nothing of its own: it reads the boards, so every browser and device shows the same.
function renderInboxButton() {
  if (!board) return;
  const items = inboxBoards().flatMap((b) => waitingIn(b.board)), n = items.length;
  const asks = items.filter((x) => x.state === "ask").length, reviews = n - asks;
  // The tab's title counts the agents waiting for a reply, so the tab shows them while the human is elsewhere.
  const name = boardLabel();
  document.title = `${asks && !store?.readOnly ? `(${asks}) ` : ""}${name === "Kanvas" ? name : `${name} · Kanvas`}`;
  const btn = $("#inbox");
  if (!btn) return;
  btn.hidden = !!store?.readOnly;
  btn.replaceChildren(...compact(icon("bell"), n ? h("b", {}, n) : null));
  btn.dataset.tip = compact(asks ? `${asks} agent${asks === 1 ? " waits" : "s wait"} for your reply` : null,
    reviews ? `${reviews} task${reviews === 1 ? "" : "s"} to review` : null).join(", ") || "Nothing waits for you";
  btn.setAttribute("aria-label", `Inbox: ${btn.dataset.tip}`);
  if (inboxBody?.isConnected) fillInbox(inboxBody);
}

let inboxBody = null;
function inboxMenu() {
  inboxBody = h("div", { class: "inbox-body" });
  fillInbox(inboxBody);
  return [{ node: inboxBody }];
}

// Rebuilt only when the list changes, so a row keeps keyboard focus while other boards are polled.
function fillInbox(node) {
  const go = (name, id) => () => { closeMenu(); goTask(name, id); };
  const boards = inboxBoards(), several = boards.length > 1;
  const sections = boards.map((b) => ({ b, items: waitingIn(b.board) })).filter((s) => s.items.length);
  const sig = JSON.stringify(sections.map((s) => [s.b.name, s.items.map(({ t, state }) => [t.id, t.title, t.notes.length, state])]));
  if (node.dataset.sig === sig) return;
  node.dataset.sig = sig;
  const row = (b, { t, state }) => {
    const note = waitingNote(t), by = String((note && note.by) || "?");
    return h("button", { type: "button", class: "ib-row", onclick: go(b.name, t.id) },
      h("span", { class: `badge s-${state}` }, LABEL[state]),
      h("span", { class: "ib-main" }, h("span", { class: "ib-title" }, h("span", { class: "cid" }, t.id), " ", t.title),
        state === "ask" ? h("span", { class: "ib-q" }, questionText(note)) : null,
        note ? h("span", { class: "ib-sub" }, agentMark(by), state === "ask" ? `${by} · ${ago(note.at)} · reply in its chat` : `${by} · ${ago(note.at)}`) : null));
  };
  const asks = sections.some((s) => s.items.some((x) => x.state === "ask"));
  node.replaceChildren(...compact(
    h("div", { class: "ib-head" }, asks ? "Waiting for you" : "To review"),
    sections.length ? sections.map((s) => [several ? h("div", { class: "ib-board" }, s.b.title, s.b.here ? h("small", {}, "this board") : null) : null, s.items.map((x) => row(s.b, x))])
      : h("div", { class: "ib-empty" }, "Nothing waits for you. Questions from agents and finished work from every open board show here."),
  ));
}

async function switchBoard(step) {
  await refreshBoards();
  const n = openBoards.length, i = openBoards.findIndex((b) => b.name === boardHere());
  if (n < 2 || i < 0) return toast("No other board is open. Run kanvas serve in another project to open its board here too.");
  goToBoard(openBoards[(i + step + n) % n]);
}

async function closeBoard() {
  await refreshBoards();
  const last = !openBoards.some((b) => b.name !== boardHere());
  const accepted = await modal(`Close ${boardLabel()}?`, [
    last ? h("p", {}, "It is the last open board, so Kanvas stops too.") : null,
    h("p", {}, "The board file stays in your project. To open it again, run ", h("code", {}, "kanvas serve"), " in the project."),
    unsaved() ? h("p", {}, "Unsaved text in this tab will not be saved.") : null,
  ], { ok: last ? "Close board and stop Kanvas" : "Close board" });
  if (!accepted || closingBoard) return;
  closingBoard = true;
  try {
    await saveQueue;
    const r = await fetch(`/api/boards/${encodeURIComponent(boardHere())}`, {
      method: "DELETE", headers: { "Content-Type": "application/json" }, body: "{}",
    });
    const info = await r.json();
    if (!r.ok) throw new Error(info.error || `server answered ${r.status}`);
    writes++; // Ignore polls that began before this board closed.
    openBoards = info.boards || [];
    if (openBoards.length) location.assign(boardUrl(openBoards[0]));
    else {
      others.clear();
      setSync("bad", "this board was closed in Kanvas", true, true);
      renderInboxButton();
    }
  } catch (e) { toast(`Could not close the board: ${e.message}`, "error"); }
  finally { closingBoard = false; }
}

function boardMenu() {
  const keys = (k) => h("kbd", {}, k);
  const boards = store.kind === "server" && openBoards.length > 1 ? openBoards : [];
  const label = (b) => [b.title || b.name, b.title && b.title !== b.name ? h("small", {}, b.name) : null];
  return [
    // A phone's header shortens the board's name, so its menu starts with the whole of it.
    boards.length ? { head: "Open boards" } : phone.matches ? { head: boardLabel() } : null,
    ...boards.map((b) => b.name === boardHere() ? { label: label(b), icon: "check", checked: true, run: () => {} } : { label: label(b), icon: null, checked: false, href: boardUrl(b), run: () => goToBoard(b) }),
    boards.length ? "sep" : null,
    store.readOnly ? null : { label: "Rename board", icon: "edit", run: () => { ui.editingTitle = true; renderHeader(); } },
    store.readOnly ? null : { label: "Groups…", icon: "lanes", run: groupsDialog },
    store.kind === "server" ? { label: "Memory…", icon: "memory", run: memoryDialog } : null,
    store.kind === "server" ? { label: "Open on your phone…", icon: "phone", run: phoneDialog } : null,
    store.kind === "server" && canManageBoards && !closedBoard ? { label: "Close current board", icon: "x", run: closeBoard } : null,
    phone.matches ? null : "sep",
    phone.matches ? null : { label: ["Keyboard shortcuts", keys("?")], icon: "keyboard", run: helpDialog },
  ];
}

// View settings that are set once and rarely changed, each with its words and its shortcut.
function displayMenu() {
  const node = h("div", { class: "d-body" });
  const controls = () => [...node.querySelectorAll("button, input")];
  const fill = () => {
    const focused = controls().indexOf(document.activeElement);
    const seg = (name, options, current, pick) => h("div", { class: "track", role: "group", "aria-label": name }, options.map(([value, label, ic]) =>
      h("button", { type: "button", class: value === current ? "on" : null, "aria-pressed": String(value === current), onclick: () => { if (value !== current) { pick(value); fill(); } } }, ic ? icon(ic) : null, label)));
    const row = (label, keys, control, note) => h("div", { class: "d-row" },
      h("div", { class: "d-label" }, h("span", {}, label), keys.map((k) => h("kbd", {}, k))), control, note ? h("div", { class: "d-note" }, note) : null);
    const graph = ui.view === "graph", manual = prefs.arrange === "manual";
    node.replaceChildren(...compact(
      // Phones have no room for the view switch in the header.
      phone.matches && row("View", ["G", "B"], seg("View", [["graph", "Graph", "graph"], ["board", "Board", "columns"], ...(servesAgents() ? [["agents", "Agents", "agents"]] : [])], ui.view, (v) => { setView(v); fill(); })),
      graph && h("div", { class: "d-head" }, "Graph"),
      graph && row("Direction", ["L"], seg("Direction", [["horizontal", "Left to right", "right"], ["vertical", "Top to bottom", "down"]], prefs.orient === "vertical" ? "vertical" : "horizontal", toggleOrient)),
      // Phones have no room for the spacing slider in the zoom bar.
      graph && phone.matches && row("Spacing between levels", [], h("input", { type: "range", class: "d-range", min: LEVEL_GAP.min, max: LEVEL_GAP.max, step: 10, value: prefs.levelGap, "aria-label": "Spacing between dependency levels", oninput: (e) => setLevelGap(+e.target.value) })),
      graph && row("Card order", ["M"], seg("Card order", [["auto", "Automatic"], ["manual", "Manual"]], manual ? "manual" : "auto", toggleArrange),
        manual ? "Cards keep the order you give them. Drag a card up or down or into another lane, or a lane by its name." : "Cards are arranged for fewer crossings and straighter arrows."),
      h("div", { class: "d-head" }, "Tasks"),
      row("Finished tasks", ["H"], seg("Finished tasks", [[false, "Show"], [true, "Hide"]], !!prefs.hideDone, toggleDone)),
      h("div", { class: "d-head" }, "Appearance"),
      row("Theme", [], seg("Theme", [["light", "Light", "sun"], ["dark", "Dark", "moon"], [null, "Auto", "contrast"]], prefs.theme || null, setThemePref)),
    ));
    if (focused >= 0) (controls()[focused] || node.closest(".ctx-menu") || node).focus({ preventScroll: true });
  };
  fill();
  return [{ node }];
}

// Ticked groups are the only ones shown; with none ticked, every group shows.
function groupFilterMenu() {
  const node = h("div", { class: "gf-body" });
  const fill = () => {
    const buttons = () => [...node.querySelectorAll("button")];
    const focused = buttons().indexOf(document.activeElement);
    const pick = (change) => () => { change(); fitted = false; render(); fill(); };
    const row = (id, color, name) => {
      const on = ui.groups.has(id), n = board.tasks.filter((t) => (laneId(t) || "") === id).length;
      return h("button", { type: "button", "aria-pressed": String(on), onclick: pick(() => (on ? ui.groups.delete(id) : ui.groups.add(id))) },
        icon(on ? "check" : null), groupTag(color), h("span", { class: "lbl" }, name), h("span", { class: "count" }, n));
    };
    node.replaceChildren(...compact(
      h("button", { type: "button", "aria-pressed": String(!ui.groups.size), onclick: pick(() => ui.groups.clear()) }, icon(ui.groups.size ? null : "check"), h("span", { class: "lbl" }, "All groups")),
      h("div", { class: "sep", role: "separator" }),
      board.groups.map((g, i) => row(g.id, GROUP_COLORS[i % GROUP_COLORS.length], g.name)),
      board.tasks.some((t) => !laneId(t)) && row("", null, "No group"),
    ));
    if (focused >= 0) (buttons()[focused] || node.closest(".ctx-menu") || node).focus({ preventScroll: true });
  };
  fill();
  return [{ node }];
}

// Phones fold search, the state counts, finished tasks and the groups into one menu.
function filterMenu() {
  const search = h("input", { type: "search", class: "fm-search", placeholder: "Filter tasks", "aria-label": "Filter tasks", autocomplete: "off", value: ui.search });
  const node = h("div", { class: "gf-body fm-body" });
  const fill = () => {
    const buttons = () => [...node.querySelectorAll("button")];
    const focused = buttons().indexOf(document.activeElement);
    const pick = (change) => () => { change(); render(); fill(); };
    const counts = Object.fromEntries(VIEW_STATES.map((s) => [s, 0]));
    for (const t of board.tasks) counts[vstate(t)]++;
    const row = (s) => {
      const hidden = s === "done" && prefs.hideDone, on = ui.states.has(s);
      return h("button", { type: "button", class: hidden ? "off" : null, "aria-pressed": String(on),
        onclick: pick(() => (hidden ? toggleDone() : on ? ui.states.delete(s) : ui.states.add(s))) },
        icon(on ? "check" : hidden ? "eye-off" : null), h("span", { class: `dot s-${s}` }), h("span", { class: "lbl" }, LABEL[s]), h("span", { class: "count" }, hidden ? "hidden" : counts[s]));
    };
    node.replaceChildren(...compact(
      h("div", { class: "ctx-head" }, "States"),
      VIEW_STATES.map(row),
      h("button", { type: "button", "aria-pressed": String(!!prefs.hideDone), onclick: pick(toggleDone) }, icon(prefs.hideDone ? "check" : null), h("span", { class: "lbl" }, "Hide finished tasks")),
      ui.states.size + ui.groups.size || ui.search
        ? h("button", { type: "button", onclick: () => { ui.states.clear(); ui.groups.clear(); ui.search = search.value = $("#search").value = ""; fitted = false; closeMenu(true); render(); } }, icon("x"), h("span", { class: "lbl" }, "Clear filters"))
        : null,
    ));
    if (focused >= 0) (buttons()[focused] || node.closest(".ctx-menu") || node).focus({ preventScroll: true });
  };
  search.addEventListener("input", () => { ui.search = $("#search").value = search.value; render(); fill(); });
  search.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); search.blur(); } });
  fill();
  return [{ node: search }, { node }, ...(board.groups.length ? ["sep", { head: "Groups" }, ...groupFilterMenu()] : [])];
}

function cardMenu(t) {
  const open = { label: `Open ${t.id}`, icon: "open", run: () => select(t.id) };
  const copyId = { label: "Copy ID", icon: "copy", run: () => copy(t.id) };
  if (store.readOnly) return [open, copyId];
  const picked = multi.has(key(t.id));
  return [
    open,
    { label: picked ? "Unselect" : multi.size ? "Add to the selection" : "Select", icon: "check", run: () => toggleMulti(t.id) },
    "sep",
    ...stateMoves(t).filter((m) => !m.danger).map((m) => ({ ...m, label: m.asks ? `${m.label}…` : m.label })),
    "sep",
    ...yoloMenu(t),
    "sep",
    { label: "New task blocked by this…", icon: "plus", run: () => newTaskDialog(t.group, { deps: [t.id] }) },
    t.state === "proposed" || t.state === "todo" ? { label: "New task that blocks this…", icon: "plus", run: () => newTaskDialog(t.group, { deps: [], blocks: [t.id] }) } : null,
    { label: "Add dependency…", icon: "link", run: () => addDepDialog(t) },    t.deps.length ? { head: "Remove dependency on" } : null,
    ...t.deps.map((d) => {
      const dep = get(d);
      return { label: [h("span", { class: "cid" }, d), dep ? dep.title : "missing task"], icon: "x", run: () => unlink(t.id, d) };
    }),
    "sep",
    copyId,
    { label: t.state === "proposed" ? "Reject…" : "Delete…", icon: "trash", danger: true, run: () => removeTask(t) },
  ];
}

// A card in the selection opens the menu of the whole selection.
function selectionMenu(t) {
  const { tasks, approve, done, remove } = multiActions();
  return [
    { head: `${plural(tasks.length, "task")} selected` },
    approve,
    done,
    "sep",
    { label: `Remove ${t.id} from the selection`, icon: "x", run: () => toggleMulti(t.id) },
    { label: "Clear the selection", icon: "x", run: clearMulti },
    "sep",
    { label: "Copy IDs", icon: "copy", run: () => copy(tasks.map((x) => x.id).join(" ")) },
    "sep",
    { ...remove, label: `${remove.label}…` },
  ];
}

function edgeMenu(from, to) {
  const task = (t) => h("button", { class: `ctx-task s-${vstate(t)}`, role: "menuitem", title: `Open ${t.id} · ${LABEL[vstate(t)]}`, onclick: () => { closeMenu(); select(t.id); } },
    h("span", { class: "dot" }), h("span", { class: "cid" }, t.id), h("span", { class: "t" }, t.title));
  const via = to.deps.filter((o) => !same(o, from.id) && upstreamOf(board, o).has(key(from.id)));
  return [
    { node: h("div", { class: "ctx-link" },
      h("div", { class: "ctx-head" }, "Connection between two tasks"),
      task(from),
      h("div", { class: "ctx-link-arrow" }, icon("down"), "must be done before"),
      task(to),
      via.length ? h("div", { class: "ctx-head" }, `Also implied through ${via.join(", ")}`) : null) },
    store.readOnly ? null : "sep",
    store.readOnly ? null : {
      label: "Remove connection", icon: "unlink", danger: true,
      run: () => unlink(to.id, from.id),
    },
  ];
}

function showEdgeMenu(hit, x, y) {
  const from = get(hit.dataset.from), to = get(hit.dataset.to);
  if (!from || !to) return;
  openMenu(x, y, edgeMenu(from, to), edgeFor(hit));
  ui.link = { from: key(from.id), to: key(to.id) };
  applyFocus();
}

function spaceMenu(group) {
  const g = group ? board.groups.find((x) => x.id === group) : null;
  const label = group === undefined ? "New task…" : g ? `New task in ${g.name}…` : "New ungrouped task…";
  return [
    { label, icon: "plus", run: () => newTaskDialog(group, { deps: [] }) },
    { label: "New group…", icon: "lanes", run: newGroupDialog },
    ui.view === "graph" ? "sep" : null,
    ui.view === "graph" ? { label: "Fit to screen", icon: "fit", run: () => fit(true) } : null,
    ui.view === "graph" && prefs.arrange === "manual" ? { label: "Use the automatic order", icon: "sort", run: useAutomaticOrder } : null,
    g ? "sep" : null,
    g ? { label: `Delete the ${g.name} group…`, icon: "trash", danger: true, run: () => deleteGroupDialog(g.id) } : null,
  ];
}

// The menu for what is under (x, y): a card, an arrow or empty space. Returns whether one opened.
function contextMenuAt(el, x, y) {
  let items = null, target = null;
  const card = el.closest(".card[data-id], .kcard[data-id]");
  const hit = el.closest("#edge-hits path");
  if (card && get(card.dataset.id)) {
    const t = get(card.dataset.id);
    items = multi.has(key(t.id)) ? selectionMenu(t) : [multi.size ? { head: `${t.id}, outside the selection` } : null, ...cardMenu(t)];
    target = card;
  } else if (hit) {
    showEdgeMenu(hit, x, y);
    return true;
  } else if (!store.readOnly) {
    const lane = el.closest(".lane, .stub");
    items = spaceMenu(lane ? lane.dataset.group : undefined);
  }
  if (!items) return false;
  openMenu(x, y, items, target);
  return true;
}

function setupMenus() {
  document.addEventListener("contextmenu", (e) => {
    // Android also sends contextmenu for a long press, which the graph and the board handle themselves. It may come
    // as the finger lifts, by when the menu that the press opened lies under it.
    if ((cardPress || Date.now() - longPress.at < 1500) && e.target.closest("#viewport, #kanban, .ctx-menu")) { e.preventDefault(); return; }
    longPress.cancel();
    closeMenu();
    const el = e.target;
    if (picking && el.closest("#graph-view, #board-view")) { e.preventDefault(); return; }
    if (!board || !el.closest("#graph-view, #board-view") || el.closest("button:not(.stub), input, a, .zoombar, .empty")) return;
    if (contextMenuAt(el, e.clientX, e.clientY)) e.preventDefault();
  });
  document.addEventListener("pointerdown", (e) => { if (menuEl && !menuEl.contains(e.target)) closeMenu(); }, true);
  const close = () => closeMenu();
  document.addEventListener("scroll", (e) => { if (!menuEl || !menuEl.contains(e.target)) close(); }, true);
  $("#viewport").addEventListener("wheel", close, { passive: true });
  window.addEventListener("resize", close);
  window.addEventListener("blur", close);
}

