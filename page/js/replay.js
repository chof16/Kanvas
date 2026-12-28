// ---------------------------------------------------------------------------
// Undo: replaying a change on a newer board
// ---------------------------------------------------------------------------

// Compares values whatever order their keys are in: boards read back from the file have the canonical order.
const stableJson = (v) => JSON.stringify(v, (k, x) => (isObj(x) ? Object.fromEntries(Object.keys(x).sort().map((f) => [f, x[f]])) : x));
const sameJson = (a, b) => stableJson(a) === stableJson(b);

// A note is known by its author, time and text; its rank tells identical notes apart by their order.
const sameNote = (a, b) => a.at === b.at && a.by === b.by && a.text === b.text;
const noteRank = (t, n) => t.notes.slice(0, Math.max(0, t.notes.indexOf(n))).filter((x) => sameNote(x, n)).length;
function noteIndex(t, n, rank = 0) {
  const hits = t.notes.flatMap((x, i) => (sameNote(x, n) ? [i] : []));
  if (!hits.length) throw new Error(`That note on ${t.id} was changed meanwhile`);
  return hits[Math.min(rank, hits.length - 1)];
}

// Puts the listed tasks in this order, in the places they hold now.
function reorderTasks(b, ids) {
  const rank = new Map(ids.map((id, i) => [key(id), i]));
  const places = b.tasks.flatMap((t, i) => (rank.has(key(t.id)) ? [i] : []));
  const moved = places.map((i) => b.tasks[i]).sort((x, y) => rank.get(key(x.id)) - rank.get(key(y.id)));
  places.forEach((i, j) => { b.tasks[i] = moved[j]; });
}

// Re-applies the edits that turned `from` into `to` on the latest board, so changes that agents made
// in between survive. A field is only changed if it still holds its `from` value, a task or group is
// only removed if nobody changed it since, and dependencies and notes are merged item by item.
function replay(b, from, to) {
  let applied = 0, skipped = 0;
  const setField = (obj, f, was, now) => {
    if (sameJson(obj[f], now)) return;
    if (!sameJson(obj[f], was)) { skipped++; return; }
    if (now === undefined) delete obj[f]; else obj[f] = clone(now);
    applied++;
  };
  // Counts copies, so identical notes stay apart; an item already on the board is not added again.
  const mergeList = (obj, f, was, now) => {
    const before = obj[f] || [];
    const tally = (list) => list.reduce((m, x) => m.set(stableJson(x), (m.get(stableJson(x)) || 0) + 1), new Map());
    const W = tally(was), N = tally(now), C = tally(before);
    const want = (k) => {
      const n = N.get(k) || 0, d = n - (W.get(k) || 0), c = C.get(k) || 0;
      return d > 0 ? Math.min(c + d, n) : Math.max(c + d, 0);
    };
    const kept = new Map();
    const list = before.filter((x) => { const k = stableJson(x), i = (kept.get(k) || 0) + 1; kept.set(k, i); return i <= want(k); });
    const seen = new Map();
    now.forEach((x, i) => {
      const k = stableJson(x), n = (seen.get(k) || 0) + 1;
      seen.set(k, n);
      if (n > want(k) || list.filter((y) => stableJson(y) === k).length >= n) return;
      const prev = i ? list.findIndex((y) => sameJson(y, now[i - 1])) : -1;
      list.splice(i && prev < 0 ? list.length : prev + 1, 0, clone(x));
    });
    if (!sameJson(list, before)) { obj[f] = list; applied++; }
  };
  const removed = new Set(), created = new Set(), rewired = new Set();

  if (from.title !== to.title) setField(b, "title", from.title, to.title);

  const GF = new Map(from.groups.map((g) => [g.id, g])), GT = new Map(to.groups.map((g) => [g.id, g]));
  for (const id of new Set([...GF.keys(), ...GT.keys()])) {
    const was = GF.get(id), now = GT.get(id), cur = b.groups.find((g) => g.id === id);
    if (was && !now) {
      if (!cur) continue;
      if (!sameJson(cur, was)) { skipped++; continue; }
      b.groups = b.groups.filter((g) => g !== cur);
      for (const t of b.tasks) if (t.group === id) t.group = null;
      applied++;
    } else if (!was && now) {
      if (cur) { skipped++; continue; }
      b.groups.splice(Math.min(to.groups.indexOf(now), b.groups.length), 0, clone(now));
      applied++;
    } else if (cur) {
      for (const f of Object.keys({ ...was, ...now })) if (!sameJson(was[f], now[f])) setField(cur, f, was[f], now[f]);
    }
  }
  const order = (list) => list.map((g) => g.id).filter((id) => GF.has(id) && GT.has(id));
  if (!sameJson(order(from.groups), order(to.groups)) && sameJson(order(b.groups), order(from.groups))) {
    const rank = new Map(to.groups.map((g, i) => [g.id, i]));
    b.groups.sort((x, y) => (rank.get(x.id) ?? Infinity) - (rank.get(y.id) ?? Infinity));
    applied++;
  }

  const TF = new Map(from.tasks.map((t) => [key(t.id), t])), TT = new Map(to.tasks.map((t) => [key(t.id), t]));
  for (const k of new Set([...TF.keys(), ...TT.keys()])) {
    const was = TF.get(k), now = TT.get(k), cur = b.tasks.find((t) => key(t.id) === k);
    if (was && !now) {
      if (!cur) continue;
      if (!sameJson(cur, was)) { skipped++; continue; }
      b.tasks = b.tasks.filter((t) => t !== cur);
      removed.add(k);
      applied++;
    } else if (!was && now) {
      if (cur) { skipped++; continue; }
      b.tasks.splice(Math.min(to.tasks.indexOf(now), b.tasks.length), 0, clone(now));
      created.add(k);
      applied++;
    } else if (!cur) {
      skipped++;
    } else {
      for (const f of Object.keys({ ...was, ...now })) {
        if (sameJson(was[f], now[f])) continue;
        if (f === "deps") rewired.add(k);
        if ((f === "deps" || f === "notes") && Array.isArray(was[f]) && Array.isArray(now[f])) mergeList(cur, f, was[f], now[f]);
        else setField(cur, f, was[f], now[f]);
      }
    }
  }
  const taskOrder = (list) => list.map((t) => key(t.id)).filter((k) => TF.has(k) && TT.has(k));
  if (!sameJson(taskOrder(from.tasks), taskOrder(to.tasks))) {
    if (sameJson(taskOrder(b.tasks), taskOrder(from.tasks))) { reorderTasks(b, taskOrder(to.tasks)); applied++; } else skipped++;
  }

  const ix = indexOf(b);
  for (const t of b.tasks) {
    if (removed.size) t.deps = t.deps.filter((d) => !removed.has(key(d)));
    if (created.has(key(t.id))) t.deps = t.deps.filter((d) => ix.has(key(d)));
    if (t.group && created.has(key(t.id)) && !b.groups.some((g) => g.id === t.group)) t.group = null;
  }
  for (const t of b.tasks) {
    if (!created.has(key(t.id)) && !rewired.has(key(t.id))) continue;
    for (const d of t.deps) if (reaches(b, d, t.id)) throw new Error(`that would make ${t.id} and ${d} depend on each other`);
  }
  return { applied, skipped };
}

