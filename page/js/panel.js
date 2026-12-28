// Detail panel ---------------------------------------------------------------

// On phones the panel covers the board, so opening it adds a history entry and the phone's back gesture closes it.
function select(id) {
  const t = id ? get(id) : null, was = ui.selected;
  // The graph keeps focus where it was, and the panel does not refresh while one of its text fields has it.
  const panel = $("#panel"), field = document.activeElement;
  if ((t ? t.id : null) !== was && field !== panel && panel.contains(field)) field.blur();
  const keptTitle = drafts.title;
  ui.selected = t ? t.id : null;
  ui.editingDesc = false;
  drafts.desc = drafts.descBase = null;
  ui.editingNote = null;
  drafts.noteEdit = null;
  discardNoteEditImages();
  drafts.title = null;
  if (keptTitle != null && was) giveBack(was, () => { drafts.title = keptTitle; });
  const back = ui.selected ? drafts.back.get(key(ui.selected)) : null;
  if (back) { drafts.back.delete(key(ui.selected)); for (const put of back) giveBack(ui.selected, put); }
  const url = ui.selected ? `#${encodeURIComponent(ui.selected)}` : location.pathname + location.search;
  if (!was && ui.selected && phone.matches) history.pushState({ panel: true }, "", url);
  else if (was && !ui.selected && history.state?.panel) history.back();
  else history.replaceState(history.state, "", url);
  render();
  if (ui.selected) reveal(ui.selected);
}

// Text from a save that failed goes back into its editor: at once when its task is open, else when it opens again.
// `put` returns false while that editor holds other text.
function giveBack(id, put) {
  if (same(ui.selected, id) && put() !== false) return;
  const k = key(id);
  drafts.back.set(k, [...(drafts.back.get(k) || []), put]);
}

function depRow(d, onRemove) {
  const t = get(d), vs = t ? vstate(t) : "blocked";
  return h("div", { class: `dep s-${vs}`, onclick: () => t && select(t.id), title: t ? `${t.id} · ${LABEL[vs]}` : "Missing task" },
    h("span", { class: "dot" }), h("span", { class: "cid" }, t ? t.id : d), h("span", { class: "t" }, t ? t.title : "missing task"),
    h("span", { class: "st" }, t ? LABEL[vs] : "Missing"),
    onRemove && !store.readOnly ? h("button", { title: "Remove dependency", "aria-label": "Remove dependency", onclick: (e) => { e.stopPropagation(); onRemove(); } }, icon("x")) : null);
}

const moveTo = (t, state) => undoable(ops.state(t.id, seenOf(t), state), moveWords(t.state, state)[0].replace("%", t.id));
const unlink = (id, dep) => undoable(ops.removeDep(id, dep), `${id} no longer waits for ${dep}`);

// `asks` marks moves that open a dialog first.
function stateMoves(t) {
  const to = (state) => () => moveTo(t, state);
  switch (vstate(t)) {
    case "proposed": return [{ label: "Approve", icon: "check", run: to("todo"), to: "todo", primary: true },
      ...(changeRequest(t) ? [] : [{ label: "Ask for changes", icon: "edit", run: () => askChanges(t), asks: true }]),
      { label: "Reject", icon: "trash", run: () => removeTask(t), danger: true, asks: true }];
    case "todo": return [{ label: "Start", icon: "play", run: to("doing"), to: "doing", primary: true }];
    case "doing": return [{ label: "Send to review", icon: "check", run: to("review"), to: "review", primary: true }, { label: "Mark done", icon: "check", run: to("done"), to: "done" }, { label: "Pause", icon: "pause", run: to("todo"), to: "todo" }];
    case "review": return [{ label: "Mark done", icon: "check", run: () => review(t, "done"), to: "done", primary: true }, { label: "Send back", icon: "back", run: () => sendBack(t), to: "todo", asks: true }];
    case "done": return [{ label: "Reopen", icon: "back", run: to("todo"), to: "todo" }];
    default: return [];
  }
}

// Agents do every task of a YOLO chain, and stop before the tasks marked for that. Where a task of a chain stands:
// `chain` names the task the chain ends with, `own` says the chain is the task's own, and `canStop` that something
// before the task is left for the agents. null for tasks outside a chain.
function yoloSwitch(t) {
  const stop = isYoloStop(t), target = isYoloTarget(t), via = yoloVia(t);
  if (!stop && !target && !(via && (t.state === "proposed" || t.state === "todo"))) return null;
  const holder = stop ? yoloHolder(t) : null, own = target || (stop && !holder);
  return { stop, own, chain: own ? t.id : holder ? holder.id : via, canStop: stop || !own || openBefore(t).length > 0 };
}

function setYolo(t, mode) {
  return undoable(ops.yolo(t.id, mode), mode === "off" ? `YOLO is off for ${t.id}` : mode === "before" ? `YOLO stops before ${t.id}` : `Agents do ${t.id} too`);
}

// Whether YOLO does a task of its chain or stops before it, the current choice pressed.
function yoloTrack(t, sw, picked = () => {}) {
  const side = (mode, on, ic, label, tip) => h("button", { type: "button", class: on ? "on" : null, "aria-pressed": String(on), title: tip,
    onclick: () => { picked(); if (!on) setYolo(t, mode); } }, icon(ic), label);
  return h("div", { class: "track yolo-track", role: "group", "aria-label": `YOLO at ${t.id}` },
    side("on", !sw.stop, "zap", "Do it too", sw.own ? `Agents finish everything ${t.id} depends on, then ${t.id}, and send it to you for review` : `Agents do ${t.id} without approval or review`),
    side("before", sw.stop, "stop", "Stop before", `Agents finish everything ${t.id} depends on, then wait for you before starting ${t.id}`));
}

// The YOLO part of a task's menu.
function yoloMenu(t) {
  const sw = yoloSwitch(t), off = { label: "Turn off YOLO", icon: "x", run: () => setYolo(t, "off") };
  if (sw) return [
    { head: h("span", { class: "yolo-head" }, icon(sw.stop && sw.own ? "stop" : "zap"), yoloEnd(sw.chain)) },
    sw.canStop ? { node: yoloTrack(t, sw, () => closeMenu(true)) } : null,
    sw.own ? off : null,
  ];
  if (t.yolo) return [{ ...off, icon: "zap" }];
  if (t.state === "review" || t.state === "done") return [];
  const via = yoloVia(t);
  if (via) return [{ head: `Covered by ${yoloEnd(via)}` }];
  return [
    { label: "YOLO up to here…", icon: "zap", run: () => startYolo(t, "on") },
    openBefore(t).length ? { label: "YOLO before this…", icon: "stop", run: () => startYolo(t, "before") } : null,
  ];
}

// Turns YOLO on up to `t` after saying what that does. When something before `t` is unfinished, the human chooses
// whether agents do `t` too or stop before it.
async function startYolo(t, mode) {
  if (!prefs.skipYoloWarning) {
    const before = openBefore(t), inner = before.filter((x) => x.yolo).map((x) => x.id);
    const stops = before.filter(yoloStop).map((x) => x.id), agents = before.length - stops.length;
    const count = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
    const names = (ids) => (ids.length > 1 ? `${ids.slice(0, -1).join(", ")} and ${ids[ids.length - 1]}` : ids[0]);
    const lead = agents ? `Agents finish the ${count(agents, "unfinished task")} ${t.id} depends on without approval or review${stops.length ? `, stopping before ${names(stops)}` : ""}.`
      : before.length ? `YOLO already stops before ${names(stops)}, which ${t.id} depends on.`
      : `Agents may start ${t.id} without approval and send it to you for review.`;
    const proposals = before.filter((x) => x.state === "proposed" && !yoloStop(x)).length + (!before.length && t.state === "proposed" ? 1 : 0);
    const reviews = before.filter((x) => x.state === "review").length;
    const effects = [proposals ? `approves ${count(proposals, "proposal")}` : null, reviews ? `marks ${count(reviews, "review")} done` : null].filter(Boolean);
    const choice = (value, ic, title, text) => h("label", { class: "yolo-choice" },
      h("input", { type: "radio", name: "mode", value, checked: value === mode }), icon(ic), h("span", {}, h("b", {}, title), text));
    const data = await modal(`YOLO up to ${t.id}?`, [
      h("p", {}, `${lead}${inner.length ? ` This takes over the YOLO on ${names(inner)}.` : ""}${effects.length ? ` This ${effects.join(" and ")} now.` : ""}`),
      before.length ? h("div", { class: "yolo-choices", role: "radiogroup", "aria-label": `YOLO at ${t.id}` },
        choice("on", "zap", `Do ${t.id} too`, t.state === "proposed" ? "This approves it. Then it comes to you for review." : "Then it comes to you for review."),
        choice("before", "stop", `Stop before ${t.id}`, "Agents wait for you before starting it.")) : null,
      h("label", { class: "check" }, h("input", { type: "checkbox", name: "skip" }), "Don't ask again"),
    ], { ok: [icon("zap"), "YOLO"], okClass: "yolo-go" });
    if (!data) return;
    if (data.get("skip")) { prefs.skipYoloWarning = true; savePrefs(); }
    mode = data.get("mode") || mode;
  }
  const said = mode === "before" ? `YOLO is on and stops before ${t.id}` : `YOLO is on up to ${t.id}`;
  if (await undoable(ops.yolo(t.id, mode), said)) zap(t.id, mode === "before");
}

function zap(id, before = false) {
  if (!lastLayout) return;
  const chain = [...upstreamOf(board, id)].filter((k) => cardEls.has(k) && lastLayout.pos.has(k) && IX.get(k).state !== "done" && !(before && k === key(id)));
  const along = (k) => (lastLayout.vertical ? lastLayout.pos.get(k).y : lastLayout.pos.get(k).x);
  const start = Math.min(...chain.map(along));
  for (const k of chain) {
    const el = cardEls.get(k);
    el.classList.remove("zap");
    void el.offsetWidth;
    el.style.animationDelay = `${Math.min(1200, (along(k) - start) * 0.9)}ms`;
    el.classList.add("zap");
  }
}

// The panel sits left of the graph, so opening or closing it moves the viewport; the view shifts to keep the cards still.
function showPanel(panel, open) {
  if (panel.hidden === !open) return;
  const closing = open ? 0 : panel.offsetWidth;
  panel.hidden = !open;
  const moved = open ? panel.offsetWidth : -closing;
  if (moved && getComputedStyle(panel).position === "static") { view.x -= moved; applyView(false); }
}

const tabbables = (root) => [...root.querySelectorAll("a[href], button, input, textarea, select, [tabindex]")]
  .filter((el) => el.tabIndex >= 0 && !el.disabled && el.getClientRects().length);
const controlName = (el) => `${el.tagName} ${el.getAttribute("aria-label") || el.textContent.trim()}`;
// Leaving a text field from the keyboard lands on the panel, so Tab and Escape carry on from there.
const focusPanel = (field) => { if (!field || document.activeElement !== field) $("#panel").focus({ preventScroll: true }); };

// After a re-render, focus goes to the same control if it is still there, else to the one in its place.
function keepPanelFocus(panel, render) {
  const el = document.activeElement, all = tabbables(panel);
  const was = panel.contains(el) && el !== panel ? { task: panel.dataset.task, name: controlName(el), at: all.indexOf(el) } : null;
  render();
  panel.dataset.task = ui.selected;
  if (!was) return;
  if (was.task !== ui.selected) return panel.focus({ preventScroll: true });
  const now = tabbables(panel), named = now.filter((x) => controlName(x) === was.name);
  const near = (x) => Math.abs(now.indexOf(x) - was.at);
  const target = named.length ? named.reduce((a, b) => (near(b) < near(a) ? b : a)) : now[Math.min(was.at, now.length - 1)];
  (target || panel).focus({ preventScroll: true });
}

function renderPanel() {
  const panel = $("#panel");
  const t = ui.selected && get(ui.selected);
  if (!t) { showPanel(panel, false); return; }
  if (panel.contains(document.activeElement) && document.activeElement.matches("input:not([type=checkbox]), textarea, select")) {
    ui.panelStale = true;
    return;
  }
  ui.panelStale = false;
  // A task opens at the top. Rebuilding the panel lets the browser shift its scroll position as text areas grow, so a
  // re-render of the same task puts back the reader's place.
  const place = !panel.hidden && same(panel.dataset.task, t.id) ? panel.scrollTop : 0;
  keepPanelFocus(panel, () => fillPanel(panel, t));
  panel.scrollTop = place;
}

function fillPanel(panel, t) {
  showPanel(panel, true);
  const vs = vstate(t), ro = !!store.readOnly;
  const kids = dependents(t);
  const last = t.notes[t.notes.length - 1];
  // The block under the title shows the latest note of work under way or finished, and a proposal's open request for changes.
  const top = openQuestion(t) || (["doing", "review", "done"].includes(vs) ? last : vs === "proposed" ? changeRequest(t) : null) || null;

  const title = h("textarea", { class: "p-title", rows: 1, value: drafts.title ?? t.title, "aria-label": "Title", readonly: ro, spellcheck: "false" });
  title.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); focusPanel(); } if (e.key === "Escape") { title.value = t.title; focusPanel(); } });
  title.addEventListener("input", () => autosize(title));
  // Saved on blur: a title given back by a failed save fires no change event, and Enter must still save it.
  title.addEventListener("blur", () => {
    const v = title.value.replace(/\s+/g, " ").trim();
    drafts.title = null;
    if (v && v !== t.title) commit(ops.set(t.id, { title: v }, { title: t.title }), { onFail: () => giveBack(t.id, () => { drafts.title = v; }) });
    else title.value = t.title;
  });

  const g = board.groups.find((x) => x.id === t.group);
  const gColor = g ? groupColor(g) : "var(--faint)";
  const below = (fn, right) => (e) => dropdown(e.currentTarget, fn(), { alignRight: right, gap: 4 });
  const head = h("div", { class: "p-head" },
    h("button", { class: "ghost p-back", "aria-label": `Back to the ${ui.view}`, onclick: () => select(null) }, icon("left")),
    h("button", { class: "cid", title: "Copy ID", onclick: () => copy(t.id) }, t.id),
    ro ? h("span", { class: `badge s-${vs}` }, LABEL[vs])
      : h("button", { class: `pick badge s-${vs}`, title: "Change the state", "aria-haspopup": "menu", "aria-expanded": "false", onclick: below(() => stateMenu(t)) }, LABEL[vs], icon("chevron")),
    ro ? (g ? h("span", { class: "gpick pick", title: g.name }, groupTag(gColor), h("span", { class: "gname" }, g.name)) : null)
      : h("button", { class: "gpick pick", title: g ? `${g.name}. Change the group` : "Change the group", "aria-haspopup": "menu", "aria-expanded": "false", onclick: below(() => groupMenu(t)) }, groupTag(gColor), h("span", { class: "gname" }, g ? g.name : "No group"), icon("chevron")),
    h("span", { class: "spacer" }),
    h("button", { class: "ghost icon-btn", title: "More", "aria-label": "More actions", "aria-haspopup": "menu", "aria-expanded": "false", onclick: below(() => panelMenu(t), true) }, icon("more")),
    h("button", { class: "ghost icon-btn p-close", title: "Close (Esc)", "aria-label": "Close", onclick: () => select(null) }, icon("x")));

  let desc;
  if (ui.editingDesc && !ro) {
    const base = drafts.descBase ?? t.desc, clash = base !== t.desc;
    const ta = h("textarea", { value: drafts.desc ?? t.desc, placeholder: "Describe the task. Markdown works.", "aria-label": "Description" });
    const close = () => { ui.editingDesc = false; drafts.desc = drafts.descBase = null; ta.blur(); };
    const save = () => {
      const v = ta.value.trim(), now = get(t.id) || t;
      // The panel does not refresh while the editor has focus, so an agent's edit may not be on screen yet.
      if (now.desc !== base && !clash) { drafts.desc = ta.value; drafts.descBase = base; ta.blur(); renderPanel(); return; }
      close();
      if (v === now.desc) { renderPanel(); return; }
      // An editor the human opened again since started from this text, so what they typed there stays.
      const back = () => { if (ui.editingDesc && drafts.desc != null) return; ui.editingDesc = true; drafts.desc = v; drafts.descBase = now.desc; };
      commit(ops.set(t.id, { desc: v }, { desc: now.desc }), { onFail: () => giveBack(t.id, back) });
    };
    const cancel = () => { close(); renderPanel(); };
    ta.addEventListener("input", () => { drafts.desc = ta.value; });
    ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { save(); focusPanel(ta); } if (e.key === "Escape") { e.stopPropagation(); cancel(); focusPanel(); } });
    desc = h("div", { class: "desc-edit" }, clash ? h("div", { class: "desc-clash", role: "alert" },
      h("p", {}, "An agent changed this description while you were editing. Saving replaces their version with yours."),
      h("details", {}, h("summary", {}, "Their version"), h("div", { class: "md", html: markdown(t.desc || "*Empty*") }))) : null,
    ta, h("div", { class: "row-end" }, h("span", { class: "hint" }, keyLabel("Ctrl+Enter to save")), h("button", { onclick: cancel }, "Cancel"), h("button", { class: "primary", onclick: save }, "Save")));
    if (ui.focusDesc) {
      ui.focusDesc = false;
      setTimeout(() => { ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length); }, 0);
    }
  } else if (t.desc) {
    desc = h("div", { class: "md", html: markdown(t.desc), ondblclick: ro ? null : (e) => { if (!e.target.closest(".tick")) editDesc(); } });
    if (!ro) tickable(desc, t);
  } else {
    desc = ro ? null : h("button", { class: "ghost add-line", onclick: editDesc }, icon("plus"), "Add a description");
  }
  const checks = taskItems(t.desc).map((x) => x.checked);
  const done = checks.filter(Boolean).length;

  let images = drafts.noteImages.get(t.id);
  if (!images) {
    images = imageComposer(drafts.note.get(t.id) || "", { rows: 1, placeholder: "Add a note for your agent or yourself", "aria-label": "New note" });
    if (!ro) drafts.noteImages.set(t.id, images);
  }
  const noteBox = images.ta;
  const filled = () => !!noteBox.value || images.hasFiles();
  const cancelNote = () => {
    if (images.saving) return;
    images.dispose(); noteBox.value = ""; drafts.note.delete(t.id);
    noteBox.dispatchEvent(new Event("input"));
  };
  const addNoteNow = async () => {
    if (images.saving || (!noteBox.value.trim() && !images.hasFiles())) return;
    images.saving = true; images.el.inert = true;
    add.disabled = cancel.disabled = true;
    uploads++;
    try {
      const v = (await images.upload()).trim();
      let failed = false;
      const queued = await commit(ops.note(t.id, v), { onFail: () => { failed = true; } });
      await saveQueue;
      if (queued && !failed) {
        images.dispose(); noteBox.value = ""; drafts.note.delete(t.id);
        noteBox.blur();
      }
    } catch (e) { toast(`Cannot add note: ${e.message}`, "error"); }
    finally {
      uploads--; images.saving = false; images.el.inert = false;
      add.disabled = cancel.disabled = false;
      renderPanel();
    }
  };
  const add = h("button", { class: "primary", disabled: images.saving, onclick: addNoteNow }, icon("note"), "Add note");
  const cancel = h("button", { disabled: images.saving, onclick: cancelNote }, "Cancel");
  const form = ro ? null : h("div", { class: `note-form${filled() ? " filled" : ""}` }, images.el,
    h("div", { class: "row-end" }, h("span", { class: "hint" }, keyLabel("Markdown · Ctrl+Enter")), cancel, add));
  noteBox.oninput = () => { drafts.note.set(t.id, noteBox.value); form?.classList.toggle("filled", filled()); autosize(noteBox); };
  noteBox.onkeydown = (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); addNoteNow(); } if (e.key === "Escape") focusPanel(); };
  const earlier = t.notes.filter((n) => n !== top);

  panel.replaceChildren(head,
    h("div", { class: "p-body" },
      title,
      nowCard(t, vs, ro, top),
      desc ? h("section", { class: "p-sec" },
        t.desc || ui.editingDesc ? h("div", { class: "section-head" }, "Description",
          checks.length ? [h("span", { class: "lane-bar", title: `${done} of ${checks.length} checked` }, h("i", { style: `width:${(100 * done) / checks.length}%` })), h("span", { class: "count" }, `${done}/${checks.length}`)] : null,
          ro || ui.editingDesc ? null : h("button", { class: "ghost", title: "Edit the description (or double-click it)", onclick: editDesc }, icon("edit"), "Edit")) : null,
        desc) : null,
      ro && !t.deps.length && !kids.length ? null : h("section", { class: "p-sec" },
        h("div", { class: "section-head" }, "Dependencies",
          ro ? null : h("button", { class: "ghost", title: "Add tasks that block this one", onclick: () => addDepDialog(t) }, icon("plus"), "Add")),
        t.deps.length || kids.length ? h("div", { class: "rel" },
          t.deps.length ? [h("div", { class: "rel-label" }, "Blocked by"), t.deps.map((d) => depRow(d, () => unlink(t.id, d)))] : null,
          kids.length ? [h("div", { class: "rel-label" }, "Blocks"), kids.map((k) => depRow(k.id))] : null)
          : h("div", { class: "empty-line" }, "None yet.")),
      changesSection(t),
      taskMemorySection(t),
      h("section", { class: "p-sec" },
        h("div", { class: "section-head" }, top && top === last && earlier.length ? "Earlier notes" : "Notes", earlier.length ? h("span", { class: "count" }, earlier.length) : null),
        earlier.length ? h("div", { class: "notes" }, earlier.map((n) => noteEl(t, n, ro)))
          : top ? null : h("div", { class: "empty-line" }, "No notes yet."),
        form),
      timelineSection(t),
    ),
  );
  for (const ta of panel.querySelectorAll("textarea")) autosize(ta);
  for (const a of panel.querySelectorAll("a.tref")) a.addEventListener("click", (e) => { e.preventDefault(); select(a.dataset.ref); });
}

function editDesc() { ui.editingDesc = true; ui.focusDesc = true; drafts.descBase = get(ui.selected)?.desc ?? null; renderPanel(); }

// Lets the checkboxes of a rendered description be ticked in place; taskItems() lists them in the same order.
function tickable(el, t) {
  const boxes = el.querySelectorAll("input[type=checkbox]"), items = taskItems(t.desc);
  if (boxes.length !== items.length) return;
  boxes.forEach((box, i) => {
    const { text } = items[i], rank = items.slice(0, i).filter((x) => x.text === text).length;
    const tick = h("label", { class: "tick" });
    box.replaceWith(tick);
    tick.append(box);
    box.disabled = false;
    box.setAttribute("aria-label", [...box.closest("li").childNodes].filter((n) => !/^[OU]L$/.test(n.nodeName)).map((n) => n.textContent).join("").trim());
    box.addEventListener("change", () => commit(ops.checkItem(t.id, text, rank, box.checked)).then((ok) => ok || renderPanel()));
  });
}

function autosize(ta) {
  if (ta.closest(".desc-edit")) return;
  ta.style.height = "auto";
  ta.style.height = `${ta.scrollHeight + 2}px`;
}

// The block under the title: where the task stands, what matters for that state, and what to do next.
function nowCard(t, vs, ro, note) {
  const ref = (id) => h("a", { class: "tref", href: `#${id}`, "data-ref": id }, id);
  const list = (ids) => ids.map((id, i) => [i ? (i === ids.length - 1 ? " and " : ", ") : "", ref(id)]);
  const who = note ? h("span", { class: "now-who", title: noteTimes(note) }, agentMark(note.by || "?"), `${note.by || "?"} · ${ago(note.at)}${note.edited ? ` · edited ${ago(note.edited)}` : ""}`)
    : vs === "proposed" && t.by ? h("span", { class: "now-who", title: t.at ? new Date(t.at).toLocaleString() : null }, agentMark(t.by), t.at ? `${t.by} · ${ago(t.at)}` : t.by)
    : null;
  const editing = note && !ro && isEditingNote(t, note);
  const waits = unmet(t), q = note && note === openQuestion(t) ? note : null, by = q ? q.by || "the agent" : null;
  const cr = note && note === changeRequest(t) ? note : null, author = t.by && t.by !== "human" ? t.by : "the agent";
  const dismiss = () => undoable(ops.note(t.id, "Dismissed the question: no reply is coming in the chat."), "Question dismissed");
  const say = () => h("button", { class: "say", title: "Copy", onclick: () => copy(`work on ${t.id}`) }, `work on ${t.id}`, icon("copy"));
  const mine = vs === "doing" && startedBy(t) === "human";
  const [mark, headline, body] = q ? [icon("ask"), "Waiting for your reply", null] : cr ? [icon("edit"), "Changes requested", null] : {
    proposed: [icon("spark"), "Proposed", h("p", {}, "Approve it to make it available for work, ask for changes, or reject it.")],
    blocked: [icon("lock"), "Blocked", h("p", {}, "Starts when ", list(waits), waits.length > 1 ? " are done." : " is done.")],
    todo: [icon("play"), "Ready to start", ro ? null : h("p", {}, "Start it yourself, or tell an agent ", say())],
    doing: [mine ? icon("play") : h("i", { class: "live" }), "In progress", null],
    review: [icon("check"), "Ready for your review", null],
    done: [icon("check"), "Done", null],
  }[vs];
  const via = yoloVia(t), complete = t.yolo && t.state === "review", stop = isYoloStop(t), holder = stop ? yoloHolder(t) : null;
  const stops = isYoloTarget(t) ? openBefore(t).filter(yoloStop).map((x) => x.id) : [];
  const chain = (id) => [yoloStop(get(id) || {}) ? "YOLO before " : "YOLO up to ", ref(id)];
  const sw = ro || editing ? null : yoloSwitch(t), track = sw && sw.canStop ? yoloTrack(t, sw) : null;
  const off = !ro && (t.yolo || (sw && sw.own)) ? h("button", { onclick: () => setYolo(t, "off") }, "Turn off") : null;
  const yolo = via || complete || stop ? h("div", { class: "now-yolo" },
    h("div", { class: "now-yolo-line" }, icon(stop ? "stop" : "zap"),
      h("span", {}, complete ? ["YOLO chain complete.", via ? [" The ", chain(via), " waits for your review."] : null]
        : stop ? [openBefore(t).length ? "YOLO stops here: agents finish everything it depends on without approval or review, then wait for you." : "YOLO stops here: agents start it only when you say so.",
          holder ? [` Once ${t.id} is done, they go on with the `, chain(holder.id), "."] : null]
        : !same(via, t.id) && t.state === "proposed" ? ["In the ", chain(via), ": once you approve it, agents finish it without review."]
        : !same(via, t.id) ? ["Covered by ", chain(via), ": no approval or review needed."]
        : ["YOLO: agents finish what it needs, then send it to you for review.", stops.length ? [" On the way, they stop before ", list(stops), "."] : null]),
      track ? null : off),
    track ? h("div", { class: "now-yolo-pick" }, track, off) : null) : null;
  const ya = ro || editing || t.yolo || via || stop || !["proposed", "todo", "blocked"].includes(vs) ? null
    : { label: "YOLO up to here…", icon: "zap", run: () => startYolo(t, "on") };
  const moves = ro || editing ? [] : stateMoves(t);
  const gone = q && !ro && !editing ? h("button", { class: "dismiss", title: "No reply is coming in the chat: clear the question with a note", onclick: dismiss }, icon("x"), "Dismiss") : null;
  return h("div", { class: `now s-${q ? "ask" : vs}` },
    h("div", { class: "now-head" }, mark, headline, who, note && !ro && !editing ? noteEditBtn(t, note) : null),
    editing ? noteEditor(t, note)
      : note ? h("div", { class: "now-body md", html: markdown(q ? questionText(q) : cr ? changesText(cr) : note.text || ""), ondblclick: ro ? null : () => editNote(t, note) })
      : body ? h("div", { class: "now-body md" }, body) : null,
    q && !editing ? h("div", { class: "now-hint" }, h("span", {}, `Reply in ${by}'s chat. This clears when ${by} carries on.`), gone) : null,
    cr && !editing ? h("div", { class: "now-hint" }, h("span", {}, `Waiting for ${author} to revise it. The next note from an agent clears the request, unless it starts with "${WAITING}".`)) : null,
    mine && !q && !ro && !editing ? h("div", { class: "now-hint" }, h("span", {}, "You started it. An agent you tell to ", say(), " takes it over.")) : null,
    yolo,
    moves.length || ya ? h("div", { class: "now-actions" },
      moves.map((m) => h("button", { class: m.primary ? `primary to s-${m.to}` : m.danger ? "danger" : "", title: m.to && !m.primary ? `Moves it to ${LABEL[m.to]}` : null, onclick: m.run }, icon(m.icon), m.label)),
      ya ? h("button", { class: "yolo-btn", onclick: ya.run }, icon(ya.icon), ya.label) : null) : null);
}

function stateMenu(t) {
  return [{ head: "Move to" }, ...STATES.map((s) => ({
    label: [h("span", { class: `dot s-${s}` }), LABEL[s]], icon: s === t.state ? "check" : null, checked: s === t.state,
    run: () => { if (s !== t.state) moveTo(t, s); },
  }))];
}

function groupMenu(t) {
  return [{ head: "Group" }, ...board.groups.map((g, i) => ({
    label: [groupTag(GROUP_COLORS[i % GROUP_COLORS.length]), g.name], icon: g.id === t.group ? "check" : null, checked: g.id === t.group,
    run: () => { if (g.id !== t.group) commit(ops.set(t.id, { group: g.id }, { group: t.group })); },
  })), "sep", { label: "No group", icon: t.group ? null : "check", checked: !t.group, run: () => { if (t.group) commit(ops.set(t.id, { group: null }, { group: t.group })); } }];
}

function panelMenu(t) {
  const say = { label: `Copy "work on ${t.id}"`, icon: "copy", run: () => copy(`work on ${t.id}`) };
  return cardMenu(t).filter((it) => !(it && (it.icon === "open" || it.to))).flatMap((it) => (it && it.icon === "copy" ? [it, say] : [it]));
}

function noteEl(t, n, ro) {
  const by = String(n.by || "?");
  const editing = !ro && isEditingNote(t, n);
  return h("div", { class: "note" },
    h("div", { class: "avatar", style: `--a:${by === "human" ? "#64748b" : colorFor(by)}`, title: by }, by.slice(0, 1)),
    h("div", { class: "note-main" },
      h("div", { class: "note-meta", title: noteTimes(n) }, h("b", {}, by), " · ", ago(n.at), n.edited ? ` · edited ${ago(n.edited)}` : null, ro || editing ? null : noteEditBtn(t, n)),
      editing ? noteEditor(t, n) : h("div", { class: "note-text md", html: markdown(n.text || ""), ondblclick: ro ? null : () => editNote(t, n) })));
}

function noteTimes(n) {
  const at = (iso) => (Date.parse(iso) ? new Date(iso).toLocaleString() : iso || "");
  return n.edited ? `Written ${at(n.at)}\nEdited ${at(n.edited)}` : at(n.at);
}

function isEditingNote(t, n) {
  const e = ui.editingNote;
  return !!e && same(e.id, t.id) && sameNote(e, n) && e.rank === noteRank(t, n);
}

function discardNoteEditImages() {
  // A save that is already under way owns its files until it succeeds or restores the draft.
  if (drafts.noteEditImages && !drafts.noteEditImages.saving) drafts.noteEditImages.dispose();
  drafts.noteEditImages = null;
}

function editNote(t, n) {
  discardNoteEditImages();
  ui.editingNote = { id: t.id, at: n.at, by: n.by, text: n.text, rank: noteRank(t, n) };
  ui.focusNote = true;
  drafts.noteEdit = null;
  renderPanel();
}

function noteEditBtn(t, n) {
  return h("button", { class: "ghost icon-btn note-btn", title: "Edit or delete the note (or double-click it)", "aria-label": "Edit note", onclick: () => editNote(t, n) }, icon("edit"));
}

function noteEditor(t, n) {
  const session = ui.editingNote;
  const images = drafts.noteEditImages ||= imageComposer(drafts.noteEdit ?? n.text ?? "", { rows: 2, "aria-label": "Edit note" });
  const ta = images.ta;
  const close = () => {
    if (ui.editingNote !== session) return;
    ui.editingNote = null; drafts.noteEdit = null; drafts.noteEditImages = null; ta.blur();
  };
  const cancel = () => { if (images.saving) return; images.dispose(); close(); renderPanel(); };
  const save = async () => {
    if (images.saving) return;
    if (!ta.value.trim() && !images.hasFiles()) return ta.focus();
    const rank = session.rank;
    images.saving = true; images.el.inert = true;
    controls.inert = true;
    uploads++;
    let failed = false;
    const back = () => {
      giveBack(t.id, () => {
        if (ui.editingNote && ui.editingNote !== session) return false;
        ui.editingNote = session; drafts.noteEdit = ta.value; drafts.noteEditImages = images;
      });
    };
    try {
      const v = (await images.upload()).trim();
      if (v !== n.text) {
        const queued = await commit(ops.editNote(t.id, n, rank, v), { onFail: () => { failed = true; back(); } });
        if (!queued) failed = true;
        await saveQueue;
      }
      if (!failed) { close(); images.dispose(); }
    } catch (e) { failed = true; back(); toast(`Cannot save note: ${e.message}`, "error"); }
    finally {
      uploads--; images.saving = false; images.el.inert = false; controls.inert = false;
      renderPanel();
    }
  };
  const remove = () => { if (images.saving) return; images.dispose(); close(); undoable(ops.removeNote(t.id, n, session.rank), "Note deleted"); };
  ta.oninput = () => { drafts.noteEdit = ta.value; autosize(ta); };
  ta.onkeydown = (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); save(); } if (e.key === "Escape") { e.stopPropagation(); cancel(); focusPanel(); } };
  if (ui.focusNote) {
    ui.focusNote = false;
    setTimeout(() => { ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length); }, 0);
  }
  const controls = h("div", { class: "row-end", inert: images.saving },
    h("button", { class: "ghost danger", onclick: remove }, icon("trash"), "Delete"),
    h("span", { class: "hint" }),
    h("button", { onclick: cancel }, "Cancel"),
    h("button", { class: "primary", title: keyLabel("Save (Ctrl+Enter)"), onclick: save }, "Save"));
  return h("div", { class: "note-edit" }, images.el, controls);
}

async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast(`Copied ${text}`); } catch (e) { toast(text); }
}

async function removeTask(t) {
  const kids = dependents(t);
  const data = await modal(`Delete ${t.id}?`, [
    h("p", {}, keyLabel(`"${t.title}" will be removed${kids.length ? `, along with the dependency from ${kids.map((k) => k.id).join(", ")}` : ""}. Ctrl+Z brings it back.`)),
    t.state === "proposed" ? h("p", {}, "The agent is not told why. To have it revise the proposal, ask for changes.") : null,
  ], { ok: "Delete", danger: true });
  if (!data) return;
  if (same(ui.selected, t.id)) ui.selected = null;
  undoable(ops.remove(t.id), `${t.state === "proposed" ? "Rejected" : "Deleted"} ${t.id}`);
}

async function sendBack(t, text = "") {
  const data = await modal(`Send ${t.id} back`, [
    h("p", {}, "The task returns to To do. Your feedback is added as a note, so the agent sees it when it starts again."),
    h("label", { class: "field" }, "What needs to change?", h("textarea", { name: "text", rows: 4, required: true, value: text, placeholder: "e.g. The retry loop never gives up; cap it at 5 attempts." })),
  ], { ok: "Send back" });
  if (!data) return;
  const feedback = data.get("text").trim();
  review(t, "todo", `Sent back: ${feedback}`, () => sendBack(t, feedback));
}

// Marking the open task done or sending it back in the board view opens the next task in review once the change is
// saved, so the human goes through the Review column one task after another. Undoing it comes back to the task.
async function review(t, state, note = "", onFail = null) {
  const flow = ui.view === "board" && same(ui.selected, t.id), before = edits.undo[edits.undo.length - 1];
  const said = document.createTextNode(moveWords(t.state, state)[0].replace("%", t.id));
  let failed = false;
  const ok = await undoable(ops.state(t.id, seenOf(t), state, note), said, { onFail: (e) => { failed = true; if (onFail) onFail(e); } });
  const entry = edits.undo[edits.undo.length - 1];
  if (!ok || !flow) return ok;
  await saveQueue;
  const field = document.activeElement;
  if (failed || ui.view !== "board" || !same(ui.selected, t.id) || ui.editingDesc || ui.editingNote
    || ($("#panel").contains(field) && field.matches("input:not([type=checkbox]), textarea, select"))) return ok;
  const next = nextReview(board, t.id, matches), left = board.tasks.filter((x) => x.state === "review").length;
  said.data += next ? `. Next to review: ${next.id}.` : left ? `. No more tasks to review in this view; ${left} more ${left === 1 ? "is" : "are"} filtered out.` : ". No more tasks to review.";
  if (!next) return ok;
  showCard(next.id);
  if (entry !== before) entry.onUndo = () => { if (ui.view === "board" && same(ui.selected, next.id)) showCard(t.id); };
  return ok;
}

// Opens a task with its card in sight. Focus on a card, or on nothing, as when its card went away, moves to its card;
// focus in the panel stays there.
function showCard(id) {
  const panel = $("#panel"), was = document.activeElement, follow = !was || was === document.body || was.matches(".kcard");
  const inPanel = panel.contains(was);
  select(id);
  if (inPanel) panel.focus({ preventScroll: true });
  const el = shownCard(id);
  if (!el) return;
  el.scrollIntoView({ block: "nearest", inline: "nearest" });
  if (follow) focusCard(el);
}

async function askChanges(t, text = "") {
  const data = await modal(`Ask for changes to ${t.id}`, [
    h("p", {}, "It stays proposed. Your request is added as a note, and the agent revises the proposal and answers with a note."),
    h("label", { class: "field" }, "What should change?", h("textarea", { name: "text", rows: 4, required: true, value: text, placeholder: "e.g. Split it in two: the endpoint first, then the caching." })),
  ], { ok: "Ask for changes" });
  if (!data) return;
  const request = data.get("text").trim();
  undoable(ops.note(t.id, `${CHANGES} ${request}`), `Asked for changes to ${t.id}`, { onFail: () => askChanges(t, request) });
}

const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

function approveMany(tasks) {
  return undoable(ops.approve(tasks.map(seenOf)), `Approved ${plural(tasks.length, "proposal")}`);
}

// A whole column of proposals is approved only after a look at what it holds, beyond a handful.
async function approveAll(tasks) {
  if (tasks.length > 5) {
    const ids = tasks.map((t) => t.id), shown = ids.length > 8 ? `${ids.slice(0, 6).join(", ")} and ${ids.length - 6} more` : andList(ids);
    const data = await modal(`Approve ${plural(tasks.length, "proposal")}?`, h("p", {}, `${shown} move to To do, where agents can start them.`), { ok: `Approve ${tasks.length}` });
    if (!data) return false;
  }
  return approveMany(tasks);
}

function doneMany(tasks) {
  return undoable((b) => { for (const t of tasks) ops.state(t.id, seenOf(t), "done")(b); }, `Marked ${plural(tasks.length, "task")} done`);
}

async function removeMany(tasks) {
  const ids = tasks.map((t) => t.id);
  const data = await modal(`Delete ${plural(tasks.length, "task")}?`,
    h("p", {}, `${ids.join(", ")} will be removed, along with the dependencies on them. ${keyLabel("Ctrl+Z")} brings them back.`), { ok: "Delete", danger: true });
  if (!data) return false;
  if (ids.some((id) => same(ui.selected, id))) ui.selected = null;
  return undoable((b) => { for (const id of ids) ops.remove(id)(b); }, `Deleted ${plural(tasks.length, "task")}`);
}

