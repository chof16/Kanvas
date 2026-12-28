// ---------------------------------------------------------------------------
// Wiring
// ---------------------------------------------------------------------------

// With no theme chosen, the page follows the system setting, also when it changes.
const systemDark = matchMedia("(prefers-color-scheme: dark)");
const applyTheme = () => { document.documentElement.dataset.theme = prefs.theme || (systemDark.matches ? "dark" : "light"); };
function setThemePref(theme) { prefs.theme = theme; savePrefs(); applyTheme(); }

// Images pasted or dropped into a description or note are kept next to the board, and their Markdown goes in at the
// cursor. Clicking an image shows it at full size.
const IMAGE_TYPES = ["image/png", "image/jpeg", "image/gif", "image/webp"];
const imageFiles = (dt) => [...(dt && dt.files) || []].filter((f) => f.type.startsWith("image/"));
let uploads = 0;
const takesImages = (el) => el instanceof HTMLTextAreaElement && !el.readOnly && !el.disabled && !el.matches(".p-title");

// New tasks and notes keep their images in the browser until saved. The saved text uses ordinary Markdown.
// A note retains its composer across panel re-renders, so previews stay with their draft and task.
function imageComposer(text, attrs) {
  const files = [], previews = h("div", { class: "image-previews" });
  const ta = h("textarea", { ...attrs, value: text });
  const changed = () => ta.dispatchEvent(new Event("input", { bubbles: true }));
  const add = (incoming) => {
    if (!store || !store.upload || store.readOnly) { toast("Images need the board opened through kanvas serve", "error"); return; }
    for (const file of incoming) {
      if (!IMAGE_TYPES.includes(file.type)) { toast("Only PNG, JPEG, GIF and WebP images can be attached", "error"); continue; }
      if (file.size > 10 * 1024 * 1024) { toast("Images can be 10 MB at most", "error"); continue; }
      const item = { file, url: URL.createObjectURL(file), ref: null };
      const name = file.name || "image";
      const tile = h("div", { class: "image-preview" }, h("img", { src: item.url, alt: name }),
        h("button", { type: "button", title: `Remove ${name}`, "aria-label": `Remove ${name}`, onclick: () => {
          files.splice(files.indexOf(item), 1); URL.revokeObjectURL(item.url); tile.remove(); changed();
        } }, icon("x")));
      files.push(item);
      previews.append(tile);
    }
    changed();
  };
  for (const [event, transfer] of [["paste", "clipboardData"], ["drop", "dataTransfer"]]) {
    ta.addEventListener(event, (e) => {
      const incoming = imageFiles(e[transfer]);
      if (!incoming.length) return;
      e.preventDefault(); e.stopPropagation(); add(incoming);
    });
  }
  const el = h("div", { class: "image-composer" }, previews, ta);
  return {
    el, ta, saving: false,
    hasFiles: () => files.length > 0,
    async upload() {
      const marks = [];
      for (const item of files) {
        if (!item.ref) item.ref = await store.upload(item.file);
        const alt = (item.file.name || "").replace(/\.[^.]*$/, "").replace(/[[\]]/g, "") || "image";
        marks.push(`![${alt}](${item.ref})`);
      }
      return ta.value + (marks.length ? onOwnLines(ta.value, ta.value.length, ta.value.length, marks.join("\n")) : "");
    },
    dispose() { for (const item of files) URL.revokeObjectURL(item.url); files.length = 0; previews.replaceChildren(); },
  };
}

async function insertImages(ta, files) {
  if (!store || !store.upload || store.readOnly) {
    toast("Images need the board opened through kanvas serve", "error");
    return;
  }
  // The Markdown goes only into the editor or note draft of the task the upload started in, and for a note being
  // edited, into the editor of that note.
  const panel = $("#panel"), task = panel.contains(ta) ? ui.selected : null, note = ui.editingNote;
  const label = ta.getAttribute("aria-label"), noteBox = !!ta.closest(".note-form");
  const before = ta.value, start = ta.selectionStart, end = ta.selectionEnd, marks = [];
  ta.classList.add("uploading");
  // Until the Markdown is in, leaving the page would lose the images.
  uploads++;
  for (const f of files) {
    try {
      if (!IMAGE_TYPES.includes(f.type)) throw new Error("only PNG, JPEG, GIF and WebP images can be attached");
      const alt = (f.name || "").replace(/\.[^.]*$/, "").replace(/[[\]]/g, "") || "image";
      marks.push(`![${alt}](${await store.upload(f)})`);
    } catch (e) {
      toast(`Cannot attach ${f.name || "the image"}: ${e.message}`, "error");
    }
  }
  uploads--;
  ta.classList.remove("uploading");
  if (!marks.length) return;
  const md = marks.join("\n");
  // The panel may have drawn the editor again meanwhile; its text then went to the new one.
  if (!ta.isConnected) ta = sameEditor(task, label, note) || ta;
  if (ta.isConnected) {
    const [from, to] = ta.value === before ? [start, end] : [ta.selectionStart, ta.selectionEnd];
    ta.focus();
    ta.setRangeText(onOwnLines(ta.value, from, to, md), from, to, "end");
    ta.dispatchEvent(new Event("input", { bubbles: true }));
  } else if (noteBox && task && get(task)) {
    // Another task is open now. Each task keeps its note draft, so the image waits in that task's draft.
    const draft = drafts.note.get(task) || "", [from, to] = draft === before ? [start, end] : [draft.length, draft.length];
    drafts.note.set(task, draft.slice(0, from) + onOwnLines(draft, from, to, md) + draft.slice(to));
    toast(`The image is in your note on ${task}`, "", undefined, () => select(task));
  } else toast("The editor closed before the image was ready", "error");
}

// The panel's editor called `label` while `task` is open, or null. Every note editor is called "Edit note", so that
// one counts only while it still edits `note`.
function sameEditor(task, label, note) {
  if (task == null || !same(ui.selected, task)) return null;
  if (label === "Edit note") {
    const e = ui.editingNote;
    if (!e || !note || !same(e.id, note.id) || !sameNote(e, note) || e.rank !== note.rank) return null;
  }
  return [...$("#panel").querySelectorAll("textarea")].find((el) => el.getAttribute("aria-label") === label) || null;
}

// `text` to put in place of value[from..to], on lines of its own.
function onOwnLines(value, from, to, text) {
  return (from > 0 && value[from - 1] !== "\n" ? "\n" : "") + text + (to < value.length && value[to] !== "\n" ? "\n" : "");
}

function showImage(img) {
  const dlg = h("dialog", { class: "lightbox", "aria-label": img.alt || "Image" }, h("img", { src: img.src, alt: img.alt }));
  dlg.addEventListener("click", () => dlg.close());
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
}

function setupImages() {
  document.addEventListener("paste", (e) => {
    const files = imageFiles(e.clipboardData);
    if (!takesImages(e.target) || !files.length) return;
    e.preventDefault();
    insertImages(e.target, files);
  });
  document.addEventListener("dragover", (e) => {
    if (takesImages(e.target) && e.dataTransfer.types.includes("Files")) { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; }
  });
  document.addEventListener("drop", (e) => {
    const files = imageFiles(e.dataTransfer);
    if (!takesImages(e.target) || !files.length) return;
    e.preventDefault();
    insertImages(e.target, files);
  });
  document.addEventListener("click", (e) => {
    const img = e.target.closest && e.target.closest(".md img");
    if (img) { e.preventDefault(); showImage(img); }
  });
}

// Tooltips for controls with data-tip: the control's name and its shortcut, shown sooner than the browser's own.
function setupTips() {
  const tip = h("div", { class: "tip", role: "tooltip" });
  let timer = 0, current = null, hiddenAt = 0;
  const hide = () => {
    clearTimeout(timer);
    if (tip.isConnected) { tip.remove(); hiddenAt = Date.now(); }
    current = null;
  };
  const show = (el) => {
    if (!el.isConnected || menuEl) return;
    tip.replaceChildren(el.dataset.tip, el.dataset.key ? h("kbd", {}, keyLabel(el.dataset.key)) : "");
    document.body.append(tip);
    const r = el.getBoundingClientRect(), t = tip.getBoundingClientRect();
    const above = r.bottom + t.height + 10 > innerHeight;
    tip.style.left = `${clamp(r.left + r.width / 2 - t.width / 2, 6, innerWidth - t.width - 6)}px`;
    tip.style.top = `${above ? r.top - t.height - 7 : r.bottom + 7}px`;
  };
  document.addEventListener("pointerover", (e) => {
    const el = e.target.closest("[data-tip]");
    if (el === current) return;
    hide();
    if (!el || e.pointerType === "touch") return;
    current = el;
    timer = setTimeout(() => show(el), Date.now() - hiddenAt < 500 ? 0 : 400);
  });
  document.addEventListener("focusin", (e) => {
    const el = e.target.closest("[data-tip]");
    if (!el || el !== e.target || !el.matches(":focus-visible")) return;
    hide();
    current = el;
    timer = setTimeout(() => show(el), 150);
  });
  document.addEventListener("focusout", (e) => { if (e.target === current) hide(); });
  for (const type of ["pointerdown", "keydown", "scroll", "wheel"]) document.addEventListener(type, hide, { capture: true, passive: true });
  window.addEventListener("blur", hide);
}

function setupChrome() {
  for (const el of document.querySelectorAll("[data-icon]")) el.prepend(icon(el.dataset.icon));
  $("#display").append(icon("chevron"));
  applyTheme();
  systemDark.addEventListener("change", () => { if (!prefs.theme) applyTheme(); });
  setupTips();
  setupImages();
  $("#view-graph").onclick = () => setView("graph");
  $("#view-board").onclick = () => setView("board");
  $("#view-agents").onclick = () => setView("agents");
  phone.addEventListener("change", () => { if (board && !picking && ui.view !== prefs[viewPref()]) setView(prefs[viewPref()], false); });
  // Phone keyboards shrink only the visual viewport, so dialogs size themselves to it.
  const vv = window.visualViewport;
  if (vv) {
    const fitViewport = () => {
      document.documentElement.style.setProperty("--vv-top", `${vv.offsetTop}px`);
      document.documentElement.style.setProperty("--vv-height", `${vv.height}px`);
    };
    vv.addEventListener("resize", fitViewport);
    vv.addEventListener("scroll", fitViewport);
    fitViewport();
  }
  $("#display").onclick = (e) => dropdown(e.currentTarget, displayMenu(), { alignRight: true, cls: "dpop", role: "dialog", label: "Display options" });
  $("#hide-done").onclick = toggleDone;
  $("#inbox").onclick = (e) => dropdown(e.currentTarget, inboxMenu(), { alignRight: true, cls: "inbox-pop", role: "dialog", label: "Inbox" });
  $("#group-filter").onclick = (e) => dropdown(e.currentTarget, groupFilterMenu(), { role: "dialog", label: "Filter by group" });
  $("#filter").onclick = (e) => dropdown(e.currentTarget, filterMenu(), { role: "dialog", label: "Filters" });
  prefs.levelGap = clamp(Math.round(+prefs.levelGap || 70), LEVEL_GAP.min, LEVEL_GAP.max);
  Object.assign($("#spread"), { min: LEVEL_GAP.min, max: LEVEL_GAP.max, value: prefs.levelGap });
  $("#spread").addEventListener("input", (e) => setLevelGap(+e.target.value));
  $("#undo").onclick = () => step("undo");
  $("#redo").onclick = () => step("redo");
  $("#new-task").onclick = () => newTaskDialog();
  $("#help").onclick = helpDialog;
  $("#download").onclick = download;
  const search = $("#search");
  search.addEventListener("input", () => { ui.search = search.value; render(); });
  search.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { search.value = ""; ui.search = ""; search.blur(); render(); }
    if (e.key === "Enter") { const first = board.tasks.find(matches); if (first) select(first.id); }
  });
  const panel = $("#panel");
  // Re-rendering while focus moves to a panel button would swallow that click.
  panel.addEventListener("focusout", (e) => {
    if (e.relatedTarget && e.relatedTarget !== panel && panel.contains(e.relatedTarget)) return;
    setTimeout(() => { if (ui.panelStale) renderPanel(); }, 0);
  });
  // Tabbing onto a card selects it. Clicks select by themselves, and while several cards are selected they add or remove one.
  for (const list of [$("#cards"), $("#kanban")]) list.addEventListener("focusin", (e) => {
    const el = e.target.closest(".card[data-id], .kcard[data-id]");
    if (!el || quietFocus || picking || multi.size || !el.matches(":focus-visible")) return;
    if (same(el.dataset.id, ui.selected)) reveal(el.dataset.id); else select(el.dataset.id);
  });
  // Tab goes round the panel's controls; Escape leaves the panel.
  panel.addEventListener("keydown", (e) => {
    if (e.key !== "Tab" || e.ctrlKey || e.metaKey || e.altKey) return;
    const all = tabbables(panel), i = all.indexOf(document.activeElement);
    const wrap = e.shiftKey ? i <= 0 && all[all.length - 1] : i === all.length - 1 && all[0];
    if (wrap) { e.preventDefault(); wrap.focus(); }
  });
  // A slider keeps only the keys that move it, so shortcuts still work after it is dragged with the mouse.
  const keyForField = (e) => {
    const field = e.target.closest("input, textarea, select, [contenteditable]");
    if (!field || !field.matches("input[type=range]")) return !!field;
    return !e.ctrlKey && !e.metaKey && /^(Arrow|Page)|^(Home|End)$/.test(e.key);
  };
  document.addEventListener("keydown", (e) => {
    if (!board || document.querySelector("dialog[open]")) return;
    if (menuEl && e.key === "Escape") { e.preventDefault(); closeMenu(true); return; }    if (picking) {
      if (e.key === "Escape") { e.preventDefault(); picking.cancel(); return; }
      if (e.key === "Enter" && !e.target.closest("button")) { e.preventDefault(); picking.finish(); return; }
      if (e.ctrlKey || e.metaKey || ["n", "?", "/", "h"].includes(e.key.toLowerCase())) return;
    }
    // Inside text fields, Ctrl+Z stays the browser's own text undo.
    if ((e.ctrlKey || e.metaKey) && !e.altKey && !keyForField(e)) {
      const k = e.key.toLowerCase();
      if (k === "z" || k === "y") { e.preventDefault(); step(k === "y" || e.shiftKey ? "redo" : "undo"); }
      return;
    }
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (keyForField(e)) return;
    if (e.shiftKey && (e.key === "ArrowLeft" || e.key === "ArrowRight") && store?.kind === "server") {
      e.preventDefault();
      switchBoard(e.key === "ArrowRight" ? 1 : -1);
      return;
    }
    if (e.key.startsWith("Arrow") && !e.shiftKey && ui.view !== "agents") {
      if (!picking && !menuEl) { e.preventDefault(); moveSelection(e.key); }
      return;
    }
    // Enter moves into the selected task's panel, and Escape comes back out to its card before it closes the panel.
    if (e.key === "Enter" && ui.selected && !panel.hidden && !picking && !e.target.closest("button, a, #panel")) {
      e.preventDefault();
      panel.focus({ preventScroll: true });
      return;
    }
    if (e.key === "Escape" && panel.contains(e.target)) {
      e.preventDefault();
      const card = shownCard(ui.selected);
      if (card) focusCard(card); else e.target.blur();
      return;
    }
    if (!picking && !menuEl && taskKey(e.key)) { e.preventDefault(); return; }
    const r = $("#viewport").getBoundingClientRect();
    const actions = {
      "/": () => search.focus(), n: () => newTaskDialog(), g: () => setView("graph"), b: () => setView("board"),
      h: toggleDone, l: toggleOrient, m: () => ui.view === "graph" && toggleArrange(), f: () => fit(true), "?": helpDialog,
      "[": () => setLevelGap(prefs.levelGap - 30), "]": () => setLevelGap(prefs.levelGap + 30),
      "+": () => zoomAt(1.2, r.width / 2, r.height / 2), "=": () => zoomAt(1.2, r.width / 2, r.height / 2), "-": () => zoomAt(1 / 1.2, r.width / 2, r.height / 2),
      Escape: () => { if (ui.selected) select(null); else if (multi.size) clearMulti(); else if (ui.states.size || ui.groups.size || ui.search) { if (ui.groups.size) fitted = false; ui.states.clear(); ui.groups.clear(); ui.search = ""; search.value = ""; render(); } },
    };
    const fn = actions[e.key] || actions[e.key.toLowerCase()];
    if (fn) { e.preventDefault(); fn(); }
  });
  window.addEventListener("resize", () => { if (ui.view === "graph" && !fitted) fit(false); });
  window.addEventListener("hashchange", () => {
    const id = decodeURIComponent(location.hash.slice(1));
    if (board && id && get(id) && !same(id, ui.selected)) select(id);
    else if (board && !id && ui.selected) select(null);
  });
  setInterval(() => { if (board && ui.view === "graph") for (const t of board.tasks) if (t.notes.length && cardEls.has(key(t.id))) fillCard(cardEls.get(key(t.id)), t); }, 60000);
  setupGraphInput();
  setupBoardInput();
  setupMenus();
}

// Keys that act on the selected task, through the same moves as its menu.
function taskKey(key) {
  if (multi.size && !store.readOnly) {
    const k = key === "Delete" || key === "Backspace" ? "Delete" : key.toLowerCase();
    const label = { a: "Approve", d: "Mark", Delete: "Delete" }[k];
    const btn = label && multiBar && [...multiBar.querySelectorAll("button")].find((b) => b.textContent.startsWith(label));
    if (btn) btn.click();
    else if (label) toast(`${label === "Mark" ? "Mark done" : label} doesn't apply to the selected tasks`);
    return !!label;
  }
  const t = ui.selected && get(ui.selected);
  if (!t || store.readOnly) return false;
  if (key === "Delete" || key === "Backspace") { removeTask(t); return true; }
  const k = key.toLowerCase();
  if (k === "e") {
    const title = $("#panel .p-title");
    if (!title) return false;
    title.focus();
    title.select();
    return true;
  }
  const want = { a: "Approve", s: "Start", d: "Mark done", p: "Pause" }[k];
  if (!want) return false;
  const move = stateMoves(t).find((m) => m.label === want);
  if (move) move.run();
  else toast(`${want} doesn't apply to ${t.id}, which is ${LABEL[vstate(t)].toLowerCase()}`);
  return true;
}

// With remember off, the view changes for now and the next visit opens the one chosen before.
function setView(v, remember = true) {
  ui.view = usableView(v);
  if (remember) { prefs[viewPref()] = v; savePrefs(); }
  render();
  if (v === "graph" && !fitted) fit(false);
  if (v === "agents") pollActivity();
}

function toggleOrient() {
  prefs.orient = prefs.orient === "vertical" ? "horizontal" : "vertical";
  savePrefs();
  fitted = false;
  render();
}

// Task ids in an order that makes the manual layout show what the automatic one shows now.
function automaticOrder() {
  const tasks = board.tasks.filter((t) => !(prefs.hideDone && t.state === "done"));
  const L = layout(tasks, board, { vertical: prefs.orient === "vertical", levelGap: prefs.levelGap });
  const across = (t) => (L.vertical ? L.pos.get(key(t.id)).x : L.pos.get(key(t.id)).y);
  const cellOf = (t) => `${laneId(t)}|${L.vertical ? L.pos.get(key(t.id)).y : L.pos.get(key(t.id)).x}`;
  const cells = new Map();
  tasks.forEach((t, i) => (cells.get(cellOf(t)) || cells.set(cellOf(t), []).get(cellOf(t))).push(i));
  const out = [...tasks];
  for (const places of cells.values()) {
    const sorted = places.map((i) => tasks[i]).sort((a, c) => across(a) - across(c));
    places.forEach((i, j) => { out[i] = sorted[j]; });
  }
  return out.map((t) => t.id);
}

function useAutomaticOrder() {
  const ids = automaticOrder();
  if (sameJson(ids, board.tasks.filter((t) => ids.includes(t.id)).map((t) => t.id))) return toast("The cards already follow the automatic order");
  undoable(ops.order(ids), "Cards now follow the automatic order");
}

function toggleArrange() {
  prefs.arrange = prefs.arrange === "manual" ? "auto" : "manual";
  savePrefs();
  render();
  if (prefs.arrange === "auto") return toast("Automatic layout: cards are ordered for fewer crossings and straighter arrows");
  const ids = automaticOrder();
  const differs = !store.readOnly && !sameJson(ids, board.tasks.filter((t) => ids.includes(t.id)).map((t) => t.id));
  toast(compact("Manual layout: drag a card up or down to move it, or into another group.",
    differs ? h("button", { class: "link", onclick: (e) => { e.target.closest(".toast").remove(); useAutomaticOrder(); } }, "Start from the automatic order") : null), "", differs ? 9000 : 4000);
}

// Keeps the point at the middle of the viewport in place while the graph stretches along the flow.
function setLevelGap(gap) {
  stopGlide();
  gap = clamp(Math.round(gap / 10) * 10, LEVEL_GAP.min, LEVEL_GAP.max);
  if (gap === prefs.levelGap) return;
  const vertical = prefs.orient === "vertical", axis = vertical ? "y" : "x", cell = vertical ? CH : CW;
  const vp = $("#viewport").getBoundingClientRect(), mid = (vertical ? vp.height : vp.width) / 2;
  const at = (mid - view[axis]) / view.k;
  view[axis] = mid - at * (cell + gap) / (cell + prefs.levelGap) * view.k;
  prefs.levelGap = gap;
  $("#spread").value = gap;
  savePrefs();
  render();
  applyView(false);
}

function toggleDone() {
  prefs.hideDone = !prefs.hideDone;
  savePrefs();
  fitted = false;
  render();
}

// Whether leaving the page now loses work: a save on its way, a board that lives only in this tab, or typed text
// (drafts in the panel, text a failed save gave back, a title being edited, a dialog being filled in).
function unsaved() {
  if (!store || store.readOnly) return false;
  if (pending || uploads || (store.kind === "memory" && store.dirty)) return true;
  if (document.querySelector("dialog .image-preview")) return true;
  if ([...drafts.noteImages].some(([id, images]) => get(id) && images.hasFiles())) return true;
  if (drafts.noteEditImages?.hasFiles()) return true;
  const t = ui.selected && get(ui.selected), filled = (el) => !!el.value.trim();
  if ([...drafts.note].some(([id, text]) => text.trim() && get(id))) return true;
  if ([...drafts.back.keys()].some((k) => IX.has(k)) || drafts.title != null || drafts.boardTitle != null) return true;
  if (t && ui.editingDesc && drafts.desc != null && drafts.desc.trim() !== t.desc) return true;
  if (ui.editingNote && drafts.noteEdit != null && drafts.noteEdit.trim() !== ui.editingNote.text) return true;
  // The titles save when they lose the focus, which closing the page does not wait for.
  const title = $("#panel .p-title"), boardTitle = $(".title-input");
  if (t && title && filled(title) && title.value.replace(/\s+/g, " ").trim() !== t.title) return true;
  if (boardTitle && boardTitle.value.trim() !== board.title) return true;
  return [...document.querySelectorAll("dialog :is(textarea, input[name]:not([type=checkbox]))")].some(filled);
}

const CHANGES_MS = 2000;
const changes = { task: null, el: null, data: null, error: "", open: new Map(), busy: null, shown: "" };

function changesSection(t) {
  if (store.kind !== "server") return null;
  if (changes.task !== t.id) {
    Object.assign(changes, { task: t.id, el: h("section", { class: "p-sec changes" }), data: null, error: "", open: new Map(), shown: "" });
    drawChanges();
    refreshChanges();
  }
  return changes.el;
}

async function readChanges(kind, query) {
  const stop = new AbortController(), timer = setTimeout(() => stop.abort(), 30000);
  try {
    const r = await fetch(`api/${kind}?${new URLSearchParams(query)}`, { cache: "no-store", signal: stop.signal });
    const body = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(body.error || `server answered ${r.status}`);
    return body;
  } catch (e) {
    throw e.name === "AbortError" || e instanceof TypeError ? new Error("Kanvas cannot be reached") : e;
  } finally {
    clearTimeout(timer);
  }
}

async function readDiff(open, key) {
  const { task, worktree, path } = open.get(key);
  let answer;
  try { answer = await readChanges("diff", { task, worktree, path }); }
  catch (e) { answer = { error: e.message }; }
  if (open.has(key)) open.set(key, { task, worktree, path, answer });
}

async function refreshChanges() {
  const task = changes.task, open = changes.open;
  if (changes.busy === open) return;
  changes.busy = open;
  try {
    const data = await readChanges("changes", { task });
    if (!data.available) throw new Error(data.reason);
    const stays = (key) => data.worktrees.some((w) => key.startsWith(`${w.id}/`) && (w.error || w.files.some((f) => diffKey(w, f) === key)));
    for (const key of open.keys()) if (!stays(key)) open.delete(key);
    await Promise.all([...open.keys()].map((key) => readDiff(open, key)));
    if (changes.open === open) Object.assign(changes, { data, error: "" });
  } catch (e) {
    if (changes.open === open) changes.error = e.message;
  }
  if (changes.busy === open) changes.busy = null;
  if (changes.open === open) drawChanges();
}

async function pollChanges() {
  const shown = ui.selected && changes.task === ui.selected && !$("#panel").hidden;
  if (shown && !lost && document.visibilityState === "visible") await refreshChanges();
  setTimeout(pollChanges, CHANGES_MS);
}

const diffKey = (w, f) => `${w.id}/${f.path}`;

async function toggleDiff(w, f) {
  const open = changes.open, key = diffKey(w, f);
  if (open.has(key)) { open.delete(key); drawChanges(); return; }
  open.set(key, { task: changes.task, worktree: w.id, path: f.path, answer: null });
  drawChanges();
  await readDiff(open, key);
  if (changes.open === open) drawChanges();
}

function lineCounts(added, removed) {
  return [h("span", { class: "chg-add" }, `+${added}`), " ", h("span", { class: "chg-del" }, `−${removed}`)];
}

function drawChanges() {
  const { el, data, error, open } = changes;
  const shown = JSON.stringify([data, error, [...open]]);
  if (shown === changes.shown) return;
  changes.shown = shown;
  const focused = el.contains(document.activeElement) ? document.activeElement.dataset.key : null;
  const trees = data?.worktrees, listed = (trees || []).filter((w) => w.files);
  const sum = (field) => listed.reduce((n, w) => n + w[field], 0);
  el.replaceChildren(...[
    h("div", { class: "section-head" }, "Changes"),
    listed.length ? h("div", { class: "chg-note chg-total" }, plural(sum("total"), "file"), " changed, ", lineCounts(sum("added"), sum("removed"))) : null,
    error ? h("div", { class: "empty-line", role: "alert" }, `Cannot read the changes: ${error}`) : null,
    trees ? trees.map(worktreeChanges) : error ? null : h("div", { class: "empty-line" }, "Reading the worktree…"),
    trees && !trees.length ? h("div", { class: "empty-line" }, "Nothing to show: no worktree belongs to this task.") : null,
  ].flat().filter(Boolean));
  if (focused) [...el.querySelectorAll("[data-key]")].find((x) => x.dataset.key === focused)?.focus({ preventScroll: true });
}

function worktreeChanges(w) {
  const base = w.base ? [" compared with ", h("code", {}, w.base), w.base_from === "task" ? ", where the task started" : ", the default branch"]
    : w.files ? ": no base branch found, so only uncommitted changes are listed" : null;
  return h("div", { class: "chg-tree" },
    h("div", { class: "chg-note" }, h("code", {}, w.branch || w.name), base),
    pullRequest(w.pr),
    w.error ? h("div", { class: "empty-line", role: "alert" }, `Cannot read this worktree: ${w.error}`)
      : w.files.length ? h("ul", { class: "chg-files" }, w.files.map((f) => changedFile(w, f)))
      : h("div", { class: "empty-line" }, "No changes yet."),
    w.files && w.total > w.files.length ? h("div", { class: "chg-note" }, `${plural(w.total - w.files.length, "more file")} not listed.`) : null);
}

function pullRequest(pr) {
  if (!pr) return null;
  const name = `Pull request #${pr.number}`;
  const link = /^https?:\/\//.test(pr.url || "") ? h("a", { href: pr.url, target: "_blank", rel: "noopener noreferrer" }, name) : name;
  const c = pr.checksSummary;
  const counts = c?.total ? [["passed", "passed"], ["failed", "failed"], ["pending", "running"], ["cancelled", "cancelled"], ["neutral", "neutral"]]
    .filter(([field]) => c[field]).map(([field, word]) => `${c[field]} ${word}`).join(", ") : "";
  const checks = counts || (pr.checksStatus && pr.checksStatus !== "none" ? pr.checksStatus : "");
  return h("div", { class: "chg-note chg-pr" }, link, pr.title ? `: ${pr.title}` : "", pr.state ? `. ${pr.state[0].toUpperCase()}${pr.state.slice(1)}` : "",
    checks ? `. Checks: ${checks}.` : ".");
}

function changedFile(w, f) {
  const key = diffKey(w, f), entry = changes.open.get(key);
  const why = f.outside ? "link out of the worktree" : f.binary ? "binary" : "";
  const parts = [
    h("span", { class: "chg-path" }, f.old_path ? `${f.old_path} → ${f.path}` : f.path),
    f.status === "modified" ? null : h("span", { class: "chg-kind" }, f.status),
    why ? h("span", { class: "chg-kind" }, why) : h("span", {}, lineCounts(f.added, f.removed)),
  ];
  return h("li", {},
    why ? h("div", { class: "chg-file" }, parts)
      : h("button", { class: "chg-file", "data-key": key, "aria-expanded": String(!!entry), onclick: () => toggleDiff(w, f) }, parts),
    entry && !why ? diffView(entry.answer) : null);
}

function diffView(answer) {
  if (!answer) return h("div", { class: "empty-line" }, "Reading the diff…");
  if (answer.error) return h("div", { class: "empty-line", role: "alert" }, `Cannot read the diff: ${answer.error}`);
  if (answer.binary) return h("div", { class: "empty-line" }, "Binary file: no diff.");
  let inHunk = false;
  const lines = answer.diff.replace(/\n$/, "").split("\n").map((line) => {
    const hunk = line.startsWith("@@");
    inHunk ||= hunk;
    const kind = hunk ? "hunk" : inHunk && line[0] === "+" ? "add" : inHunk && line[0] === "-" ? "del" : null;
    return h("span", { class: kind }, line);
  });
  return h("div", {}, h("pre", { class: "chg-diff" }, lines),
    answer.cut ? h("div", { class: "chg-note" }, "Cut at 200 KB: the rest of this diff is not shown.") : null);
}

async function boot() {
  setupChrome();
  // Browsers show their own message, and only to a page the human has interacted with.
  addEventListener("beforeunload", (e) => { if (unsaved()) { e.preventDefault(); e.returnValue = ""; } });
  const snap = document.getElementById("kanvas-snapshot");
  try {
    if (snap.textContent.trim()) await open(snapshotStore(snap));
    else if (location.protocol.startsWith("http")) await open(serverStore());
  } catch (e) {
    console.warn("Kanvas: no board from the page or server", e);
  }
  if (!store) showWelcome();
  poll();
  pollActivity();
  pollChanges();
  refreshBoards().then(watchOthers);
  setInterval(() => { if (document.visibilityState === "visible") refreshBoards(); }, 5000);
  addEventListener("focus", refreshBoards);}

boot();
