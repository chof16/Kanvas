// ---------------------------------------------------------------------------
// Graph layout (pure: the tests run it under Node)
// ---------------------------------------------------------------------------

// Dependencies another dependency of the same task already implies, as "dep>task" keys.
function impliedEdges(depsOf) {
  const memo = new Map();
  const upOf = (k) => {
    if (memo.has(k)) return memo.get(k);
    const seen = new Set(), stack = [...(depsOf.get(k) || [])];
    while (stack.length) {
      const x = stack.pop();
      if (seen.has(x)) continue;
      seen.add(x);
      stack.push(...(depsOf.get(x) || []));
    }
    memo.set(k, seen);
    return seen;
  };
  const out = new Set();
  for (const [k, ds] of depsOf) for (const d of ds) if (ds.some((o) => o !== d && upOf(o).has(d))) out.add(`${d}>${k}`);
  return out;
}

// Pairs i < j with a[i] > a[j], by merge sort.
function inversions(a) {
  if (a.length < 2) return 0;
  const mid = a.length >> 1, l = a.slice(0, mid), r = a.slice(mid);
  let n = inversions(l) + inversions(r), i = 0, j = 0, k = 0;
  while (i < l.length && j < r.length) {
    if (l[i] <= r[j]) a[k++] = l[i++];
    else { a[k++] = r[j++]; n += l.length - i; }
  }
  while (i < l.length) a[k++] = l[i++];
  while (j < r.length) a[k++] = r[j++];
  return n;
}

// The finished tasks of a lane with FOLD_MIN or more of them fold into one stub, so they stop crowding the open work.
// Lanes in `open` (group ids, "" for Ungrouped) show them, and keep their stub to fold them again; the task `keep`
// shows in any case. Arrows to and from folded tasks go with them, as when finished tasks are hidden: a finished
// dependency holds nothing up. Returns the tasks to lay out and the stubs, with the ids of their lanes' finished
// tasks (`ids`) and of those folded away (`folded`).
function foldDone(tasks, b, open, keep = null) {
  const known = new Set(b.groups.map((g) => g.id)), done = new Map();
  for (const t of tasks) {
    const g = known.has(t.group) ? t.group : null;
    if (t.state === "done") done.set(g, [...(done.get(g) || []), t.id]);
  }
  const stubs = [], gone = new Set();
  for (const [group, ids] of done) {
    if (ids.length < FOLD_MIN) continue;
    const shown = open.has(group || ""), folded = shown ? [] : ids.filter((id) => !(keep && same(id, keep)));
    for (const id of folded) gone.add(key(id));
    stubs.push({ key: `done:${group || ""}`, group, ids, folded, open: shown });
  }
  return { tasks: tasks.filter((t) => !gone.has(key(t.id))), stubs };
}

// `tasks` are the visible tasks of board `b`; `levelGap` is the space between dependency levels.
// Depth runs along the flow (right or down); lanes, and the cards of a lane at one depth,
// stack across it. An arrow that skips depths gets a thin slot in every depth it passes, so
// it runs between cards instead of under them. Implied arrows get no slots: they are hidden
// unless one of their tasks is selected. With `manual`, the cards of a lane at one depth keep
// their order in `tasks`. Without `emptyLanes`, groups with none of `tasks` get no lane. `stubs`
// come from foldDone; each leads the cell of its lane's first cards, or the first depth.
// Lanes share tracks where their depths allow, as long as that makes no more arrows cross than
// a track per lane: lanes that add crossings get a track of their own, the later ones first.
function layout(tasks, b, opts) {
  const run = (alone) => layoutIn(tasks, b, { ...opts, alone });
  let best = run(new Set());
  const sharing = best.lanes.filter((l) => best.lanes.some((o) => o !== l && o.track === l.track)).map((l) => l.id);
  if (!sharing.length) return best;
  const plain = run(new Set(best.lanes.map((l) => l.id))), alone = new Set();
  for (const id of sharing.reverse()) {
    if (best.cross <= plain.cross) break;
    const trial = run(new Set([...alone, id]));
    if (trial.cross < best.cross) { alone.add(id); best = trial; }
  }
  return best.cross <= plain.cross ? best : plain;
}

// The layout with the lanes of the groups in `alone` on a track each; `cross` counts its crossings.
function layoutIn(tasks, b, { vertical, levelGap, manual = false, emptyLanes = true, stubs = [], alone = new Set() }) {
  const vis = new Map(tasks.map((t) => [key(t.id), t]));
  const depsOf = new Map(tasks.map((t) => [key(t.id), t.deps.map(key).filter((d) => vis.has(d))]));
  const depth = chainDepths(depsOf);
  const maxDepth = Math.max(0, ...depth.values());
  const implied = impliedEdges(depsOf);
  const CL = vertical ? CH : CW, CA = vertical ? CW : CH;
  const P = (along, across) => (vertical ? { x: across, y: along } : { x: along, y: across });
  const colStart = (d) => (vertical ? LANE_HEAD : LANE_PAD) + d * (CL + levelGap);

  const knownGroups = new Set(b.groups.map((g) => g.id));
  const lanes = b.groups.map((g, i) => ({ id: g.id, name: g.name, color: GROUP_COLORS[i % GROUP_COLORS.length], cells: new Map() }))
    .filter((l) => emptyLanes || tasks.some((t) => t.group === l.id) || stubs.some((s) => s.group === l.id));
  if (tasks.some((t) => !knownGroups.has(t.group)) || stubs.some((s) => s.group === null)) lanes.push({ id: null, name: "Ungrouped", color: "var(--faint)", cells: new Map() });
  const laneOfTask = (t) => lanes.find((l) => l.id === (knownGroups.has(t.group) ? t.group : null));

  // Nodes are cards (task keys) and slots ("dep>task@depth"), linked along each arrow.
  const size = new Map(), laneOf = new Map(), depthOf = new Map(), up = new Map(), down = new Map();
  const node = (k, lane, d, s) => {
    size.set(k, s); laneOf.set(k, lane); depthOf.set(k, d); up.set(k, []); down.set(k, []);
    if (!lane.cells.has(d)) lane.cells.set(d, []);
    lane.cells.get(d).push(k);
  };
  for (const t of tasks) node(key(t.id), laneOfTask(t), depth.get(key(t.id)), CA);
  for (const s of stubs) {
    const lane = lanes.find((l) => l.id === s.group), d = Math.min(...lane.cells.keys(), Infinity);
    node(s.key, lane, d < Infinity ? d : 0, vertical ? CW : STUB);
    lane.cells.get(depthOf.get(s.key)).unshift(lane.cells.get(depthOf.get(s.key)).pop());
  }
  const stubKeys = new Set(stubs.map((s) => s.key));
  const drawn = [];
  for (const [k, ds] of depsOf) for (const d of ds) if (!implied.has(`${d}>${k}`)) drawn.push([d, k]);

  // Lanes whose depths do not overlap share a track (a row across the flow, a column when it runs down), so
  // groups that follow one another sit side by side instead of in a staircase. In group order, each lane takes
  // the first track with room for its depths, which include those the slots of its arrows to other lanes may
  // take: the later lane of the two reserves them. With little room between depths, a lane after another in its
  // track keeps an empty depth before it for its head.
  const sep = vertical && levelGap < LANE_HEAD + LANE_GAP / 2 + LANE_PAD ? 2 : 1;
  for (const l of lanes) { const ds = [...l.cells.keys()]; l.lo = Math.min(...ds); l.hi = Math.max(...ds); }
  for (const [d, k] of drawn) {
    const a = laneOf.get(d), c = laneOf.get(k), l = lanes.indexOf(a) > lanes.indexOf(c) ? a : c;
    if (a !== c && depth.get(k) - depth.get(d) > 1) { l.lo = Math.min(l.lo, depth.get(d) + 1); l.hi = Math.max(l.hi, depth.get(k) - 1); }
  }
  const tracks = [];
  const clear = (o, lo, hi) => o.lo <= o.hi && (o.hi + sep <= lo || hi + sep <= o.lo);
  const fits = (l, lo, hi) => tracks[l.track].every((o) => o === l || clear(o, Math.min(l.lo, lo), Math.max(l.hi, hi)));
  const extend = (l, lo, hi) => { l.lo = Math.min(l.lo, lo); l.hi = Math.max(l.hi, hi); };
  for (const l of lanes) {
    l.track = l.lo <= l.hi && !alone.has(l.id) ? tracks.findIndex((tr) => tr.every((o) => !alone.has(o.id) && clear(o, l.lo, l.hi))) : -1;
    if (l.track < 0) l.track = tracks.push([]) - 1;
    tracks[l.track].push(l);
  }

  const chains = [];
  for (const [d, k] of drawn) {
    const via = [], lo = depth.get(d) + 1, hi = depth.get(k) - 1;
    // Slots start in the arrow's first lane if its track has room for them, else in its last, which reserved them.
    const lane = fits(laneOf.get(d), lo, hi) ? laneOf.get(d) : laneOf.get(k);
    if (lo <= hi) extend(lane, lo, hi);
    for (let x = lo; x <= hi; x++) { node(`${d}>${k}@${x}`, lane, x, SLOT); via.push(`${d}>${k}@${x}`); }
    const path = [d, ...via, k];
    for (let i = 1; i < path.length; i++) { down.get(path[i - 1]).push(path[i]); up.get(path[i]).push(path[i - 1]); }
    chains.push({ from: d, to: k, via });
  }

  // Offsets of nodes within their lane (`at`), lane positions, and node centers across the flow.
  const at = new Map(), center = new Map();
  const gap = (a, c) => (size.get(a) === SLOT || size.get(c) === SLOT ? SLOT_GAP : GAP_Y);
  const stack = () => {
    for (const l of lanes) for (const ids of l.cells.values()) {
      let o = 0;
      ids.forEach((k, i) => { if (i) o += gap(ids[i - 1], k); at.set(k, o); o += size.get(k); });
    }
  };
  const place = () => {
    let offset = 0;
    for (const track of tracks) {
      let extent = 0;
      for (const l of track) for (const ids of l.cells.values()) for (const k of ids) extent = Math.max(extent, at.get(k) + size.get(k));
      for (const l of track) {
        if (vertical) {
          Object.assign(l, { left: offset, top: 0, width: LANE_PAD * 2 + (extent || CW) });
          l.base = l.left + LANE_PAD;
        } else {
          Object.assign(l, { left: 0, top: offset, height: LANE_HEAD + (extent || 54) + LANE_PAD });
          l.base = l.top + LANE_HEAD;
        }
      }
      offset += (vertical ? track[0].width : track[0].height) + LANE_GAP;
    }
    for (const [k, l] of laneOf) center.set(k, l.base + at.get(k) + size.get(k) / 2);
    return offset;
  };
  const restack = () => { stack(); place(); };
  restack();

  // Every arrow now spans one gap between depths, and two arrows in a gap cross exactly when
  // their ends are in opposite orders, so crossings are counted from ranks across the flow.
  const rank = new Map();
  const rankCell = (ids, li) => ids.forEach((k, i) => rank.set(k, lanes[li].track * 1e6 + i));
  const rankAll = () => lanes.forEach((l, li) => { for (const ids of l.cells.values()) rankCell(ids, li); });
  const nodesAt = Array.from({ length: maxDepth + 1 }, () => []);
  for (const [k, d] of depthOf) if (d >= 0 && d <= maxDepth) nodesAt[d].push(k);
  const ups = new Map(), downs = new Map();
  for (const [k, d] of depthOf) {
    ups.set(k, up.get(k).filter((n) => depthOf.get(n) === d - 1));
    downs.set(k, down.get(k).filter((n) => depthOf.get(n) === d + 1));
  }
  const crossings = () => {
    let c = 0;
    for (let d = 0; d < maxDepth; d++) {
      const segs = [];
      for (const k of nodesAt[d]) for (const n of downs.get(k)) segs.push([rank.get(k), rank.get(n)]);
      segs.sort((a, e) => a[0] - e[0] || a[1] - e[1]);
      c += inversions(segs.map((s) => s[1]));
    }
    return c;
  };
  // Crossings between the arrows of u and those of v on one side, with u placed before v.
  const pairCrossings = (u, v, side) => {
    let c = 0;
    for (const a of side.get(u)) for (const e of side.get(v)) if (rank.get(a) > rank.get(e)) c++;
    return c;
  };
  // Crossings of the arrow through `path` (adjacent depths) with the other arrows.
  const pathCrossings = (path) => {
    let c = 0;
    for (let i = 1; i < path.length; i++) {
      const ra = rank.get(path[i - 1]), rb = rank.get(path[i]);
      for (const x of nodesAt[depthOf.get(path[i - 1])]) for (const y of downs.get(x)) if ((ra - rank.get(x)) * (rb - rank.get(y)) < 0) c++;
    }
    return c;
  };
  const allCells = () => lanes.flatMap((l, li) => [...l.cells.entries()].map(([d, ids]) => ({ d, ids, li })));
  let cells = allCells();
  const snapshot = () => cells.map((c) => [...c.ids]);
  const restore = (s) => { cells.forEach((c, i) => c.ids.splice(0, c.ids.length, ...s[i])); restack(); rankAll(); };

  // Barycenter sweeps, depth by depth: order each cell by where its neighbours sit across the flow.
  const bary = (k, nbrs) => (nbrs.length ? nbrs.reduce((s, n) => s + center.get(n), 0) / nbrs.length : center.get(k));
  rankAll();
  let best = snapshot(), bestCross = crossings();
  for (let pass = 0; pass < 8 && bestCross; pass++) {
    const forward = pass % 2 === 0;
    for (let i = 0; i <= maxDepth; i++) {
      const d = forward ? i : maxDepth - i;
      for (const l of lanes) {
        const ids = l.cells.get(d);
        if (!ids || ids.length < 2) continue;
        const score = new Map(ids.map((k) => [k, bary(k, forward ? up.get(k) : down.get(k))]));
        ids.sort((a, e) => score.get(a) - score.get(e));
      }
      restack();
    }
    rankAll();
    const c = crossings();
    if (c < bestCross) { best = snapshot(); bestCross = c; }
  }
  restore(best);

  // A long arrow between lanes starts in its source lane and moves to its target lane in
  // one gap; pick the gap where that crosses the fewest arrows.
  const moveTo = (w, lane) => {
    const d = depthOf.get(w), from = laneOf.get(w);
    if (from === lane) return;
    from.cells.get(d).splice(from.cells.get(d).indexOf(w), 1);
    if (!lane.cells.has(d)) lane.cells.set(d, []);
    const ids = lane.cells.get(d), target = bary(w, [...up.get(w), ...down.get(w)]);
    const i = ids.findIndex((k) => center.get(k) > target);
    ids.splice(i < 0 ? ids.length : i, 0, w);
    laneOf.set(w, lane);
  };
  const saveCells = (ds) => lanes.map((l) => ds.map((d) => [d, l.cells.has(d) ? [...l.cells.get(d)] : null]));
  const loadCells = (s) => lanes.forEach((l, li) => {
    for (const [d, ids] of s[li]) {
      if (!ids) { l.cells.delete(d); continue; }
      l.cells.set(d, [...ids]);
      for (const k of ids) laneOf.set(k, l);
      rankCell(l.cells.get(d), li);
    }
  });
  const rankDepths = (ds) => lanes.forEach((l, li) => { for (const d of ds) if (l.cells.has(d)) rankCell(l.cells.get(d), li); });
  for (const { from, to, via } of chains) {
    const src = laneOf.get(from), dst = laneOf.get(to);
    if (src === dst || !via.length) continue;
    const ds = via.map((w) => depthOf.get(w)), path = [from, ...via, to], last = ds.length - 1;
    const start = saveCells(ds);
    // Only gaps that keep both lanes clear of the other lanes in their tracks.
    const open = (s) => (!s || fits(src, ds[0], ds[s - 1])) && (s > last || fits(dst, ds[s], ds[last]));
    let bestAt = laneOf.get(via[0]) === src ? via.length : 0, fewest = pathCrossings(path);
    for (let s = 0; s <= via.length; s++) {
      if (s === bestAt || !open(s)) continue;
      loadCells(start);
      via.forEach((w, i) => moveTo(w, i < s ? src : dst));
      rankDepths(ds);
      const c = pathCrossings(path);
      if (c < fewest) { fewest = c; bestAt = s; }
    }
    loadCells(start);
    via.forEach((w, i) => moveTo(w, i < bestAt ? src : dst));
    rankDepths(ds);
    if (bestAt) extend(src, ds[0], ds[bestAt - 1]);
    if (bestAt <= last) extend(dst, ds[bestAt], ds[last]);
  }
  cells = allCells();

  // Swap neighbours within a cell while that removes crossings.
  const transpose = (pinned) => {
    for (let round = 0, improved = true; improved && round < 8; round++) {
      improved = false;
      for (const { ids, li } of cells) {
        for (let i = 0; i + 1 < ids.length; i++) {
          const u = ids[i], v = ids[i + 1];
          if (pinned(u) && pinned(v)) continue;
          if (pairCrossings(v, u, ups) + pairCrossings(v, u, downs) < pairCrossings(u, v, ups) + pairCrossings(u, v, downs)) {
            ids[i] = v; ids[i + 1] = u;
            rankCell(ids, li);
            improved = true;
          }
        }
      }
    }
  };
  transpose(() => false);
  // The manual layout puts the cards of each cell back in file order, in the places cards hold,
  // then moves only slots. A file in the automatic order thus gives the automatic layout.
  if (manual) {
    const fileOrder = new Map(tasks.map((t, i) => [key(t.id), i]));
    const isCard = (k) => fileOrder.has(k);
    for (const { ids, li } of cells) {
      const places = ids.flatMap((k, i) => (isCard(k) ? [i] : []));
      const cards = places.map((i) => ids[i]).sort((a, e) => fileOrder.get(a) - fileOrder.get(e));
      places.forEach((i, j) => { ids[i] = cards[j]; });
      rankCell(ids, li);
    }
    transpose(isCard);
  }
  // Stubs have no arrows, so leading their cells changes no crossings.
  for (const { ids, li } of cells) {
    const i = ids.findIndex((k) => stubKeys.has(k));
    if (i > 0) { ids.unshift(...ids.splice(i, 1)); rankCell(ids, li); }
  }

  // Arrow ends spread along each card side, in the order of the nodes at their other ends.
  const outOff = new Map(), inOff = new Map();
  const spread = (k, nbrs) => {
    const s = size.get(k) !== SLOT && nbrs.length > 1 ? Math.min(PORT_GAP, (CA - 2 * PORT_MARGIN) / (nbrs.length - 1)) : 0;
    const order = [...nbrs].sort((a, e) => rank.get(a) - rank.get(e));
    return new Map(order.map((n, i) => [n, (i - (order.length - 1) / 2) * s]));
  };
  for (const k of size.keys()) { outOff.set(k, spread(k, down.get(k))); inOff.set(k, spread(k, up.get(k))); }

  // Straight arrows (after Brandes and Köpf): within a lane, link each node to one neighbour
  // at an adjacent depth so the arrow between them runs straight, without links crossing.
  // Linked nodes move as one chain; chains then stack as tightly as order and spacing allow.
  // Linking toward dependencies and toward dependents give different results; keep the one
  // with more straight arrows.
  const alignChains = (forward) => {
    const prev = new Map(), linked = new Set();
    const side = forward ? ups : downs;
    for (const l of lanes) {
      for (let i = 1; i <= maxDepth; i++) {
        const ids = l.cells.get(forward ? i : maxDepth - i);
        if (!ids) continue;
        let last = -Infinity;
        for (const v of ids) {
          const nbrs = side.get(v).filter((u) => laneOf.get(u) === l).sort((a, e) => rank.get(a) - rank.get(e));
          const m = nbrs.length;
          const medians = m % 2 ? [nbrs[(m - 1) / 2]] : m ? [nbrs[m / 2 - 1], nbrs[m / 2]] : [];
          for (const u of medians) {
            if (linked.has(u) || rank.get(u) <= last) continue;
            prev.set(v, u);
            linked.add(u);
            last = rank.get(u);
            break;
          }
        }
      }
    }
    // Offset of each node from the start of its chain's first node, so linked arrows are straight.
    const root = new Map(), rel = new Map();
    const resolve = (v) => {
      if (root.has(v)) return;
      const u = prev.get(v);
      if (!u) { root.set(v, v); rel.set(v, 0); return; }
      resolve(u);
      const [a, e] = forward ? [u, v] : [v, u];
      root.set(v, root.get(u));
      rel.set(v, rel.get(u) + size.get(u) / 2 - size.get(v) / 2 + (forward ? outOff.get(a).get(e) - inOff.get(e).get(a) : inOff.get(e).get(a) - outOff.get(a).get(e)));
    };
    for (const k of size.keys()) resolve(k);
    // Push chains apart until every cell keeps its order and spacing.
    const x = new Map([...root.values()].map((r) => [r, 0]));
    for (let round = 0, moved = true; moved && round < size.size; round++) {
      moved = false;
      for (const l of lanes) for (const ids of l.cells.values()) {
        for (let i = 1; i < ids.length; i++) {
          const a = ids[i - 1], c = ids[i];
          const need = x.get(root.get(a)) + rel.get(a) + size.get(a) + gap(a, c) - rel.get(c);
          if (x.get(root.get(c)) < need) { x.set(root.get(c), need); moved = true; }
        }
      }
    }
    const offsets = new Map([...size.keys()].map((k) => [k, x.get(root.get(k)) + rel.get(k)]));
    return { offsets, links: prev.size };
  };
  const chosen = [alignChains(false), alignChains(true)].reduce((a, e) => (e.links > a.links ? e : a));
  for (const l of lanes) {
    const ks = [...l.cells.values()].flat();
    const top = Math.min(...ks.map((k) => chosen.offsets.get(k)));
    for (const k of ks) at.set(k, Math.round(chosen.offsets.get(k) - top));
  }
  // A lane narrower than its track moves across it to straighten the most arrows to other lanes,
  // those from its dependencies first. Lanes go in flow order, so each follows the one it waits on.
  place();
  for (const track of tracks) {
    if (track.length < 2) continue;
    const nodes = (l) => [...l.cells.values()].flat(), extent = (l) => Math.max(0, ...nodes(l).map((k) => at.get(k) + size.get(k)));
    const room = Math.max(...track.map(extent));
    const firstDepth = (l) => Math.min(...nodes(l).map((k) => depthOf.get(k)));
    const order = [...track].sort((a, c) => firstDepth(a) - firstDepth(c));
    for (let round = 0, changed = true; changed && round < 4; round++) {
      changed = false;
      for (const l of order) {
        const ks = nodes(l), lo = -Math.min(...ks.map((k) => at.get(k))), hi = room - extent(l);
        const pulls = [
          ...ks.flatMap((k) => up.get(k).filter((n) => laneOf.get(n) !== l).map((n) => center.get(n) + outOff.get(n).get(k) - inOff.get(k).get(n) - center.get(k))),
          ...ks.flatMap((k) => down.get(k).filter((n) => laneOf.get(n) !== l).map((n) => center.get(n) + inOff.get(n).get(k) - outOff.get(k).get(n) - center.get(k))),
        ].map((p) => Math.round(clamp(p, lo, hi)));
        const count = (p) => pulls.filter((q) => q === p).length, mean = pulls.reduce((s, p) => s + p, 0) / (pulls.length || 1);
        const better = (p, best) => count(p) - count(best) || Math.abs(best - mean) - Math.abs(p - mean);
        const shift = pulls.reduce((best, p) => (better(p, best) > 0 ? p : best), pulls[0] || 0);
        if (!shift) continue;
        for (const k of ks) { at.set(k, at.get(k) + shift); center.set(k, center.get(k) + shift); }
        changed = true;
      }
    }
  }

  const stacked = Math.max(0, place() - LANE_GAP);
  const depthSpan = (maxDepth + 1) * CL + maxDepth * levelGap;
  // Lanes sharing a track split it along the flow, each from just before its first depth, where a lane head
  // goes when the flow runs down.
  for (const track of tracks) {
    const first = new Map(track.map((l) => [l, Math.min(...[...l.cells].filter(([, ids]) => ids.length).map(([d]) => d))]));
    track.sort((a, c) => first.get(a) - first.get(c));
    const starts = track.map((l, i) => (i ? colStart(first.get(l)) - (vertical ? LANE_HEAD : LANE_PAD) : 0));
    track.forEach((l, i) => {
      const end = i + 1 < track.length ? starts[i + 1] - LANE_GAP / 2 : (vertical ? LANE_HEAD + LANE_PAD : LANE_PAD * 2) + depthSpan;
      if (vertical) Object.assign(l, { top: starts[i], height: end - starts[i] }); else Object.assign(l, { left: starts[i], width: end - starts[i] });
    });
  }
  for (const l of lanes) {
    l.total = b.tasks.filter((t) => (l.id ? t.group === l.id : !knownGroups.has(t.group))).length;
    l.done = b.tasks.filter((t) => t.state === "done" && (l.id ? t.group === l.id : !knownGroups.has(t.group))).length;
    l.empty = !tasks.some((t) => laneOfTask(t) === l) && !stubs.some((s) => s.group === l.id);
  }
  const width = vertical ? stacked : LANE_PAD * 2 + depthSpan;
  const height = vertical ? (lanes.length ? LANE_HEAD + depthSpan + LANE_PAD : 0) : stacked;
  const pos = new Map();
  for (const t of tasks) { const k = key(t.id); pos.set(k, P(colStart(depthOf.get(k)), center.get(k) - CA / 2)); }

  const line = (a, c) => [a, { x: a.x + (c.x - a.x) / 3, y: a.y + (c.y - a.y) / 3 }, { x: a.x + (c.x - a.x) * 2 / 3, y: a.y + (c.y - a.y) * 2 / 3 }, c];
  const edges = chains.map(({ from, to, via }) => {
    const first = via[0] || to, last = via[via.length - 1] || from;
    let prev = P(colStart(depthOf.get(from)) + CL, center.get(from) + outOff.get(from).get(first));
    const segs = [];
    for (const w of via) {
      const entry = P(colStart(depthOf.get(w)), center.get(w)), exit = P(colStart(depthOf.get(w)) + CL, center.get(w));
      segs.push(edgeCurve(prev, entry, vertical, 36), line(entry, exit));
      prev = exit;
    }
    segs.push(edgeCurve(prev, P(colStart(depthOf.get(to)), center.get(to) + inOff.get(to).get(last)), vertical, 36, ARROW));
    return { from, to, segs };
  });
  for (const k of implied) {
    const [from, to] = k.split(">");
    edges.push({ from, to, implied: true, segs: [edgeCurve(outPort(pos.get(from), vertical), inPort(pos.get(to), vertical), vertical, 36, ARROW)] });
  }
  const placed = stubs.map((s) => ({ ...s, ...P(colStart(depthOf.get(s.key)), center.get(s.key) - size.get(s.key) / 2) }));
  return { pos, lanes, width, height, depsOf, vertical, edges, stubs: placed, cross: crossings() };
}

const outPort = (p, vertical) => (vertical ? { x: p.x + CW / 2, y: p.y + CH } : { x: p.x + CW, y: p.y + CH / 2 });
const inPort = (p, vertical) => (vertical ? { x: p.x + CW / 2, y: p.y } : { x: p.x, y: p.y + CH / 2 });

// Cubic Bézier from a to b as [start, control, control, end].
function edgeCurve(a, b, vertical, bend, gap = 0) {
  if (vertical) {
    const d = Math.max(bend, Math.abs(b.y - a.y) * 0.5);
    return [a, { x: a.x, y: a.y + d }, { x: b.x, y: b.y - d }, { x: b.x, y: b.y - gap }];
  }
  const d = Math.max(bend, Math.abs(b.x - a.x) * 0.5);
  return [a, { x: a.x + d, y: a.y }, { x: b.x - d, y: b.y }, { x: b.x - gap, y: b.y }];
}

// SVG path of consecutive cubic segments.
const curvePath = (segs) => `M${segs[0][0].x},${segs[0][0].y}` + segs.map(([, c1, c2, q]) => ` C${c1.x},${c1.y} ${c2.x},${c2.y} ${q.x},${q.y}`).join("");
const edgePath = (...args) => curvePath([edgeCurve(...args)]);

function sampleCurve(segs) {
  const pts = [[segs[0][0].x, segs[0][0].y]];
  for (const [p, c1, c2, q] of segs) {
    const n = Math.min(200, Math.max(4, Math.ceil(Math.hypot(q.x - p.x, q.y - p.y) / 8)));
    for (let i = 1; i <= n; i++) {
      const t = i / n, u = 1 - t, a = u * u * u, b = 3 * u * u * t, c = 3 * u * t * t, d = t * t * t;
      pts.push([a * p.x + b * c1.x + c * c2.x + d * q.x, a * p.y + b * c1.y + c * c2.y + d * q.y]);
    }
  }
  return pts;
}

// Clutter of a layout's drawn arrows (implied ones are hidden): pairs that cross (arrows
// sharing a task do not count), arrows that run under other cards or stubs, where they disappear,
// arrows drawn as one straight line, bends (runs of curve that shift across the flow), the
// total arrow length, and the space the drawing takes as a multiple of the area of its cards
// and stubs.
function layoutMetrics(L) {
  const shift = ([p, , , q]) => Math.abs(L.vertical ? q.x - p.x : q.y - p.y) >= 0.5;
  const drawn = L.edges.filter((e) => !e.implied);
  const bends = drawn.reduce((n, e) => n + e.segs.filter((s, i) => shift(s) && !(i && shift(e.segs[i - 1]))).length, 0);
  const straight = drawn.filter((e) => !e.segs.some(shift)).length;
  const edges = L.edges.filter((e) => !e.implied).map((e) => {
    const pts = sampleCurve(e.segs), xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
    return { ...e, pts, box: [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)] };
  });
  let length = 0;
  const behind = [], boxes = [...[...L.pos].map(([k, p]) => [k, p, CH]), ...L.stubs.map((s) => [s.key, s, STUB])];
  for (const e of edges) {
    for (let i = 1; i < e.pts.length; i++) length += Math.hypot(e.pts[i][0] - e.pts[i - 1][0], e.pts[i][1] - e.pts[i - 1][1]);
    const cards = [];
    for (const [k, p, h] of boxes) {
      if (k === e.from || k === e.to) continue;
      if (e.pts.some(([x, y]) => x > p.x + 2 && x < p.x + CW - 2 && y > p.y + 2 && y < p.y + h - 2)) cards.push(k);
    }
    if (cards.length) behind.push({ from: e.from, to: e.to, cards });
  }
  const side = (p, q, r) => Math.sign((q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0]));
  const cross = (a, b, c, d) => side(a, b, c) * side(a, b, d) < 0 && side(c, d, a) * side(c, d, b) < 0;
  const crossings = [];
  for (let i = 0; i < edges.length; i++) {
    for (let j = i + 1; j < edges.length; j++) {
      const A = edges[i], B = edges[j];
      if ([A.from, A.to].some((k) => k === B.from || k === B.to)) continue;
      if (A.box[0] > B.box[2] || B.box[0] > A.box[2] || A.box[1] > B.box[3] || B.box[1] > A.box[3]) continue;
      let hit = false;
      for (let a = 1; a < A.pts.length && !hit; a++) for (let b = 1; b < B.pts.length && !hit; b++) hit = cross(A.pts[a - 1], A.pts[a], B.pts[b - 1], B.pts[b]);
      if (hit) crossings.push([`${A.from}>${A.to}`, `${B.from}>${B.to}`]);
    }
  }
  const area = L.pos.size * CW * CH + L.stubs.length * CW * STUB;
  const space = area ? Math.round((10 * L.width * L.height) / area) / 10 : 0;
  return { arrows: edges.length, crossings: crossings.length, behind: behind.length, straight, bends, length: Math.round(length), space, detail: { crossings, behind } };
}

// The view of layout L in room r (viewport coordinates) for when the whole graph only fits at a zoom below
// `readable`: the larger of `readable` and the zoom that fits the graph's short side, up to 100%, so a tall graph
// fits its width and scrolls. `tiers` are lists of task keys, the most pressing first. The view centers on the
// first tier with cards on the graph, along with each next tier while they all fit, and shows the start of a
// first tier too large for the room.
function readableView(r, L, tiers, readable) {
  const w = r.right - r.left, h = r.bottom - r.top;
  const k = clamp(Math.max(w / L.width, h / L.height), readable, 1);
  let box = null;
  for (const ids of tiers) {
    const ps = ids.map((id) => L.pos.get(id)).filter(Boolean);
    if (!ps.length) continue;
    const xs = ps.map((p) => p.x), ys = ps.map((p) => p.y);
    // Lane names sit above their cards.
    const next = {
      x0: Math.min(box ? box.x0 : Infinity, ...xs) - LANE_PAD, y0: Math.min(box ? box.y0 : Infinity, ...ys) - LANE_HEAD,
      x1: Math.max(box ? box.x1 : -Infinity, ...xs) + CW + LANE_PAD, y1: Math.max(box ? box.y1 : -Infinity, ...ys) + CH + LANE_PAD,
    };
    if (box && ((next.x1 - next.x0) * k > w || (next.y1 - next.y0) * k > h)) break;
    box = next;
  }
  if (!box) box = { x0: 0, y0: 0, x1: L.width, y1: L.height };
  // Along an axis the graph fits, it goes in the middle. Along one it overflows, the view starts where the graph
  // does if the focus fits in it from there, so lane names stay in sight, else the focus goes in the middle.
  const place = (start, room, size, a0, a1) => {
    if (size * k <= room) return start + (room - size * k) / 2;
    const from = a1 * k <= room ? 0 : (a1 - a0) * k <= room ? ((a0 + a1) * k - room) / 2 : a0 * k;
    return start - clamp(from, 0, size * k - room);
  };
  return { k, x: place(r.left, w, L.width, box.x0, box.x1), y: place(r.top, h, L.height, box.y0, box.y1) };
}

