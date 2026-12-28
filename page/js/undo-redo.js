// ---------------------------------------------------------------------------
// Undo and redo of the human's own changes
// ---------------------------------------------------------------------------

const edits = { undo: [], redo: [] };
const UNDO_LIMIT = 100;

function remember(before, after) {
  if (serialize(before) === serialize(after)) return null;
  const entry = { before, after, label: describeChange(before, after) };
  edits.undo.push(entry);
  if (edits.undo.length > UNDO_LIMIT) edits.undo.shift();
  edits.redo = [];
  renderUndo();
  return entry;
}

function forget(entry) {
  edits.undo = edits.undo.filter((e) => e !== entry);
  renderUndo();
}

// How a move reads, as [done, doing] with % for the task: "Approved %", "approving %".
const MOVE_WORDS = {
  "proposed>todo": ["Approved %", "approving %"],
  "doing>todo": ["Paused %", "pausing %"],
  "review>todo": ["Sent % back", "sending % back"],
  "done>todo": ["Reopened %", "reopening %"],
  ">doing": ["Started %", "starting %"],
  ">review": ["Sent % to review", "sending % to review"],
  ">done": ["Marked % done", "marking % done"],
};
const moveWords = (from, to) => MOVE_WORDS[`${from}>${to}`] || MOVE_WORDS[`>${to}`] || [`Moved % to ${LABEL[to] || to}`, `moving % to ${LABEL[to] || to}`];
const andList = (items) => (items.length > 1 ? `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}` : items.join(""));

// What a change did, worded to follow "Undo" and "Undid": "approving BE-05", "deleting BE-02 and BE-03".
function describeChange(a, z) {
  const A = new Map(a.tasks.map((t) => [key(t.id), t])), Z = new Map(z.tasks.map((t) => [key(t.id), t]));
  const GA = new Map(a.groups.map((g) => [g.id, g])), GZ = new Map(z.groups.map((g) => [g.id, g]));
  // Deleting a group and turning on YOLO change many tasks along the way.
  const gone = a.groups.find((g) => !GZ.has(g.id));
  if (gone) return `deleting the ${gone.name} group`;
  const yolo = z.tasks.find((t) => t.yolo && A.has(key(t.id)) && !A.get(key(t.id)).yolo);
  if (yolo) return `turning on YOLO up to ${yolo.id}`;
  const stop = z.tasks.find((t) => t.yolo_before && A.has(key(t.id)) && !A.get(key(t.id)).yolo_before);
  if (stop) return yoloCoverIn(a).has(key(stop.id)) ? `stopping the YOLO before ${stop.id}` : `turning on YOLO before ${stop.id}`;
  const acts = new Map();
  const act = (words, id) => { if (!acts.has(words)) acts.set(words, []); if (id) acts.get(words).push(id); };
  for (const [k, t] of Z) if (!A.has(k)) act("adding %", t.id);
  for (const [k, t] of A) {
    const n = Z.get(k);
    if (!n) { act(t.state === "proposed" ? "rejecting %" : "deleting %", t.id); continue; }
    if (t.yolo_before && !n.yolo_before) { act(yoloCoverIn(z).has(k) ? "letting agents do %" : "turning off YOLO before %", t.id); continue; }
    if (t.state !== n.state) { act(moveWords(t.state, n.state)[1], t.id); continue; }
    if (t.yolo && !n.yolo) { act("turning off YOLO on %", t.id); continue; }
    // Dependencies on tasks added or deleted by the same change come and go with them.
    const was = new Set(t.deps.map(key)), now = new Set(n.deps.map(key));
    const added = n.deps.filter((d) => !was.has(key(d)) && A.has(key(d))), dropped = t.deps.filter((d) => !now.has(key(d)) && Z.has(key(d)));
    if (added.length) act(`making % wait for ${andList(added)}`, t.id);
    if (dropped.length) act(`unlinking % from ${andList(dropped)}`, t.id);
    if (added.length || dropped.length) continue;
    const g = GZ.get(n.group);
    if (n.notes.length > t.notes.length && changeRequest(n) === n.notes[n.notes.length - 1]) act("asking for changes to %", t.id);
    else if (!sameJson(t.notes, n.notes)) act(n.notes.length > t.notes.length ? "adding a note to %" : n.notes.length < t.notes.length ? "deleting a note from %" : "editing a note on %", t.id);
    else if (t.title !== n.title) act("renaming %", t.id);
    else if (t.desc !== n.desc) act("editing the description of %", t.id);
    else if (t.group !== n.group) act(g ? `moving % to ${g.name}` : "taking % out of its group", t.id);
    else if (!sameJson({ ...t, deps: null }, { ...n, deps: null })) act("changing %", t.id);
  }
  for (const g of z.groups) if (!GA.has(g.id)) act(`adding the ${g.name} group`);
  for (const g of a.groups) if (GZ.get(g.id).name !== g.name) act(`renaming the ${g.name} group`);
  if (!acts.size && !sameJson(a.groups.map((g) => g.id), z.groups.map((g) => g.id))) act("reordering the groups");
  if (!acts.size && !sameJson(a.tasks.map((t) => t.id), z.tasks.map((t) => t.id))) act("reordering the cards");
  if (a.title !== z.title) act("renaming the board");
  const all = [...acts].map(([words, ids]) => words.replace("%", ids.length > 3 ? `${ids.length} tasks` : andList(ids)));
  return all.length > 2 ? `${all.slice(0, 2).join(", ")} and ${all.length - 2} more` : andList(all) || "a change";
}

// Undoes or redoes the last change, or `entry`: an earlier change is taken back by itself, like the last one.
function step(dir, entry = null) {
  if (!board || !store || store.readOnly) return;
  const from = edits[dir], to = edits[dir === "undo" ? "redo" : "undo"];
  entry = entry || from[from.length - 1];
  if (!entry) return toast(dir === "undo" ? "Nothing to undo" : "Nothing to redo");
  const at = from.indexOf(entry);
  if (at < 0) return toast(dir === "undo" ? "Already undone" : "Already redone");
  const [a, z] = dir === "undo" ? [entry.after, entry.before] : [entry.before, entry.after];
  let result;
  try { result = replay(clone(board), a, z); } catch (e) { toast(`Can't ${dir}: ${e.message}`, "error"); return; }
  from.splice(at, 1);
  if (!result.applied) {
    renderUndo();
    return toast(`Can't ${dir} ${entry.label}: it was changed since`, "error");
  }
  commit((b) => { result = replay(b, a, z); }, { record: false }).then((ok) => {
    if (ok) to.push(entry); else from.splice(Math.min(at, from.length), 0, entry);
    renderUndo();
    if (!ok) return;
    const kept = result.skipped ? ` (${result.skipped} later change${result.skipped > 1 ? "s" : ""} kept)` : "";
    toast(`${dir === "undo" ? "Undid" : "Redid"} ${entry.label}${kept}`);
    if (dir === "undo" && entry.onUndo) entry.onUndo();
  });
}

// Makes a change and confirms it with a toast whose Undo button takes back that change. A failed save takes the toast away.
function undoable(fn, message, { onFail = null } = {}) {
  const before = edits.undo[edits.undo.length - 1];
  let shown = null;
  return commit(fn, { onFail: (e) => { if (shown) shown.remove(); if (onFail) onFail(e); } }).then((ok) => {
    const entry = edits.undo[edits.undo.length - 1];
    if (ok) {
      shown = toast([h("span", { class: "msg" }, message), entry !== before ? h("button", { class: "link", title: keyLabel("Undo (Ctrl+Z)"),
        onclick: (e) => { e.target.closest(".toast").remove(); step("undo", entry); } }, "Undo") : null], "", 5000);
    }
    return ok;
  });
}

function renderUndo() {
  for (const dir of ["undo", "redo"]) {
    const btn = $(`#${dir}`), last = edits[dir][edits[dir].length - 1];
    btn.disabled = !last;
    btn.dataset.tip = last ? `${dir === "undo" ? "Undo" : "Redo"} ${last.label}` : `Nothing to ${dir}`;
  }
}

// `unreachable` marks a "bad" status where the page cannot reach the board at all, which shows the banner.
function setSync(status, detail, unreachable = false, closed = false) {
  if (status === "ok") closedBoard = false;
  else if (closed) closedBoard = true;
  if (closedBoard) { detail = "this board was closed in Kanvas"; unreachable = true; }
  const el = $("#sync");
  let label = "", cls = status;
  if (!store) return;
  setLost(store.kind === "server" && status === "bad" && unreachable ? detail : null);
  if (store.kind === "server") label = closedBoard ? "Board closed" : status === "ok" ? "Live" : "Disconnected";
  else if (store.kind === "file") label = status === "ok" ? store.name : "File unavailable";
  else if (store.kind === "memory") { label = store.dirty ? "Unsaved" : "Not synced"; cls = "warn"; }
  else if (store.kind === "snapshot") { label = "Read-only snapshot"; cls = ""; }
  el.className = `sync ${cls}`;
  el.querySelector(".label").textContent = label;
  el.dataset.tip = detail || {
    server: "Synced with kanvas.json through the Kanvas server. Agent changes appear within a second.",
    file: "Reading and writing the file directly. Agent changes appear within a second.",
    memory: "Changes live in this tab only. Use Save to download the board.",
    snapshot: store.at ? `Exported ${new Date(store.at).toLocaleString()}` : "Exported board",
  }[store.kind];
  el.setAttribute("aria-label", `${label}. ${el.dataset.tip}`);
  // A Tab stop shows the tooltip to the keyboard, which only matters when the status is more than "Live".
  el.tabIndex = cls === "ok" && store.kind === "server" ? -1 : 0;
  $("#download").hidden = store.kind !== "memory";
}

// Filled only when the reason changes, so screen readers announce the alert once.
function setLost(why) {
  const el = $("#lost");
  lost = why;
  if (el.dataset.why === (why || "")) return;
  el.dataset.why = why || "";
  if (why) el.replaceChildren(h("span", {}, h("strong", {}, `${why[0].toUpperCase()}${why.slice(1)}.`), " ",
    closedBoard ? [h("a", { href: "/" }, "Open boards"), ". Kanvas stops when the last board closes. "] : null,
    serveHint("Run "), " Until then nothing can be saved, and this page reconnects by itself."));
  el.hidden = !why;
}

// How to start Kanvas for a project, as the welcome screen and the lost connection banner put it.
const serveHint = (lead) => [lead, h("code", {}, "kanvas serve"), " in the project folder, or ",
  h("code", {}, "python .agents/skills/kanvas/kanvas.py serve"), " if the command is not installed."];

