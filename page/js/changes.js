// ---------------------------------------------------------------------------
// Changes a human can make (each is replayed on the latest board when saving)
// ---------------------------------------------------------------------------

function mustFind(b, id) {
  const t = b.tasks.find((x) => same(x.id, id));
  if (!t) throw new Error(`${id} no longer exists`);
  return t;
}
// Times are taken when the change is made, so a save that replays it writes what the page showed.
const addNote = (t, text, at) => t.notes.push({ at, by: "human", text });

// What the human saw of a task when they acted on it. Agents may revise proposals until they are
// approved, so approving checks that the proposal still reads the same.
const seenOf = (t) => ({ id: t.id, state: t.state, title: t.title, desc: t.desc, group: t.group, deps: [...t.deps] });
const revisedSince = (t, seen) => ["title", "desc", "group", "deps"].some((k) => !sameJson(t[k], seen[k]));
const FIELD = { title: "the title", desc: "the description", group: "the group" };

const ops = {
  title: (text) => (b) => { b.title = text; },
  // `was` holds the values the human started from, so a replay never overwrites a field an agent changed meanwhile.
  set: (id, patch, was) => (b) => {
    const t = mustFind(b, id);
    for (const k of Object.keys(patch)) {
      if (was && k in was && !sameJson(t[k], was[k]) && !sameJson(t[k], patch[k])) throw new Error(`${FIELD[k] || k} of ${t.id} changed meanwhile`);
    }
    Object.assign(t, patch);
  },
  // A checklist item is known by its text, and its rank tells identical items apart by their order, so a
  // replay still finds it after agents edit the rest of the description. An item already in the wanted state is left alone.
  checkItem: (id, text, rank, checked) => (b) => {
    const t = mustFind(b, id), desc = toggleTask(t.desc, text, rank, checked);
    if (desc == null) throw new Error(`That checklist item in ${t.id} changed meanwhile`);
    t.desc = desc;
  },
  // `seen` is the task as the human saw it, so a replay never undoes a move an agent made meanwhile,
  // nor approves a proposal an agent rewrote.
  state: (id, seen, state, text, at = nowIso()) => (b) => {
    const t = mustFind(b, id), from = seen.state;
    if (t.state !== from && t.state !== state) throw new Error(`${t.id} is in ${LABEL[t.state] || t.state} now, not ${LABEL[from] || from}`);
    if (from === "proposed" && t.state === "proposed" && state !== "proposed" && revisedSince(t, seen)) {
      throw new Error(`${t.id} was revised since you opened it; read the new version first`);
    }
    const starts = state === "doing" && t.state !== "doing";
    if (starts) t.started = { at, by: "human" };
    else if (state === "todo" || state === "proposed") delete t.started;
    t.state = state;
    const note = text || (starts ? "Started in the board." : "");
    if (note) addNote(t, note, at);
  },
  note: (id, text, at = nowIso()) => (b) => addNote(mustFind(b, id), text, at),
  // Notes are found by author, time and text, so an edit still finds its note after agents add more.
  editNote: (id, n, rank, text, edited = nowIso()) => (b) => { const t = mustFind(b, id), i = noteIndex(t, n, rank); t.notes[i] = { ...t.notes[i], text, edited }; },
  removeNote: (id, n, rank) => (b) => { const t = mustFind(b, id); t.notes.splice(noteIndex(t, n, rank), 1); },
  addTask: (f, out) => (b) => {
    const t = { id: nextId(b, f.group || UNGROUPED), title: f.title, state: "todo", group: f.group || null, deps: [], at: nowIso(), by: "human", desc: f.desc || "", notes: [] };
    const cover = yoloCoverIn(b);
    for (const ref of f.deps || []) t.deps.push(mustFind(b, ref).id);
    b.tasks.push(t);
    for (const ref of f.blocks || []) {
      const x = mustFind(b, ref);
      if (reaches(b, t.id, x.id)) throw new Error(`${x.id} cannot wait for the new task: that would create a cycle`);
      x.deps.push(t.id);
    }
    approveJoining(b, cover);
    out.id = t.id;
  },
  remove: (id) => (b) => {
    mustFind(b, id);
    b.tasks = b.tasks.filter((t) => !same(t.id, id));
    for (const t of b.tasks) t.deps = t.deps.filter((d) => !same(d, id));
  },
  // The manual graph layout shows cards in file order, so moving a card moves its task in the list.
  move: (id, group, before, after) => (b) => {
    const t = mustFind(b, id), i = b.tasks.indexOf(t);
    t.group = group;
    b.tasks.splice(i, 1);
    const j = b.tasks.findIndex((x) => same(x.id, before || after || ""));
    b.tasks.splice(j < 0 ? i : before ? j : j + 1, 0, t);
  },
  order: (ids) => (b) => reorderTasks(b, ids),
  addDep: (id, dep) => (b) => {
    const t = mustFind(b, id), d = mustFind(b, dep);
    if (t === d) throw new Error("A task cannot depend on itself");
    if (t.deps.some((x) => same(x, d.id))) return;
    if (reaches(b, d.id, t.id)) throw new Error(`${t.id} cannot depend on ${d.id}: that would create a cycle`);
    const cover = yoloCoverIn(b);
    t.deps.push(d.id);
    approveJoining(b, cover);
  },
  removeDep: (id, dep) => (b) => { const t = mustFind(b, id); t.deps = t.deps.filter((x) => !same(x, dep)); },
  // Withdrawn proposals are skipped; a revised one stops the whole approval, so the human reads it first.
  approve: (seen) => (b) => {
    const now = seen.map((s) => [b.tasks.find((t) => same(t.id, s.id)), s]).filter(([t]) => t && t.state === "proposed");
    const revised = now.filter(([t, s]) => revisedSince(t, s)).map(([t]) => t.id);
    if (revised.length) throw new Error(`${revised.join(", ")} ${revised.length > 1 ? "were" : "was"} revised since you looked; read the new version first`);
    for (const [t] of now) t.state = "todo";
  },
  // `mode` is "on" (agents do the task too), "before" (agents stop before it) or "off". Stopping before a task
  // of a chain only takes it out; taking it back in approves it, as a link would.
  yolo: (id, mode) => (b) => {
    const t = mustFind(b, id), cover = yoloCoverIn(b), via = cover.get(key(t.id));
    if (mode === "off") { delete t.yolo; delete t.yolo_before; return; }
    if (mode === "before") {
      if (via && !same(via, t.id)) { t.yolo_before = true; delete t.yolo; } else yoloOn(b, t.id, true);
      return;
    }
    if (t.yolo_before) {
      delete t.yolo_before;
      if (yoloCoverIn(b).has(key(t.id))) { approveJoining(b, cover); return; }
    } else if (via && !same(via, t.id)) throw new Error(`${t.id} is already covered by YOLO on ${via}`);
    yoloOn(b, t.id);
  },
  addGroup: (name, prefix) => (b) => {
    if (b.groups.some((g) => g.name.toLowerCase() === name.toLowerCase())) throw new Error(`Group "${name}" already exists`);
    if (!PREFIX_RE.test(prefix)) throw new Error("Prefix: 1-6 letters or digits, starting with a letter");
    if (b.groups.some((g) => g.id === prefix)) throw new Error(`Prefix ${prefix} is already used`);
    b.groups.push({ id: prefix, name });
  },
  renameGroup: (gid, name) => (b) => { const g = b.groups.find((x) => x.id === gid); if (g) g.name = name; },
  moveGroup: (gid, delta) => (b) => {
    const i = b.groups.findIndex((g) => g.id === gid), j = i + delta;
    if (i >= 0 && j >= 0 && j < b.groups.length) [b.groups[i], b.groups[j]] = [b.groups[j], b.groups[i]];
  },
  // Puts a group just before another one, or last.
  placeGroup: (gid, before) => (b) => {
    const g = b.groups.find((x) => x.id === gid);
    if (!g) throw new Error(`Group ${gid} no longer exists`);
    b.groups.splice(b.groups.indexOf(g), 1);
    const j = before ? b.groups.findIndex((x) => x.id === before) : -1;
    b.groups.splice(j < 0 ? b.groups.length : j, 0, g);
  },
  deleteGroup: (gid, ids) => (b) => {
    if (!b.groups.some((g) => g.id === gid)) throw new Error(`Group ${gid} no longer exists`);
    removeGroup(b, gid, ids);
  },
};

