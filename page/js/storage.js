// ---------------------------------------------------------------------------
// Storage backends: local server, a file opened in the browser, memory, snapshot
// ---------------------------------------------------------------------------

// Every store keeps the version of the board the page last confirmed: load() and save() set it, and
// poll() returns { board, accept } so the version only moves when the page takes that board.
// save(fn, base) returns { board, base }: what was written, and the board fn was applied to.
function serverStore() {
  let etag = null;
  const parse = async (r) => normalize(JSON.parse(await r.text()));
  // Errors that mean the page cannot reach the board carry `lost`.
  const lostError = (message) => Object.assign(new Error(message), { lost: true });
  // A read that hangs (the computer running Kanvas asleep, a dropped network) counts as lost after 10 s. A write may
  // have landed even so, and waits for its answer.
  const ask = async (opts, read = true) => {
    const stop = new AbortController(), timer = read && setTimeout(() => stop.abort(), 10000);
    try { return await fetch("api/board", Object.assign({ signal: stop.signal }, opts)); }
    catch (e) { throw lostError("Kanvas stopped running or cannot be reached"); }
    finally { clearTimeout(timer); }
  };
  const answered = (r) => (r.status === 404 ? Object.assign(lostError("this board was closed in Kanvas"), { closed: true }) : new Error(`server answered ${r.status}`));
  return {
    kind: "server",
    async load() {
      const r = await ask({ cache: "no-store" });
      if (!r.ok) throw answered(r);
      etag = r.headers.get("ETag");
      return parse(r);
    },
    async poll() {
      const r = await ask({ cache: "no-store", headers: etag ? { "If-None-Match": etag } : {} });
      if (r.status === 304) return null;
      if (!r.ok) throw answered(r);
      const tag = r.headers.get("ETag"), board = await parse(r);
      return { board, accept: () => { etag = tag; } };
    },
    async save(fn, base) {
      for (let attempt = 0; attempt < 6; attempt++) {
        const draft = clone(base);
        fn(draft);
        const r = await ask({
          method: "PUT",
          headers: Object.assign({ "Content-Type": "application/json" }, etag ? { "If-Match": etag } : {}),
          body: serialize(draft),
        }, false);
        const text = await r.text();
        if (r.ok || r.status === 409) {
          etag = r.headers.get("ETag");
          const result = normalize(JSON.parse(text));
          if (r.ok) return { board: result, base };
          base = result; // someone else (an agent) wrote first: replay the change on top
          continue;
        }
        let msg = r.statusText;
        try { msg = JSON.parse(text).error || msg; } catch (e) { /* not JSON */ }
        throw new Error(msg);
      }
      throw new Error("the board kept changing; try again");
    },
    // The page lives at /<board>/, so the server's kanvas-files/ for this board is a relative address.
    imageUrl: (ref) => ref,
    async upload(file) {
      let r;
      try { r = await fetch("api/files", { method: "POST", headers: { "Content-Type": file.type }, body: file }); }
      catch (e) { throw new Error("Kanvas stopped running or cannot be reached"); }
      const text = await r.text();
      let info = {};
      try { info = JSON.parse(text); } catch (e) { /* not JSON */ }
      if (!r.ok) throw new Error(info.error || `server answered ${r.status}`);
      return info.path;
    },
  };
}

function fileStore(handle) {
  let lastText = null, lastMod = 0, lastSize = -1;
  const remember = (f, text) => { lastText = text; lastMod = f.lastModified; lastSize = f.size; };
  const read = async () => (await handle.getFile()).text();
  return {
    kind: "file",
    name: handle.name,
    async load() {
      const f = await handle.getFile();
      const text = await f.text();
      remember(f, text);
      return normalize(JSON.parse(text));
    },
    async poll() {
      const f = await handle.getFile();
      if (f.lastModified === lastMod && f.size === lastSize) return null;
      const text = await f.text();
      if (text === lastText) { remember(f, text); return null; }
      return { board: normalize(JSON.parse(text)), accept: () => remember(f, text) };
    },
    // The CLI's lock file is out of reach from a file handle. An agent's write since the file was read is caught by
    // reading it again just before close() puts the new text in place, and the change is made again on top of it.
    async save(fn, base) {
      let current = await read();
      for (let attempt = 0; attempt < 6; attempt++) {
        if (attempt || current !== lastText) base = normalize(JSON.parse(current));
        const draft = clone(base);
        fn(draft);
        const text = serialize(draft);
        const w = await handle.createWritable();
        await w.write(text);
        const again = await read();
        if (again !== current) { await w.abort(); current = again; continue; }
        await w.close();
        const f = await handle.getFile(), now = await f.text();
        // A write that landed right after this one is read at the next poll.
        if (now === text) remember(f, text); else { lastText = text; lastMod = -1; }
        return { board: normalize(JSON.parse(text)), base };
      }
      throw new Error("the board kept changing; try again");
    },
  };
}

function memoryStore(name, initial) {
  return {
    kind: "memory",
    name,
    dirty: false,
    async load() { return normalize(clone(initial)); },
    async poll() { return null; },
    async save(fn, base) { const d = clone(base); fn(d); this.dirty = true; initial = d; return { board: d, base }; },
  };
}

function snapshotStore(el) {
  const data = JSON.parse(el.textContent), files = document.getElementById("kanvas-files");
  const images = files ? JSON.parse(files.textContent) : {};
  return {
    kind: "snapshot", readOnly: true, at: el.dataset.at, boardName: el.dataset.name,
    async load() { return normalize(data); }, async poll() { return null; },
    imageUrl: (ref) => (Object.prototype.hasOwnProperty.call(images, ref) && /^data:image\/(png|jpeg|gif|webp);base64,/.test(images[ref]) ? images[ref] : null),
  };
}

async function open(s) {
  const b = await s.load();
  store = s;
  ui.view = usableView(ui.view);
  confirmed = b;
  setBoard(clone(b));
  edits.undo = [];
  edits.redo = [];
  renderUndo();
  document.body.classList.toggle("readonly", !!s.readOnly);
  $("#welcome").hidden = true;
  fitted = false;
  const hash = decodeURIComponent(location.hash.slice(1));
  if (hash && get(hash)) ui.selected = get(hash).id;
  setSync("ok");
  render();
}

async function commit(fn, { record = true, onFail = null } = {}) {
  if (!store || store.readOnly) { toast("This snapshot is read-only"); return false; }
  // Refused at once, so nothing looks saved and then vanishes; the banner says how to bring Kanvas back.
  if (closingBoard) return false;
  if (lost) { toast(`Not saved: ${lost}`, "error"); if (onFail) onFail(new Error(lost)); return false; }
  let draft;
  const before = clone(board);
  try { draft = clone(board); fn(draft); } catch (e) { toast(e.message, "error"); if (onFail) onFail(e); return false; }
  const entry = record ? remember(before, draft) : null;
  setBoard(draft);
  render();
  pending++;
  writes++;
  saveQueue = saveQueue.then(async () => {
    try {
      const saved = await store.save(fn, confirmed);
      confirmed = saved.board;
      // Undo reverts what was written, which differs from the draft when the change was replayed on agent edits.
      if (entry) { entry.before = saved.base; entry.after = saved.board; }
      setSync("ok");
    } catch (e) {
      toast(`Not saved: ${e.message}`, "error");
      if (entry) forget(entry);
      if (onFail) onFail(e);
      try { confirmed = await store.load(); } catch (err) { setSync("bad", err.message, err.lost, err.closed); }
    } finally {
      pending--;
      if (!pending) { setBoard(clone(confirmed)); render(); }
    }
  });
  return true;
}

async function poll() {
  if (store && !pending && document.visibilityState === "visible") {
    const seen = writes;
    try {
      const fresh = await store.poll();
      if (seen === writes && !closingBoard && store.kind !== "memory" && store.kind !== "snapshot") setSync("ok");
      // A board read while a save ran may not match the version that save left: drop it and read again next time.
      if (fresh && !pending && writes === seen) { fresh.accept(); applyRemote(fresh.board); }
    } catch (e) {
      setSync("bad", e.message, e.lost, e.closed);
    }
  }
  setTimeout(poll, POLL_MS);
}

function applyRemote(fresh) {
  const before = new Map(board.tasks.map((t) => [key(t.id), t]));
  confirmed = fresh;
  setBoard(clone(fresh));
  const changed = board.tasks.filter((t) => !sameJson(before.get(key(t.id)), t)).map((t) => t.id);
  const withdrawn = [...before.values()].filter((t) => t.state === "proposed" && !get(t.id));
  if (ui.selected && !get(ui.selected)) {
    if (!withdrawn.some((t) => same(t.id, ui.selected))) toast(`${ui.selected} was removed`);
    ui.selected = null;
  }
  render();
  flash(changed);
  announce(board.tasks.filter((t) => moved(before.get(key(t.id)), t)).map((t) => [t, before.get(key(t.id))]), withdrawn);
}

const revised = (old, t) => old.state === "proposed" && t.state === "proposed" && ["title", "desc", "group", "deps"].some((k) => !sameJson(old[k], t[k]));
const asked = (old, t) => !!openQuestion(t) && (!old || t.notes.slice(old.notes.length).some((n) => !isStatus(n)));
const moved = (old, t) => !old || old.state !== t.state || revised(old, t) || asked(old, t);

// What agents did since the last poll, as toasts that lead to the task, and in the activity list of the inbox.
// `where` is another board's { name, title }, or null for this one. The author is only known when the move added a note.
const ACTIVITY = { proposed: "proposed", doing: "started", review: "finished", done: "finished", todo: "paused" };
// A plan arrives as many proposals at once, so planning toasts only on the board it happens on.
const PLANNING = new Set(["proposed", "revised", "withdrew"]);
function announce(moves, withdrawn, where = null, b = board) {
  const shown = moves.filter(([t, old]) => ACTIVITY[t.state] && !(t.state === "todo" && (!old || old.state !== "doing")));
  const name = where ? where.name : boardHere(), ix = indexOf(b);
  let events = [
    ...withdrawn.map((t) => ({ id: t.id, title: t.title, verb: "withdrew", state: null, by: null })),
    ...shown.map(([t, old]) => {
      const last = t.notes[t.notes.length - 1], by = last && t.notes.length > (old ? old.notes.length : 0) ? last.by : !old && t.by !== "human" ? t.by || null : null;
      if (asked(old, t)) return { id: t.id, title: t.title, verb: "asks", state: "ask", by: openQuestion(t).by || null };
      const verb = old && revised(old, t) ? "revised" : !old && t.state === "proposed" ? "proposed" : ACTIVITY[t.state];
      return { id: t.id, title: t.title, verb, state: vstateIn(ix, t), by };
    }),
  ];
  if (where) events = events.filter((e) => !PLANNING.has(e.verb));
  if (!events.length) return;
  const there = () => where ? h("span", { class: "where" }, where.title || where.name) : null;
  // Each question has a toast of its own, shown last so the others do not push it out, and it stays longer: the agent
  // is stuck until the human replies.
  const asks = events.filter((e) => e.verb === "asks"), rest = events.filter((e) => e.verb !== "asks");
  if (rest.length > 3) toast([there(), h("span", { class: "msg" }, `${rest.length} tasks changed`)], "activity", 4200, where ? () => goTask(where.name) : null);
  else for (const e of rest) toast([there(), ...activityLine(e)], "activity", 4200, e.state ? () => goTask(name, e.id) : null);
  for (const e of asks) toast([there(), ...activityLine(e)], "activity ask", 10000, () => goTask(name, e.id));
}

// "claude finished BE-02 Fetch forecasts [Review]", or "Finished BE-02 Fetch forecasts" when the author is unknown.
// The verb comes before the title, which long titles cut short.
const SAYS = { asks: "waits for your reply on" };
function activityLine(e) {
  const task = [h("span", { class: "cid" }, e.id), " ", e.title];
  const verb = e.verb === "withdrew" ? "Withdrawn" : e.verb === "asks" ? "Waiting for your reply:" : e.verb[0].toUpperCase() + e.verb.slice(1);
  const words = e.by && e.verb !== "withdrew" ? [h("b", {}, e.by), ` ${SAYS[e.verb] || e.verb} `, task] : [h("b", {}, verb), " ", task];
  return [e.by ? agentMark(e.by) : null, h("span", { class: "msg" }, words), e.state ? h("span", { class: `badge s-${e.state}` }, LABEL[e.state]) : null];
}
