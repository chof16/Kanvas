// Dialogs ---------------------------------------------------------------------

function modal(title, content, { ok = "Save", danger = false, cancel = "Cancel", okClass = "", beforeConfirm = null } = {}) {
  return new Promise((resolve) => {
    const okBtn = h("button", { value: "ok", class: okClass || (danger ? "danger primary" : "primary") }, ok);
    const form = h("form", { method: "dialog" }, h("h3", {}, title), content,
      h("div", { class: "dlg-actions" }, okBtn, cancel ? h("button", { value: "cancel", formnovalidate: true }, cancel) : null));
    const dlg = h("dialog", { class: "dlg", tabindex: "-1" }, form);
    let busy = false;
    dlg.addEventListener("cancel", (e) => { if (busy) e.preventDefault(); });
    form.addEventListener("submit", async (e) => {
      if (!beforeConfirm || e.submitter !== okBtn) return;
      e.preventDefault();
      if (busy) return;
      busy = true;
      form.inert = true;
      okBtn.textContent = "Creating…";
      uploads++;
      try {
        await beforeConfirm();
        form.inert = false;
        dlg.close("ok");
      } catch (err) {
        toast(`Cannot create task: ${err.message}`, "error");
      } finally {
        uploads--;
        form.inert = false;
        okBtn.textContent = ok;
        busy = false;
      }
    });
    form.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); form.requestSubmit(okBtn); } });
    // Pressing a button leaves the focus where it is, so a field keeps its list (and the phone its keyboard) until the tap has landed.
    form.addEventListener("mousedown", (e) => { if (e.target.closest("button")) e.preventDefault(); });
    dlg.addEventListener("close", () => {
      if (dlg.dataset.paused) return;
      const data = dlg.returnValue === "ok" ? new FormData(form) : null;
      dlg.remove();
      resolve(data);
    });
    document.body.append(dlg);
    showDialog(dlg);
  });
}

// Opens a dialog. With a mouse or keyboard the first field takes the focus; on a
// touch screen the dialog does, so the keyboard waits for a tap on a field.
function showDialog(dlg) {
  dlg.showModal();
  if (coarse.matches) dlg.focus();
  else (dlg.querySelector("input:not([type=checkbox]), textarea, select") || dlg.querySelector("button[value=ok]") || dlg).focus();
}

// The board's address for phones on Tailscale, as a QR code; opens Kanvas to phones first if needed.
function phoneDialog() {
  const body = h("div", { class: "phone" });
  const port = location.port || "80";
  const fail = (e) => body.replaceChildren(h("p", { class: "phone-error" }, e.message));
  const gone = "Kanvas stopped running or cannot be reached.";
  const ask = (method) => fetch("api/phone", method === "GET" ? { cache: "no-store" } : { method, headers: { "Content-Type": "application/json" }, body: "{}" })
    .then(async (r) => { const info = await r.json().catch(() => ({})); if (!r.ok) throw new Error(info.error || gone); return info; }, () => { throw new Error(gone); });
  const show = (info) => {
    if (!info.urls.length) {
      const open = h("button", { type: "button", class: "primary", onclick: () => { open.disabled = true; open.textContent = "Opening…"; ask("POST").then(show, fail); } }, icon("phone"), "Open to my phone");
      body.replaceChildren(
        h("p", {}, "Your phone can open this board through Tailscale, the private network between your own devices. Nobody outside it can reach Kanvas."),
        info.manage ? open : h("p", { class: "phone-note" }, "Only the computer running Kanvas can open it to phones."));
      return;
    }
    const qr = h("div", { class: "phone-qr", role: "img", "aria-label": `QR code of ${info.urls[0]}` });
    qr.innerHTML = info.qr;
    body.replaceChildren(qr,
      h("p", {}, "Scan it with your phone's camera. The phone needs the Tailscale app, signed in to the same account."),
      ...info.urls.map((u) => h("div", { class: "phone-url" }, h("code", {}, u), h("button", { type: "button", onclick: () => copy(u) }, icon("copy"), "Copy"))),
      h("p", { class: "phone-note" }, `Anyone on your Tailscale network can open and edit your boards. If the phone cannot connect, allow port ${port} for Tailscale in this computer's firewall: `,
        h("a", { href: "https://github.com/XMihura/Kanvas#if-the-phone-cannot-connect", target: "_blank", rel: "noopener" }, "how, for each system"), "."),
      info.manage ? h("button", { type: "button", onclick: (e) => { e.currentTarget.disabled = true; ask("DELETE").then(show, fail); } }, "Stop opening to phones")
        : h("p", { class: "phone-note" }, "Only the computer running Kanvas can close it to phones."));
  };
  body.append(h("p", {}, "Loading…"));
  ask("GET").then(show, fail);
  modal("Open on your phone", body, { ok: "Close", cancel: null });
}

// Multi-select of tasks: chips for the chosen ones above a filtered list, or
// clicks on the graph. `reason(t)` explains why t cannot be chosen, or returns null.
let pickers = 0;
function taskPicker({ chosen = [], placeholder, label, prompt, reason = () => null, onChange = () => {} }) {
  const picked = chosen.map(get).filter(Boolean).map((t) => t.id);
  const uid = `picker-${++pickers}`;
  const input = h("input", { autocomplete: "off", placeholder, "aria-label": label, role: "combobox", "aria-expanded": "false", "aria-autocomplete": "list", "aria-controls": `${uid}-list` });
  const box = h("div", { class: "pick-box", onclick: (e) => { if (!e.target.closest("button")) input.focus(); } });
  const list = h("div", { class: "pick-list", id: `${uid}-list`, role: "listbox", "aria-label": label, hidden: true, onmousedown: (e) => e.preventDefault() });
  let shown = [], active = 0;
  const isPicked = (t) => picked.some((id) => same(id, t.id));

  const drawChips = () => {
    for (let i = picked.length - 1; i >= 0; i--) if (!get(picked[i])) picked.splice(i, 1);
    box.replaceChildren(...picked.map((id) => {
      const t = get(id);
      return h("span", { class: `pick-chip s-${vstate(t)}`, title: `${t.id} · ${t.title}` },
        h("span", { class: "dot" }), h("span", { class: "cid" }, t.id), h("span", { class: "t" }, t.title),
        h("button", { type: "button", "aria-label": `Remove ${t.id}`, onclick: () => { picked.splice(picked.indexOf(id), 1); drawChips(); drawList(); input.focus(); } }, icon("x")));
    }), input);
    onChange();
  };

  const drawList = () => {
    const q = input.value.trim().toLowerCase();
    const text = (t) => `${t.id} ${t.title} ${(groupOf(t) || {}).name || ""}`.toLowerCase();
    const idMatch = (t) => (q && key(t.id).startsWith(key(q)) ? 0 : 1);
    shown = board.tasks.filter((t) => !isPicked(t) && (!q || text(t).includes(q)))
      .map((t) => ({ t, why: reason(t) }))
      .sort((a, b) => (!!a.why - !!b.why) || (idMatch(a.t) - idMatch(b.t)));
    if (active >= shown.length || (shown[active] && shown[active].why)) active = Math.max(0, shown.findIndex((x) => !x.why));
    list.replaceChildren(...compact(shown.map(({ t, why }, i) => {
      const g = groupOf(t);
      return h("div", { class: `pick-opt s-${vstate(t)}${i === active ? " on" : ""}${why ? " off" : ""}`, id: `${uid}-${t.id}`, role: "option", "aria-selected": String(i === active), "aria-disabled": why ? "true" : null, title: why || `${t.id} · ${LABEL[vstate(t)]}`, onclick: () => add(i), onmousemove: () => { if (active !== i && !why) { active = i; drawList(); } } },
        h("span", { class: "dot" }), h("span", { class: "cid" }, t.id), h("span", { class: "t" }, t.title),
        h("span", { class: "note" }, why || (g ? g.name : "")));
    }), shown.length ? null : h("div", { class: "pick-empty" }, q ? "No matching task" : "No other tasks")));
    const on = list.querySelector(".on");
    if (on) on.scrollIntoView({ block: "nearest" });
    if (on && !list.hidden) input.setAttribute("aria-activedescendant", on.id); else input.removeAttribute("aria-activedescendant");
  };
  const open = (yes) => { list.hidden = !yes; input.setAttribute("aria-expanded", String(yes)); if (yes) drawList(); else input.removeAttribute("aria-activedescendant"); };
  const add = (i) => {
    const x = shown[i];
    if (!x || x.why) return;
    picked.push(x.t.id);
    input.value = "";
    drawChips();
    drawList();
    input.focus();
  };

  input.addEventListener("focus", () => open(true));
  input.addEventListener("blur", () => open(false));
  input.addEventListener("input", () => { active = 0; open(true); });
  input.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const step = (d) => {
      for (let i = active + d; i >= 0 && i < shown.length; i += d) if (!shown[i].why) { active = i; break; }
      drawList();
    };
    if (e.key === "ArrowDown") { e.preventDefault(); if (list.hidden) open(true); else step(1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); step(-1); }
    else if (e.key === "Enter" && (!list.hidden || input.value)) { e.preventDefault(); add(active); }
    else if (e.key === "Escape" && !list.hidden) { e.preventDefault(); e.stopPropagation(); open(false); }
    else if (e.key === "Backspace" && !input.value && picked.length) { picked.pop(); drawChips(); drawList(); }
  });
  const self = {
    ids: picked, prompt, reason,
    has: (id) => picked.some((x) => same(x, id)),
    // Adds or removes a task; returns why it cannot be added, if so.
    toggle: (id) => {
      const t = get(id);
      if (!t) return null;
      const i = picked.findIndex((x) => same(x, id));
      if (i >= 0) picked.splice(i, 1);
      else { const why = reason(t); if (why) return why; picked.push(t.id); }
      drawChips();
      return null;
    },
    reset: (ids) => { picked.splice(0, picked.length, ...ids); drawChips(); },
  };
  const graphBtn = h("button", { type: "button", class: "ghost pick-graph", onclick: (e) => pickOnGraph(self, e.target.closest("dialog")) }, icon("graph"), "Pick on graph");
  self.el = h("div", { class: "picker" }, box, list, graphBtn);
  drawChips();
  return self;
}

// While picking, the dialog is closed but kept, and card clicks toggle tasks in the picker.
let picking = null;

function pickOnGraph(picker, dlg) {
  const view = ui.view;
  dlg.dataset.paused = "1";
  dlg.close();
  closeMenu();
  const count = h("b"), before = [...picker.ids];
  const bar = h("div", { class: "pick-bar", role: "status" },
    icon("graph"), h("span", {}, picker.prompt, " · ", count, " chosen"),
    h("span", { class: "hint" }, "Click cards to add or remove"),
    h("button", { onclick: () => picking.cancel() }, "Cancel"),
    h("button", { class: "primary", onclick: () => picking.finish() }, icon("check"), "Done"));
  picking = {
    picker, bar,
    update: () => { count.textContent = picker.ids.length; },
    cancel: () => { picker.reset(before); picking.finish(); },
    finish: () => {
      picking = null;
      bar.remove();
      document.body.classList.remove("picking");
      if (ui.view !== view) setView(view, false); else { applyFocus(); applyPick(); }
      delete dlg.dataset.paused;
      showDialog(dlg);
    },
  };
  document.body.append(bar);
  document.body.classList.add("picking");
  ui.hover = null;
  if (view !== "graph") setView("graph", false); else { applyFocus(); applyPick(); }
}

// Tasks selected together for one action. While any are selected, clicks and taps on cards add or remove them.
const multi = new Set();
let multiBar = null;
const multiClick = (e) => !store.readOnly && !picking && (multi.size > 0 || e.ctrlKey || e.metaKey || e.shiftKey);

function toggleMulti(id) {
  if (store.readOnly || picking) return;
  const k = key(id);
  if (!multi.size && ui.selected && !same(ui.selected, id)) multi.add(key(ui.selected));
  if (multi.has(k)) multi.delete(k); else multi.add(k);
  if (ui.selected) select(null); else applyMulti();
}

function clearMulti() {
  multi.clear();
  applyMulti();
}

function applyMulti() {
  for (const k of [...multi]) if (!IX.has(k)) multi.delete(k);
  for (const el of document.querySelectorAll(".card[data-id], .kcard[data-id]")) el.classList.toggle("multi-on", multi.has(key(el.dataset.id)));
  rove();
  if (document.body.classList.contains("multi") !== multi.size > 0) {
    document.body.classList.toggle("multi", multi.size > 0);
    applyFocus();
  }
  if (!multi.size) { multiBar?.remove(); multiBar = null; return; }
  if (!multiBar) document.body.append(multiBar = h("div", { class: "multi-bar", role: "toolbar", "aria-label": "Selected tasks" }));
  const { tasks, approve, done, remove } = multiActions();
  multiBar.replaceChildren(...compact(
    h("span", { class: "count" }, h("b", {}, tasks.length), " selected"),
    h("span", { class: "hint" }, coarse.matches ? "Tap cards to add or remove" : "Click cards to add or remove"),
    approve ? h("button", { class: "primary", onclick: approve.run }, icon(approve.icon), approve.label) : null,
    done ? h("button", { class: "primary to s-done", onclick: done.run }, icon(done.icon), done.label) : null,
    h("button", { class: "danger", onclick: remove.run }, icon(remove.icon), remove.label),
    h("button", { class: "ghost icon-btn", title: "Clear the selection (Esc)", "aria-label": "Clear the selection", onclick: clearMulti }, icon("x")),
  ));
}

// What the selected tasks can have done to them together, for the bar under them and their menu.
function multiActions() {
  const tasks = board.tasks.filter((t) => multi.has(key(t.id)));
  const proposals = tasks.filter((t) => vstate(t) === "proposed"), reviews = tasks.filter((t) => t.state === "review");
  // An action leaves the tasks it did not apply to selected, for the next one.
  const run = (fn, done) => () => fn(done).then((ok) => { if (ok) { for (const t of done) multi.delete(key(t.id)); applyMulti(); } });
  return {
    tasks,
    approve: proposals.length ? { label: `Approve ${proposals.length}`, icon: "check", run: run(approveMany, proposals) } : null,
    done: reviews.length ? { label: `Mark ${reviews.length} done`, icon: "check", run: run(doneMany, reviews) } : null,
    remove: { label: `Delete ${tasks.length}`, icon: "trash", danger: true, run: run(removeMany, tasks) },
  };
}

function pickToggle(id) {
  const why = picking.picker.toggle(id);
  if (why) toast(`${id}: ${why}`, "error");
  applyPick();
}

function applyPick() {
  for (const el of document.querySelectorAll(".card[data-id], .kcard[data-id]")) {
    const t = get(el.dataset.id), on = !!picking && !!t && picking.picker.has(t.id);
    const why = picking && t && !on ? picking.picker.reason(t) : null;
    el.classList.toggle("pick-on", on);
    el.classList.toggle("pick-off", !!why);
    if (why) el.title = why; else el.removeAttribute("title");
  }
  if (picking) picking.update();
}

// The group of the last task made in the New task dialog, where the next one goes when no card is selected.
let lastGroup = null;

async function newTaskDialog(group, { deps, blocks = [], title = "", desc = "" } = {}) {
  if (store.readOnly) return;
  const sel = ui.selected && get(ui.selected);
  const fallback = group !== undefined ? group : sel ? sel.group : board.groups.some((g) => g.id === lastGroup) ? lastGroup : null;
  const up = (id) => upstreamOf(board, id);
  let where = null;
  const depPick = taskPicker({
    chosen: deps !== undefined ? deps : sel ? [sel.id] : [], label: "Blocked by", placeholder: "Search by ID, title or group", prompt: "Tasks that block the new task",
    reason: (t) => {
      if (blockPick.ids.some((b) => same(b, t.id))) return "Already in Blocks";
      const b = blockPick.ids.find((x) => up(t.id).has(key(x)));
      return b ? `Would loop: depends on ${b}` : null;
    },
    onChange: () => where && sayWhere(),
  });
  const blockPick = taskPicker({
    chosen: blocks, label: "Blocks", placeholder: "Tasks that wait for this one", prompt: "Tasks that wait for the new task",
    reason: (t) => {
      if (depPick.ids.some((d) => same(d, t.id))) return "Already in Blocked by";
      const started = { doing: "Already in progress", review: "Waiting for review", done: "Already done" }[t.state];
      if (started) return started;
      const d = depPick.ids.find((x) => up(x).has(key(t.id)));
      return d ? `Would loop: ${d} depends on it` : null;
    },
    onChange: () => where && sayWhere(),
  });
  const groupField = h("select", { name: "group", onchange: () => sayWhere() }, h("option", { value: "" }, "No group"),
    board.groups.map((g) => h("option", { value: g.id, selected: g.id === fallback }, `${g.name} (${g.id})`)));
  // Says where the task lands above the title, since a quick N, a title and Enter keeps these defaults.
  const sayWhere = () => {
    const g = board.groups.find((x) => x.id === groupField.value), after = depPick.ids, before = blockPick.ids;
    where.replaceChildren(...compact(g ? `In ${g.name}` : "Ungrouped", after.length ? `, after ${andList(after)}` : "", before.length ? `, before ${andList(before)}` : "", ".",
      after.length ? [" ", h("button", { type: "button", class: "link", onclick: () => depPick.reset([]) }, after.length > 1 ? "Don't wait for them" : `Don't wait for ${after[0]}`)] : null));
  };
  where = h("p", { class: "dlg-where" });
  sayWhere();
  const images = imageComposer(desc, { id: "new-task-desc", name: "desc", rows: 4 });
  const data = await modal("New task", [
    where,
    h("label", { class: "field" }, "Title", h("input", { name: "title", required: true, autocomplete: "off", value: title, placeholder: "What needs to happen?" })),
    h("label", { class: "field" }, "Group", groupField),
    h("div", { class: "field" }, h("label", { for: "new-task-desc" }, "Description ", h("span", { class: "hint" }, "Markdown")), images.el),
    h("div", { class: "field" }, h("span", {}, "Blocked by ", h("span", { class: "hint" }, "must be done first")), depPick.el),
    h("div", { class: "field" }, h("span", {}, "Blocks ", h("span", { class: "hint" }, "wait for this task")), blockPick.el),
  ], { ok: "Create task", beforeConfirm: async () => { images.ta.value = await images.upload(); } });
  images.dispose();
  if (!data) return;
  const out = {}, f = { title: data.get("title").replace(/\s+/g, " ").trim(), group: data.get("group"), desc: data.get("desc").trim(), deps: depPick.ids, blocks: blockPick.ids };
  const ok = await commit(ops.addTask(f, out), { onFail: () => newTaskDialog(f.group, f) });
  if (!ok) return;
  lastGroup = data.get("group") || null;
  const shown = out.id;
  select(shown);
  // An agent may have taken that ID just before the save, which then gave the new task the next one.
  saveQueue.then(() => { if (out.id !== shown && same(ui.selected, shown)) select(out.id); });
}

async function addDepDialog(t) {
  const pick = taskPicker({
    label: "Dependencies", placeholder: "Search by ID, title or group", prompt: `Tasks that block ${t.id}`,
    reason: (x) => same(x.id, t.id) ? "This task" : t.deps.some((d) => same(d, x.id)) ? "Already blocks it" : reaches(board, x.id, t.id) ? `Would loop: depends on ${t.id}` : null,
  });
  const data = await modal(`${t.id} is blocked by`, [h("div", { class: "field" }, "Tasks that must be done first", pick.el)], { ok: "Add" });
  if (!data || !pick.ids.length) return;
  const ids = [...pick.ids];
  undoable((b) => { for (const d of ids) ops.addDep(t.id, d)(b); }, `${t.id} now depends on ${ids.join(", ")}`);
}

async function newGroupDialog(kept = {}) {
  const taken = board.groups.map((g) => g.id);
  const name = h("input", { name: "name", required: true, autocomplete: "off", value: kept.name, placeholder: "e.g. Backend" });
  const prefix = h("input", { name: "prefix", maxlength: 6, autocomplete: "off", value: kept.prefix });
  let touched = !!kept.prefix;
  name.addEventListener("input", () => { if (!touched) prefix.value = name.value.trim() ? suggestPrefix(name.value, taken) : ""; });
  prefix.addEventListener("input", () => { touched = true; prefix.value = prefix.value.toUpperCase(); });
  const data = await modal("New group", [
    h("label", { class: "field" }, "Name", name),
    h("label", { class: "field" }, h("span", {}, "ID prefix ", h("span", { class: "hint" }, "starts every task ID in the group")), prefix),
  ], { ok: "Create group" });
  if (!data) return;
  const n = String(data.get("name")).replace(/\s+/g, " ").trim();
  if (!n) return;
  const p = (String(data.get("prefix")).trim() || suggestPrefix(n, taken)).toUpperCase();
  commit(ops.addGroup(n, p), { onFail: () => newGroupDialog({ name: n, prefix: p }) });
}

async function deleteGroupDialog(gid) {
  const g = board.groups.find((x) => x.id === gid);
  if (!g) return false;
  const members = board.tasks.filter((t) => t.group === g.id), tasks = `${members.length} task${members.length === 1 ? "" : "s"}`;
  const outside = board.tasks.filter((t) => t.group !== g.id && t.deps.some((d) => members.some((m) => same(m.id, d)))).map((t) => t.id);
  const data = await modal(`Delete the ${g.name} group?`, [
    h("p", {}, members.length ? `Its ${tasks} stay on the board without a group and keep their IDs.` : "It has no tasks."),
    members.length ? h("label", { class: "check" }, h("input", { type: "checkbox", name: "tasks" }),
      `Delete its ${tasks} too${outside.length ? `, along with the dependencies ${outside.join(", ")} ${outside.length === 1 ? "has" : "have"} on them` : ""}`) : null,
  ], { ok: "Delete group", danger: true });
  if (!data) return false;
  const ids = data.get("tasks") ? members.map((t) => t.id) : [];
  if (ids.some((id) => same(id, ui.selected))) ui.selected = null;
  return undoable(ops.deleteGroup(g.id, ids), `Deleted the ${g.name} group${ids.length ? ` and its ${tasks}` : ""}`);
}

function groupsDialog(kept = {}) {
  const rows = h("div", { class: "group-rows" });
  const name = h("input", { name: "name", placeholder: "New group name", "aria-label": "New group name", autocomplete: "off", value: kept.name });
  const prefix = h("input", { placeholder: "ID", "aria-label": "ID prefix", maxlength: 6, autocomplete: "off", value: kept.prefix });
  let prefixTouched = !!kept.prefix;
  name.addEventListener("input", () => { if (!prefixTouched) prefix.value = name.value.trim() ? suggestPrefix(name.value, board.groups.map((g) => g.id)) : ""; });
  prefix.addEventListener("input", () => { prefixTouched = true; prefix.value = prefix.value.toUpperCase(); });
  const add = h("button", { type: "button", onclick: () => {
    const n = name.value.replace(/\s+/g, " ").trim();
    if (!n) return name.focus();
    const p = (prefix.value || suggestPrefix(n, board.groups.map((g) => g.id))).toUpperCase();
    const back = () => {
      if (!name.isConnected) return groupsDialog({ name: n, prefix: p });
      if (!name.value) { name.value = n; prefix.value = p; prefixTouched = true; }
    };
    commit(ops.addGroup(n, p), { onFail: back }).then((ok) => { if (ok) { name.value = ""; prefix.value = ""; prefixTouched = false; fill(); name.focus(); } });
  } }, icon("plus"), "Add");
  name.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); add.click(); } });
  prefix.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); add.click(); } });
  const fill = () => {
    rows.replaceChildren(...(board.groups.length ? board.groups.map((g, i) => {
      const count = board.tasks.filter((t) => t.group === g.id).length;
      const input = h("input", { value: g.name, "aria-label": `Name of group ${g.id}` });
      input.addEventListener("change", () => { const v = input.value.replace(/\s+/g, " ").trim(); if (v && v !== g.name) commit(ops.renameGroup(g.id, v)); });
      input.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); input.blur(); } });
      return h("div", { class: "group-row" },
        groupTag(GROUP_COLORS[i % GROUP_COLORS.length]), input,
        h("span", { class: "cid", title: `${count} task${count === 1 ? "" : "s"}` }, g.id),
        h("span", { class: "btns" },
          h("button", { type: "button", class: "ghost", title: "Move up", "aria-label": "Move up", disabled: i === 0, onclick: () => { commit(ops.moveGroup(g.id, -1)); fill(); } }, icon("up")),
          h("button", { type: "button", class: "ghost", title: "Move down", "aria-label": "Move down", disabled: i === board.groups.length - 1, onclick: () => { commit(ops.moveGroup(g.id, 1)); fill(); } }, icon("down")),
          h("button", { type: "button", class: "ghost danger", title: "Delete…", "aria-label": `Delete group ${g.name}`, onclick: () => deleteGroupDialog(g.id).then(fill) }, icon("trash"))));
    }) : [h("div", { class: "empty-line" }, "No groups yet. Groups are areas of work, like Research or Backend.")]));
  };
  fill();
  modal("Groups", [
    h("p", {}, "Groups become swimlanes in the graph. The ID prefix starts every task ID in the group."),
    rows,
    h("div", { class: "group-new" }, name, prefix, add),
  ], { ok: "Close", cancel: null });
}

const SHORTCUTS = [
  ["Moving around", [["← / ↑ / ↓ / →", "Select the next card in that direction"], ["Enter", "Move into the selected task's panel, where Tab goes round its controls"], ["Esc", "Leave the panel, close it, or clear the filter"], ["/", "Filter tasks"], ["Shift+← / Shift+→", "Previous or next open board"]]],
  ["The selected task", [["A", "Approve the selected proposal"], ["S", "Start the selected task"], ["D", "Mark the selected task done"], ["P", "Pause the selected task"], ["E", "Rename the selected task"], ["Del / Backspace", "Delete the selected task, or reject it if it is a proposal"], ["Ctrl+click", "Select several cards, then approve, finish or delete them together with the bar, A, D or Del"], ["Right-click", "Actions for a card, a dependency or empty space"]]],
  ["Views", [["G / B", "Graph or board view"], ["L", "Graph left to right or top to bottom"], ["M", "Automatic layout, or order cards and groups yourself by dragging them"], ["H", "Hide or show finished tasks"], ["F", "Fit the graph to the screen"], ["+ / -", "Zoom"], ["[ / ]", "Compress or extend the graph"]]],
  ["Editing", [["N", "New task"], ["Ctrl+Enter", "Save the text you are editing"], ["Ctrl+Z", "Undo your last change"], ["Ctrl+Shift+Z / Ctrl+Y", "Redo"]]],
];

function helpDialog() {
  // The list scrolls on its own: were the whole dialog to scroll, Close taking the focus would hide the heading.
  modal("Keyboard shortcuts", h("div", { class: "help", tabindex: "0", "aria-label": "Shortcuts" },
    h("div", { class: "help-groups" }, [SHORTCUTS.slice(0, 2), SHORTCUTS.slice(2)].map((groups) => h("div", { class: "keys" },
      groups.map(([head, keys]) => [h("h4", { class: "section-head" }, head),
        keys.map(([k, v]) => [h("span", {}, keyLabel(k).split(" / ").map((x, i) => [i ? " / " : "", h("kbd", {}, x)])), h("span", {}, v)])])))),
    h("p", {}, keyLabel("In the graph, drag a dot on a card's edge onto another card to add a dependency, and click an arrow to remove it. Scroll to pan, Ctrl+scroll to zoom.")),
    h("p", {}, "Agents work through the Kanvas command line; their changes appear here within a second."),
    prefs.skipYoloWarning ? h("p", {}, "The YOLO confirmation is hidden. ",
      h("button", { type: "button", class: "link", onclick: (e) => { delete prefs.skipYoloWarning; savePrefs(); e.target.closest("p").remove(); toast("The YOLO confirmation will show again"); } }, "Show it again")) : null,
  ), { ok: "Close", cancel: null });
}

