// ---------------------------------------------------------------------------
// Rendering
// ---------------------------------------------------------------------------

function matches(t) {
  if (ui.states.size && !ui.states.has(vstate(t))) return false;
  if (ui.groups.size && !ui.groups.has(laneId(t) || "")) return false;
  const q = ui.search.trim().toLowerCase();
  if (!q) return true;
  const g = groupOf(t);
  return [t.id, t.title, t.desc, g ? g.name : "", ...t.notes.map((n) => n.text || "")].some((s) => s.toLowerCase().includes(q));
}

function render() {
  if (!board) return;
  const focused = document.activeElement;
  renderHeader();
  renderProblems();
  $("#graph-view").hidden = ui.view !== "graph";
  $("#board-view").hidden = ui.view !== "board";
  $("#agents-view").hidden = ui.view !== "agents";
  renderPanel();
  if (ui.view === "graph") renderGraph();
  else if (ui.view === "board") renderKanban();
  else renderAgents();
  if (picking) applyPick();
  applyMulti();
  // The board view draws its cards anew, and the focus moves to the new card.
  if (focused?.matches(".kcard") && !focused.isConnected) { const el = shownCard(focused.dataset.id); if (el) focusCard(el); }
}

function renderHeader() {
  const slot = $("#title-slot");
  const titleBtn = slot.querySelector(".board-title");
  if (!ui.editingTitle && titleBtn) {
    titleBtn.querySelector(".t").textContent = titleBtn.title = boardLabel();
  } else if (!ui.editingTitle) {
    slot.replaceChildren(h("button", { class: "board-title", title: boardLabel(), "aria-haspopup": "menu", "aria-expanded": "false", onclick: (e) => dropdown(e.currentTarget, boardMenu()) },
      h("span", { class: "t" }, boardLabel()), icon("chevron")));
  } else if (!slot.querySelector("input")) {
    const input = h("input", { class: "title-input", value: drafts.boardTitle ?? board.title, "aria-label": "Board title" });
    const done = (save) => {
      if (!ui.editingTitle) return;
      ui.editingTitle = false;
      drafts.boardTitle = null;
      const v = input.value.trim();
      if (save && v !== board.title) commit(ops.title(v), { onFail: () => { if (!ui.editingTitle) { ui.editingTitle = true; drafts.boardTitle = v; } } }); else renderHeader();
    };
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") done(true); if (e.key === "Escape") done(false); });
    input.addEventListener("blur", () => done(true));
    slot.replaceChildren(input);
    // A title given back by a failed save does not take the focus from whatever the human does now.
    if (drafts.boardTitle == null) {
      input.focus();
      input.select();
    }
  }

  const counts = Object.fromEntries(VIEW_STATES.map((s) => [s, 0]));
  for (const t of board.tasks) counts[vstate(t)] = (counts[vstate(t)] || 0) + 1;
  $("#chips").replaceChildren(...VIEW_STATES.map((s) => {
    const hidden = s === "done" && prefs.hideDone;
    const on = ui.states.has(s);
    return h("button", {
      class: `schip s-${s}${on ? " on" : ""}${counts[s] ? "" : " zero"}${hidden ? " off" : ""}`,
      "data-tip": hidden ? `${counts[s]} finished task${counts[s] === 1 ? " is" : "s are"} hidden. Click to show them.`
        : on ? `Showing only ${LABEL[s].toLowerCase()} tasks. Click to show all.` : `Show only ${LABEL[s].toLowerCase()} tasks. Shift+click to add to the filter.`,
      "data-key": hidden ? "H" : null,
      "aria-pressed": on ? "true" : "false",
      "aria-label": `${LABEL[s]}: ${counts[s]}`,
      onclick: (e) => {
        if (hidden) return toggleDone();
        if (e.shiftKey) on ? ui.states.delete(s) : ui.states.add(s);
        else if (ui.states.size === 1 && on) ui.states.clear();
        else ui.states = new Set([s]);
        render();
      },
    }, h("span", { class: "dot" }), hidden ? icon("eye-off") : null, h("span", { class: "lbl" }, LABEL[s]), h("b", {}, counts[s]));
  }));

  for (const id of ui.groups) if (id && !board.groups.some((g) => g.id === id)) ui.groups.delete(id);
  const gf = $("#group-filter"), only = ui.groups.size === 1 ? [...ui.groups][0] : null;
  const og = only ? board.groups.find((g) => g.id === only) : null;
  const gname = !ui.groups.size ? "Groups" : only === null ? `${ui.groups.size} groups` : og ? og.name : "No group";
  gf.hidden = !board.groups.length && !ui.groups.size;
  gf.classList.toggle("on", ui.groups.size > 0);
  gf.style.setProperty("--g", og ? groupColor(og) : "var(--accent)");
  gf.replaceChildren(groupTag(og ? groupColor(og) : null), h("span", { class: "lbl" }, gname), icon("chevron"));
  gf.dataset.tip = ui.groups.size ? `Showing only ${only === null ? `${ui.groups.size} groups` : gname}. Click to change.` : "Show only some groups";
  gf.setAttribute("aria-label", ui.groups.size ? `Filter by group: ${gname}` : "Filter by group");

  const fb = $("#filter"), filtering = ui.states.size + ui.groups.size + (ui.search ? 1 : 0);
  fb.classList.toggle("on", filtering > 0);
  fb.setAttribute("aria-label", filtering ? "Filters: some tasks are filtered out" : "Filters");

  renderInboxButton();
  const hd = $("#hide-done");
  hd.classList.toggle("on", !!prefs.hideDone);
  hd.setAttribute("aria-pressed", String(!!prefs.hideDone));
  hd.dataset.tip = prefs.hideDone ? `${counts.done} finished task${counts.done === 1 ? " is" : "s are"} hidden. Click to show them.` : "Hide finished tasks";
  hd.setAttribute("aria-label", "Hide finished tasks");
  hd.replaceChildren(icon(prefs.hideDone ? "eye-off" : "eye"));

  const total = board.tasks.length || 1;
  $("#progress").replaceChildren(...["done", "review", "doing", "todo", "blocked", "proposed"].map((s) =>
    h("span", { class: `s-${s}`, style: `flex-grow:${counts[s] / total}` })));
  $("#meter").dataset.tip = `${counts.done} of ${board.tasks.length} tasks done`;
  $("#meter").setAttribute("aria-label", $("#meter").dataset.tip);
  $("#meter-pct").textContent = `${Math.round((100 * counts.done) / total)}%`;
  const targets = board.tasks.filter(isYoloTarget), stops = board.tasks.filter((t) => isYoloStop(t) && openBefore(t).length);
  const ends = board.tasks.filter((t) => targets.includes(t) || stops.includes(t));
  const charged = board.tasks.filter((t) => yoloVia(t) && t.state !== "proposed").length;
  const chip = $("#yolo-chip");
  chip.hidden = !ends.length;
  if (ends.length) {
    const ids = (ts) => ts.map((t) => t.id).join(", ");
    const what = andList([targets.length ? `YOLO on ${ids(targets)}` : null, stops.length ? `YOLO before ${ids(stops)}` : null].filter(Boolean));
    const tasks = `${charged} task${charged === 1 ? "" : "s"}`;
    chip.replaceChildren(icon("zap"), h("span", { class: "lbl" }, "YOLO"), h("b", {}, charged));
    chip.dataset.tip = `${what}: agents take on ${tasks} without approval${targets.length ? ` and send ${targets.length > 1 ? "these" : "it"} to you for review` : ""}${stops.length ? `, and stop before ${ids(stops)} until you say so` : ""}. Click to open ${ends.length > 1 ? "them one by one" : "it"}.`;
    chip.setAttribute("aria-label", `${what}: ${tasks} without approval`);
    chip.onclick = () => { const i = ends.findIndex((t) => same(t.id, ui.selected)); select(ends[(i + 1) % ends.length].id); };
  }
  $("#view-agents").hidden = !servesAgents();
  for (const v of ["graph", "board", "agents"]) {
    const btn = $(`#view-${v}`);
    btn.classList.toggle("on", ui.view === v);
    btn.setAttribute("aria-pressed", ui.view === v ? "true" : "false");
  }
}

function renderProblems() {
  const { errors, warnings } = problemsOf(board);
  const el = $("#problems");
  const all = [...errors, ...warnings];
  el.hidden = !all.length;
  if (!all.length) return;
  el.className = `banner${errors.length ? " error" : ""}`;
  const expanded = el.dataset.expanded === "1";
  const shown = expanded ? all : all.slice(0, 1);
  const plural = (n, word) => `${n} ${word}${n > 1 ? "s" : ""}`;
  const summary = [errors.length ? plural(errors.length, "error") : "", warnings.length ? plural(warnings.length, "warning") : ""].filter(Boolean).join(", ");
  el.replaceChildren(...compact(
    h("strong", {}, summary),
    h("ul", {}, shown.map((p) => h("li", {}, p))),
    all.length > 1 ? h("button", { onclick: () => { el.dataset.expanded = expanded ? "0" : "1"; renderProblems(); } }, expanded ? "Show less" : `Show all ${all.length}`) : null,
  ));
}

