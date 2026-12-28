// Graph view ---------------------------------------------------------------

const edgeFor = (hit) => document.querySelector(`#edge-layer path[data-from="${CSS.escape(hit.dataset.from)}"][data-to="${CSS.escape(hit.dataset.to)}"]`);

const cardEls = new Map();
let lastLayout = null;
// For tuning the layout from the browser console.
window.kanvasLayoutStats = () => lastLayout && layoutMetrics(lastLayout);

const agentMark = (by) => h("span", { class: "agent", style: `--a:${by === "human" ? "#64748b" : colorFor(by)}` }, by.slice(0, 1));

// What a screen reader says for a card: its ID and title, its state, and the agent or the tasks its foot names.
function cardLabel(t, vs, waits) {
  const q = openQuestion(t), w = vs === "doing" || vs === "review" ? worker(t) : null;
  const who = q ? q.by : vs === "blocked" ? `waiting on ${waits.join(", ")}` : w ? w.by : vs === "proposed" ? t.by : null;
  return compact(`${t.id} ${t.title}`, q ? "Waiting for you" : LABEL[vs], who || null).join(", ");
}

function cardFoot(t) {
  const vs = vstate(t), notes = t.notes.length, q = openQuestion(t), w = vs === "doing" || vs === "review" ? worker(t) : null;
  let left = null;
  if (q) {
    const by = q.by || "?", text = questionText(q);
    left = h("span", { class: "grow who", title: `${by} waits for your reply in its chat:\n${text}` }, agentMark(by), h("span", { class: "q" }, text.split("\n")[0]));
  } else if (vs === "blocked") {
    const waits = unmet(t);
    left = h("span", { class: "grow", title: `Waiting on ${waits.join(", ")}` }, icon("lock"), ` ${waits[0]}${waits.length > 1 ? ` +${waits.length - 1}` : ""}`);
  } else if (w) {
    left = h("span", { class: "grow who", title: w.text }, vs === "doing" && w.by !== "human" ? h("i", { class: "live" }) : null, agentMark(w.by), h("span", { class: "t" }, w.at ? `${w.by} · ${ago(w.at)}` : w.by));
  } else if (vs === "proposed" && t.by) {
    left = h("span", { class: "grow who", title: `Proposed by ${t.by}` }, agentMark(t.by), h("span", { class: "t" }, t.at ? `${t.by} · ${ago(t.at)}` : t.by));
  } else if (t.deps.length) {
    left = h("span", { class: "grow" }, icon("link"), ` ${t.deps.length - unmet(t).length}/${t.deps.length}`);
  } else {
    left = h("span", { class: "grow" });
  }
  return h("div", { class: "card-foot" }, left, agentsTag(t), notes ? h("span", { title: `${notes} note${notes > 1 ? "s" : ""}` }, icon("note"), ` ${notes}`) : null);
}

const isYoloTarget = (t) => yoloActive(t) && same(yoloVia(t), t.id);
// A task YOLO stops before shows it until someone starts it.
const isYoloStop = (t) => yoloStop(t) && t.state !== "doing";
const openBefore = (t) => [...upstreamOf(board, t.id)].map(get).filter((x) => x && x.state !== "done" && !same(x.id, t.id));
// The chain a task YOLO stops before sits in: the YOLO further along that would cover the task otherwise.
const yoloHolder = (t) => board.tasks.find((x) => !same(x.id, t.id) && (isYoloTarget(x) || yoloStop(x)) && upstreamOf(board, x.id).has(key(t.id))) || null;
const yoloEnd = (id) => (yoloStop(get(id) || {}) ? `YOLO before ${id}` : `YOLO up to ${id}`);

function yoloTag(t) {
  if (isYoloStop(t)) {
    return h("span", { class: "yolo-tag stop", title: openBefore(t).length ? "YOLO stops here: agents finish everything this task depends on without approval or review, then wait for you" : "YOLO stops here: agents start this task only when you say so" }, icon("stop"), "STOP");
  }
  if (t.yolo && t.state !== "done" && (!yoloActive(t) || isYoloTarget(t))) {
    return h("span", { class: "yolo-tag", title: yoloActive(t) ? "YOLO: agents finish everything this task depends on without approval or review, then this task, which comes to you for review" : "YOLO chain complete: this task waits for your review" }, icon("zap"), "YOLO");
  }
  const via = yoloVia(t);
  return via ? h("span", { class: "yolo-mark", title: t.state === "proposed" ? `In the ${yoloEnd(via)}: once you approve it, no review needed` : `Covered by ${yoloEnd(via)}: no approval or review needed` }, icon("zap")) : null;
}

function fillCard(el, t) {
  const vs = vstate(t), asking = !!openQuestion(t);
  el.className = `card s-${vs}${asking ? " asking" : ""}${same(ui.selected, t.id) ? " sel" : ""}${multi.has(key(t.id)) ? " multi-on" : ""}${isYoloTarget(t) ? " yolo" : isYoloStop(t) ? " yolo-stop" : ""}${["enter", "flash", "moving", "zap"].filter((c) => el.classList.contains(c)).map((c) => ` ${c}`).join("")}`;
  el.dataset.id = t.id;
  el.setAttribute("role", "option");
  el.setAttribute("aria-label", cardName(t));
  el.replaceChildren(...compact(
    h("div", { class: "card-head" }, h("span", { class: "cid" }, t.id), h("span", { class: "head-end" }, yoloTag(t), h("span", { class: "badge" }, asking ? "Waiting for you" : LABEL[vs]))),
    h("div", { class: "card-title", title: t.title }, t.title),
    cardFoot(t),
    store.readOnly ? null : h("div", { class: "handle in", title: "Drag onto another card: this card will depend on that one" }),
    store.readOnly ? null : h("div", { class: "handle out", title: "Drag onto another card: that card will depend on this one" }),
  ));
}

// A lane's stub says how many finished tasks it folds away, or shows, and flashes when one more folds into it.
function fillStub(el, s, lane) {
  const n = s.open ? s.ids.length : s.folded.length, more = n < s.ids.length ? " more" : "";
  if (!s.open && el.dataset.folded && +el.dataset.folded < n) { el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash"); }
  el.dataset.folded = s.open ? "" : n;
  el.dataset.group = s.group || "";
  el.classList.toggle("open", s.open);
  el.setAttribute("aria-label", `${n}${more} done task${n === 1 ? "" : "s"} in ${lane}, ${s.open ? "hide" : "show"} them`);
  el.replaceChildren(h("span", { class: "dot s-done" }), h("span", { class: "stub-n" }, `${n}${more} done`), h("span", { class: "stub-do" }, s.open ? "Hide" : "Show"));
}

// Opens or folds a lane's finished tasks. The stub stays where it is on screen.
function toggleFold(group) {
  const k = `done:${group || ""}`, stub = () => lastLayout.stubs.find((s) => s.key === k), was = stub();
  if (!unfolded.delete(group || "")) unfolded.add(group || "");
  render();
  const now = stub();
  if (was && now && ui.view === "graph") { view.x += (was.x - now.x) * view.k; view.y += (was.y - now.y) * view.k; applyView(false); }
}

// The layout only changes with what it reads, so selecting or annotating tasks reuses it.
let layoutKey = "";
const inPickedGroups = (t) => !ui.groups.size || ui.groups.has(laneId(t) || "");
// The graph leaves out finished tasks while they are hidden, and the groups the filter leaves out.
const graphTasks = () => board.tasks.filter((t) => !(prefs.hideDone && t.state === "done") && inPickedGroups(t));
// Lanes whose finished tasks the human opened, for this visit: group ids, "" for Ungrouped.
const unfolded = new Set();
const stubEls = new Map();
// The graph's cards, less the finished tasks folded into stubs. The selected task stays in sight, so links to it land.
const graphFold = () => foldDone(graphTasks(), board, unfolded, ui.selected);
function renderGraph() {
  const { tasks, stubs } = graphFold();
  const opts = { vertical: prefs.orient === "vertical", levelGap: prefs.levelGap, manual: prefs.arrange === "manual", emptyLanes: !prefs.hideDone && !ui.groups.size, stubs };
  // Lane counts include hidden finished tasks, so every task is part of the key.
  const k = JSON.stringify([opts, prefs.hideDone, [...ui.groups], board.groups.map((g) => [g.id, g.name]), board.tasks.map((t) => [t.id, t.group, t.deps, t.state])]);
  const L = k === layoutKey && lastLayout ? lastLayout : layout(tasks, board, opts);
  layoutKey = k;
  lastLayout = L;
  const world = $("#world");
  world.style.width = `${L.width}px`;
  world.style.height = `${L.height}px`;
  world.classList.toggle("vertical", L.vertical);
  world.classList.toggle("manual", opts.manual && !store.readOnly);
  $("#lanes").replaceChildren(...L.lanes.map((l) => h("div", {
    class: "lane", "data-group": l.id || "", style: `left:${l.left}px;top:${l.top}px;height:${l.height}px;width:${l.width}px`,
  },
  h("div", { class: "lane-head" },
    groupTag(l.color),
    h("span", { class: "lane-name", title: l.name }, l.name),
    l.id ? h("span", { class: "lane-prefix" }, l.id) : null,
    h("span", { class: "lane-count", title: "done / total" }, `${l.done}/${l.total}`),
    l.total ? h("span", { class: "lane-bar", title: `${l.done} of ${l.total} done` }, h("i", { style: `width:${(100 * l.done) / l.total}%` })) : null,
    h("button", { class: "edit-only", title: `New task in ${l.name}`, "aria-label": `New task in ${l.name}`, onclick: () => newTaskDialog(l.id) }, icon("plus"))),
  l.empty ? h("div", { class: "lane-empty" }, l.total ? "All done" : "No tasks yet") : null)));

  const svg = $("#edges");
  svg.setAttribute("width", L.width);
  svg.setAttribute("height", L.height);
  let paths = "", hits = "";
  // Implied dependencies are drawn only while one of their two tasks is selected.
  for (const e of L.edges) {
    const dep = IX.get(e.from), t = IX.get(e.to);
    const cls = dep.state === "done" ? "met" : "open";
    const m = yoloVia(dep) && (yoloVia(t) || isYoloStop(t)) ? "yolo" : dep.state === "doing" && !openQuestion(dep) ? "live" : cls;
    const imp = e.implied ? (same(ui.selected, dep.id) || same(ui.selected, t.id) ? " implied shown" : " implied") : "";
    const path = curvePath(e.segs);
    const ends = `data-from="${escHtml(dep.id)}" data-to="${escHtml(t.id)}"`;
    paths += `<path class="edge ${cls}${m === cls ? "" : ` ${m}`}${imp}" ${ends} data-m="${m}" marker-end="url(#m-${m})" d="${path}"/>`;
    hits += `<path class="${imp.trim()}" ${ends} d="${path}"/>`;
  }
  // Rebuilt arrows pick up the flow where the old ones were, instead of restarting it.
  $("#edge-layer").style.setProperty("--flow-phase", `${-(performance.now() % 3000)}ms`);
  $("#edge-layer").innerHTML = paths;
  $("#edge-hits").innerHTML = hits;
  const seen = new Set();
  for (const t of tasks) {
    const k = key(t.id);
    let el = cardEls.get(k);
    if (!el) {
      el = h("div", { class: fitted ? "card enter" : "card" });
      el.addEventListener("animationend", (e) => { if (e.target === el) { el.classList.remove("enter", "flash", "zap"); el.style.animationDelay = ""; } });
      cardEls.set(k, el);
      $("#cards").append(el);
    }
    fillCard(el, t);
    const p = L.pos.get(k);
    if (!el.classList.contains("moving")) el.style.transform = `translate(${p.x}px, ${p.y}px)`;
    seen.add(k);
  }
  for (const [k, el] of cardEls) if (!seen.has(k)) { el.remove(); cardEls.delete(k); }
  for (const s of L.stubs) {
    let el = stubEls.get(s.key);
    if (!el) {
      el = h("button", { type: "button", class: fitted ? "stub enter" : "stub", role: "option", "aria-selected": "false", tabindex: "-1", onclick: (e) => { if (!e.detail) toggleFold(s.group); } });
      el.addEventListener("animationend", () => el.classList.remove("enter", "flash"));
      stubEls.set(s.key, el);
      $("#cards").append(el);
    }
    fillStub(el, s, L.lanes.find((l) => l.id === s.group).name);
    el.style.transform = `translate(${s.x}px, ${s.y}px)`;
  }
  for (const [k, el] of stubEls) if (!L.stubs.some((s) => s.key === k)) { el.remove(); stubEls.delete(k); }

  const empty = $("#graph-empty"), shown = tasks.length || L.stubs.length;
  empty.hidden = !!shown;
  if (!shown) {
    const picked = board.tasks.some(inPickedGroups);
    empty.replaceChildren(h("div", {},
      h("h2", {}, !board.tasks.length ? "An empty board" : picked ? "Everything here is done" : "Nothing in these groups"),
      !board.tasks.length ? h("p", {}, "Add the first task, or ask your agent to interview you and plan the project.")
        : picked ? h("p", {}, "Finished tasks are hidden. Press H to show them.")
        : h("p", {}, "Pick other groups, or press Escape to show them all."),
      board.tasks.length || store.readOnly ? null : h("button", { class: "primary", onclick: () => newTaskDialog() }, icon("plus"), "New task")));
  }
  applyDim();
  applyFocus();
  shiftLane();
  if (!fitted && shown) { home(); fitted = true; if (ui.selected) reveal(ui.selected, false); }
}

function applyDim() {
  const filtering = ui.states.size || ui.search.trim();
  for (const t of board.tasks) {
    const el = cardEls.get(key(t.id));
    if (el) el.classList.toggle("dim", !!filtering && !matches(t));
  }
  for (const s of lastLayout ? lastLayout.stubs : []) stubEls.get(s.key)?.classList.toggle("dim", !!filtering && !s.ids.some((id) => matches(get(id))));
}

function lineage(id) {
  const up = new Set([key(id)]), down = new Set([key(id)]);
  const deps = lastLayout ? lastLayout.depsOf : new Map();
  const stack = [key(id)];
  while (stack.length) for (const d of deps.get(stack.pop()) || []) if (!up.has(d)) { up.add(d); stack.push(d); }
  const kids = new Map();
  for (const [k, ds] of deps) for (const d of ds) (kids.get(d) || kids.set(d, []).get(d)).push(k);
  stack.push(key(id));
  while (stack.length) for (const c of kids.get(stack.pop()) || []) if (!down.has(c)) { down.add(c); stack.push(c); }
  return { up, down };
}

function applyFocus() {
  const world = $("#world");
  const link = ui.link;
  // While picking or selecting several, every card stays as bright as its pick state, so hovering lights up nothing.
  const focus = link || picking || multi.size ? null : ui.hover || (ui.selected && cardEls.has(key(ui.selected)) ? ui.selected : null);
  world.classList.toggle("focusing", !!(link || focus));
  if (!link && !focus) {
    for (const el of cardEls.values()) el.classList.remove("related");
    for (const p of document.querySelectorAll("#edge-layer path")) { p.classList.remove("related"); markEdge(p); }
    return;
  }
  // A connection lights up just its two tasks and the arrow between them.
  const { up, down } = link ? { up: new Set([link.from, link.to]), down: new Set() } : lineage(focus);
  for (const [k, el] of cardEls) el.classList.toggle("related", up.has(k) || down.has(k));
  for (const p of document.querySelectorAll("#edge-layer path")) {
    const a = key(p.dataset.from), b = key(p.dataset.to);
    const on = (up.has(a) && up.has(b)) || (down.has(a) && down.has(b));
    p.classList.toggle("related", on);
    markEdge(p);
  }
}

// Arrowheads are markers, which do not follow the arrow's CSS, so a highlighted arrow swaps its head too.
function markEdge(p) {
  const on = p.dataset.m !== "yolo" && ["related", "hover", "menu-target"].some((c) => p.classList.contains(c));
  p.setAttribute("marker-end", `url(#m-${on ? "hl" : p.dataset.m})`);
}

function flash(ids) {
  for (const id of ids) {
    const el = shownCard(id);
    if (!el) continue;
    el.classList.remove("flash");
    void el.offsetWidth;
    el.classList.add("flash");
  }
}

function applyView(animate) {
  const world = $("#world");
  world.classList.toggle("animate", !!animate);
  world.style.transform = `translate(${view.x}px, ${view.y}px) scale(${view.k})`;
  $("#zoom-pct").textContent = `${Math.round(view.k * 100)}%`;
  if (animate) setTimeout(() => world.classList.remove("animate"), 350);
}

// Room for the graph on screen, with a margin, in viewport coordinates: the viewport less a task panel lying
// over its left side. The zoom bar floats over the bottom right corner and stays visible with a mouse too,
// faint until used, so `bar` is the corner the graph keeps clear of and `above` the room above it.
function fitRoom() {
  const vp = $("#viewport").getBoundingClientRect(), panel = $("#panel"), zb = $(".zoombar").getBoundingClientRect();
  const left = !panel.hidden && getComputedStyle(panel).position === "absolute" ? Math.max(0, panel.getBoundingClientRect().right - vp.left) : 0;
  const room = { left: left + 24, top: 24, right: vp.width - 24, bottom: vp.height - 24 };
  const bar = zb.width ? { left: zb.left - vp.left - 10, top: zb.top - vp.top - 10 } : null;
  return { room, bar, above: bar ? { ...room, bottom: Math.min(room.bottom, bar.top) } : room };
}

// The zoom, up to maxZoom, at which a W by H graph fits room r, and its place in the middle of r.
// `fits` is that zoom before the smallest zoom.
function fitIn(r, W, H, maxZoom) {
  const fits = Math.min((r.right - r.left) / W, (r.bottom - r.top) / H, maxZoom), k = clamp(fits, MIN_ZOOM, maxZoom);
  return { fits, k, x: r.left + Math.max(0, (r.right - r.left - W * k) / 2), y: r.top + Math.max(0, (r.bottom - r.top - H * k) / 2) };
}

// The graph goes in the middle of the room if it clears the zoom bar there, else above the bar or left of it,
// whichever shows it larger.
function fitView(maxZoom) {
  const W = lastLayout.width || 1, H = lastLayout.height || 1, { room, bar, above } = fitRoom();
  let v = fitIn(room, W, H, maxZoom);
  if (bar && v.x + W * v.k > bar.left && v.y + H * v.k > bar.top) {
    const up = fitIn(above, W, H, maxZoom), left = fitIn({ ...room, right: Math.min(room.right, bar.left) }, W, H, maxZoom);
    v = left.fits > up.fits ? left : up;
  }
  return v;
}

function fit(animate = true, maxZoom = 1) {
  stopGlide();
  if (!lastLayout) return;
  const v = fitView(maxZoom);
  Object.assign(view, { k: v.k, x: v.x, y: v.y });
  applyView(animate);
}

// The view the graph opens at: all of it while its cards stay readable, else readable cards on the work that
// waits for someone. Fit (F) is the overview.
function home() {
  stopGlide();
  if (!lastLayout) return;
  if (fitView(1).fits >= READABLE_ZOOM) return fit(false);
  const keys = (pred) => graphTasks().filter(pred).map((t) => key(t.id));
  Object.assign(view, readableView(fitRoom().room, lastLayout, [
    ui.selected ? [key(ui.selected)] : [],
    keys((t) => vstate(t) === "review" || !!openQuestion(t)),
    keys((t) => vstate(t) === "doing"),
    keys((t) => vstate(t) === "proposed"),
    keys((t) => t.state !== "done"),
  ], READABLE_ZOOM));
  applyView(false);
}

// Picks the spacing at which the whole graph shows largest, then zooms to it. Of the spacings that
// show it equally large, the widest wins, so arrows get the most room.
function fillScreen() {
  const { tasks, stubs } = graphFold();
  if (!tasks.length && !stubs.length) return fit(true);
  const opts = { vertical: prefs.orient === "vertical", manual: prefs.arrange === "manual", emptyLanes: !prefs.hideDone && !ui.groups.size, stubs };
  // Size grows in step with the spacing, so two layouts tell it for every spacing.
  const a = layout(tasks, board, { ...opts, levelGap: LEVEL_GAP.min }), b = layout(tasks, board, { ...opts, levelGap: LEVEL_GAP.max });
  // Spacings are compared in the room above the zoom bar, where the graph can take the whole width. With the
  // full height, a graph narrow enough to pass beside the bar would win by the bar's height and squeeze the arrows.
  const { above } = fitRoom(), span = LEVEL_GAP.max - LEVEL_GAP.min;
  // Across the flow the spacing changes nothing, so a graph too broad for the screen even at the smallest zoom
  // counts as just fitting there, and the spacing stretches it along the flow only as far as the screen goes.
  const broadest = (opts.vertical ? above.right - above.left : above.bottom - above.top) / MIN_ZOOM;
  const zoomAtGap = (gap) => {
    const f = (gap - LEVEL_GAP.min) / span;
    const W = a.width + (b.width - a.width) * f, H = a.height + (b.height - a.height) * f;
    return fitIn(above, opts.vertical ? Math.min(W, broadest) : W, opts.vertical ? H : Math.min(H, broadest), MAX_ZOOM).fits;
  };
  let best = LEVEL_GAP.min, bestK = zoomAtGap(best);
  for (let gap = LEVEL_GAP.min + 10; gap <= LEVEL_GAP.max; gap += 10) {
    const k = zoomAtGap(gap);
    if (k >= bestK * 0.995) { best = gap; bestK = Math.max(k, bestK); }
  }
  glideTo(best);
}

// Moves to another spacing and the zoom that fills the screen with it, both at once: every frame lays the
// graph out at a spacing in between, and the view keeps the same part of it in the middle.
let glide = null;
function glideTo(gap) {
  stopGlide();
  const from = { x: view.x, y: view.y, k: view.k }, gap0 = prefs.levelGap, size0 = { W: lastLayout.width, H: lastLayout.height };
  prefs.levelGap = gap;
  renderGraph();
  fit(false, MAX_ZOOM);
  const to = { x: view.x, y: view.y, k: view.k }, size1 = { W: lastLayout.width, H: lastLayout.height };
  const { room } = fitRoom(), cx = (room.left + room.right) / 2, cy = (room.top + room.bottom) / 2;
  // Where the middle of the room falls, as a share of the graph's size.
  const u0 = (cx - from.x) / (from.k * size0.W), v0 = (cy - from.y) / (from.k * size0.H);
  const u1 = (cx - to.x) / (to.k * size1.W), v1 = (cy - to.y) / (to.k * size1.H);
  const done = () => { stopGlide(); prefs.levelGap = gap; $("#spread").value = gap; savePrefs(); renderGraph(); Object.assign(view, to); applyView(false); };
  if (matchMedia("(prefers-reduced-motion: reduce)").matches || gap === gap0) return done();
  const start = performance.now(), ms = 450;
  const frame = (now) => {
    const p = Math.min(1, (now - start) / ms), e = p < 0.5 ? 4 * p * p * p : 1 - (-2 * p + 2) ** 3 / 2;
    if (p >= 1) return done();
    prefs.levelGap = gap0 + (gap - gap0) * e;
    $("#spread").value = prefs.levelGap;
    renderGraph();
    const k = from.k * (to.k / from.k) ** e, W = lastLayout.width, H = lastLayout.height;
    Object.assign(view, { k, x: cx - (u0 + (u1 - u0) * e) * k * W, y: cy - (v0 + (v1 - v0) * e) * k * H });
    applyView(false);
    glide.raf = requestAnimationFrame(frame);
  };
  prefs.levelGap = gap0;
  renderGraph();
  Object.assign(view, from);
  // Hidden tabs get no animation frames, so the end is also on a timer.
  glide = { raf: requestAnimationFrame(frame), timer: setTimeout(done, ms + 200) };
}
// Stopping halfway keeps the spacing reached so far.
function stopGlide() {
  if (!glide) return;
  cancelAnimationFrame(glide.raf);
  clearTimeout(glide.timer);
  glide = null;
  prefs.levelGap = clamp(Math.round(prefs.levelGap / 10) * 10, LEVEL_GAP.min, LEVEL_GAP.max);
  $("#spread").value = prefs.levelGap;
  savePrefs();
}

function zoomAt(factor, cx, cy) {
  stopGlide();
  const k = clamp(view.k * factor, MIN_ZOOM, MAX_ZOOM);
  const wx = (cx - view.x) / view.k, wy = (cy - view.y) / view.k;
  view.k = k;
  view.x = cx - wx * k;
  view.y = cy - wy * k;
  applyView(false);
}

function reveal(id, animate = true) {
  const p = lastLayout && lastLayout.pos.get(key(id));
  if (!p || ui.view !== "graph") return;
  const vp = $("#viewport").getBoundingClientRect(), panel = $("#panel");
  const left = !panel.hidden && getComputedStyle(panel).position === "absolute" ? panel.offsetWidth : 0;
  const sx = view.x + p.x * view.k, sy = view.y + p.y * view.k;
  if (sx > left + 20 && sy > 20 && sx + CW * view.k < vp.width - 20 && sy + CH * view.k < vp.height - 20) return;
  view.x = (left + vp.width) / 2 - (p.x + CW / 2) * view.k;
  view.y = vp.height / 2 - (p.y + CH / 2) * view.k;
  applyView(animate);
}

// Arrow keys select the nearest card on screen that lies wholly past the selected one in that
// direction; sideways distance counts double. With nothing selected they start from the card
// nearest the middle of the view.
function moveSelection(arrow) {
  const graph = ui.view === "graph";
  const cards = (graph ? [...cardEls.values(), ...stubEls.values()].filter((el) => !el.classList.contains("dim")) : [...document.querySelectorAll("#kanban .kcard")])
    .map((el) => { const r = el.getBoundingClientRect(); return { id: el.dataset.id, el, r, x: r.left + r.width / 2, y: r.top + r.height / 2 }; });
  const nearest = (list, cost) => list.reduce((best, c) => (best && cost(best) <= cost(c) ? best : c), null);
  const from = ui.selected || (document.activeElement?.matches(".card, .kcard") ? document.activeElement.dataset.id : null);
  // A stub takes the focus without the selection.
  const cur = cards.find((c) => c.el === document.activeElement && !c.id) || cards.find((c) => c.id && same(c.id, from));
  let next;
  if (!cur) {
    const r = $(graph ? "#viewport" : "#kanban").getBoundingClientRect(), mx = r.left + r.width / 2, my = r.top + r.height / 2;
    next = nearest(cards, (c) => Math.hypot(c.x - mx, c.y - my));
  } else {
    const past = {
      ArrowLeft: (c) => c.r.right <= cur.r.left + 2, ArrowRight: (c) => c.r.left >= cur.r.right - 2,
      ArrowUp: (c) => c.r.bottom <= cur.r.top + 2, ArrowDown: (c) => c.r.top >= cur.r.bottom - 2,
    }[arrow];
    const flat = arrow === "ArrowLeft" || arrow === "ArrowRight";
    next = nearest(cards.filter((c) => c !== cur && past(c)), (c) => (flat ? Math.abs(c.x - cur.x) + 2 * Math.abs(c.y - cur.y) : Math.abs(c.y - cur.y) + 2 * Math.abs(c.x - cur.x)));
  }
  if (!next) return;
  if (!next.id) return focusCard(next.el);
  select(next.id);
  const el = shownCard(next.id);
  if (!el) return;
  if (!graph) el.scrollIntoView({ block: "nearest", inline: "nearest" });
  focusCard(el);
}

// One card of the view on screen is in the Tab order, the selected one or else the first, and the arrow keys move the
// focus on from it.
function rove() {
  const cards = ui.view === "graph" ? [...cardEls.values()] : [...document.querySelectorAll("#kanban .kcard")];
  const stubs = ui.view === "graph" ? [...stubEls.values()] : [];
  const stop = cards.find((el) => same(el.dataset.id, ui.selected)) || cards.find((el) => !el.classList.contains("dim")) || cards[0] || stubs[0];
  for (const el of cards) {
    el.tabIndex = el === stop ? 0 : -1;
    el.setAttribute("aria-selected", String(multi.size ? multi.has(key(el.dataset.id)) : same(el.dataset.id, ui.selected)));
  }
  for (const el of stubs) el.tabIndex = el === stop ? 0 : -1;
  for (const list of document.querySelectorAll("#cards, #kanban [role=listbox]")) list.setAttribute("aria-multiselectable", String(multi.size > 0));
}

const shownCard = (id) => (id == null || ui.view === "agents" ? null : ui.view === "graph" ? cardEls.get(key(id)) : document.querySelector(`#kanban .kcard[data-id="${CSS.escape(id)}"]`));

// Focus that the page moves itself, which leaves the selection as it is.
let quietFocus = false;
function focusCard(el) {
  quietFocus = true;
  el.focus({ preventScroll: true });
  quietFocus = false;
}

// Where a card dragged across the flow to `across` lands: a lane, and the cards of that lane in
// its own depth it goes between. `line` is the across position of the drop marker; `col` is the
// depth's position along the flow.
function dropTarget(id, across) {
  const L = lastLayout, v = L.vertical, task = get(id);
  if (!task || !L.pos.has(key(id)) || !L.lanes.length) return null;
  const at = (t) => L.pos.get(key(t.id)), along = (p) => (v ? p.y : p.x), side = (p) => (v ? p.x : p.y), CA = v ? CW : CH;
  const col = along(at(task));
  // Lanes that share a track split it along the flow, so one lane of each track holds the card's depth.
  const lanes = L.lanes.filter((l) => (v ? l.top <= col && col < l.top + l.height : l.left <= col && col < l.left + l.width))
    .sort((a, c) => (v ? a.left - c.left : a.top - c.top));
  const lane = lanes.find((l) => across < (v ? l.left + l.width : l.top + l.height) + LANE_GAP / 2) || lanes[lanes.length - 1];
  const peers = board.tasks.filter((t) => !same(t.id, id) && L.pos.has(key(t.id)) && laneId(t) === lane.id && along(at(t)) === col)
    .sort((a, c) => side(at(a)) - side(at(c)));
  const i = peers.findIndex((t) => side(at(t)) + CA / 2 > across);
  const before = i >= 0 ? peers[i] : null, after = !before && peers.length ? peers[peers.length - 1] : null;
  // A lane's stub leads its cell.
  const stub = L.stubs.find((s) => s.group === lane.id && along(s) === col);
  const line = before ? (i ? (side(at(peers[i - 1])) + CA + side(at(before))) / 2 : side(at(before)) - GAP_Y / 2)
    : after ? side(at(after)) + CA + GAP_Y / 2
    : stub ? side(stub) + (v ? CW : STUB) + GAP_Y / 2
    : (v ? lane.left + LANE_PAD : lane.top + LANE_HEAD) + CA / 2;
  return { group: lane.id === laneId(task) ? task.group : lane.id, before: before && before.id, after: after && after.id, col, line };
}

// A swimlane being dragged by its header: its group and how far it has moved across the flow.
let movingLane = null;

function shiftLane() {
  if (!movingLane || !lastLayout) return;
  const v = lastLayout.vertical, { id, shift } = movingLane;
  const el = [...document.querySelectorAll("#lanes .lane")].find((x) => x.dataset.group === id);
  if (el) { el.classList.add("moving"); el.style.transform = v ? `translate(${shift}px, 0)` : `translate(0, ${shift}px)`; }
  for (const t of board.tasks) {
    const c = cardEls.get(key(t.id)), p = lastLayout.pos.get(key(t.id));
    if (c && p && laneId(t) === id) c.style.transform = `translate(${p.x + (v ? shift : 0)}px, ${p.y + (v ? 0 : shift)}px)`;
  }
  const s = lastLayout.stubs.find((x) => x.group === id), stub = s && stubEls.get(s.key);
  if (stub) stub.style.transform = `translate(${s.x + (v ? shift : 0)}px, ${s.y + (v ? 0 : shift)}px)`;
}

// The group a dragged swimlane centered at `across` lands before (null: last), and where the
// marker between lanes goes.
function laneDropTarget(id, across) {
  const L = lastLayout, v = L.vertical;
  const start = (l) => (v ? l.left : l.top), end = (l) => start(l) + (v ? l.width : l.height);
  const from = (l) => (v ? l.top : l.left), to = (l) => from(l) + (v ? l.height : l.width), lane = L.lanes.find((l) => l.id === id);
  // In group order, each lane takes the first track with room for it, so the drop places this lane only among the
  // lanes beside it across the flow. Dropped back between the same two, the group stays where it is.
  const others = L.lanes.filter((l) => l.id && l.id !== id && (!lane || (from(l) < to(lane) && from(lane) < to(l))))
    .sort((a, c) => start(a) - start(c));
  const before = others.find((l) => (start(l) + end(l)) / 2 > across) || null;
  const last = others[others.length - 1], line = before ? start(before) - LANE_GAP / 2 : last ? end(last) + LANE_GAP / 2 : 0;
  const ids = board.groups.map((g) => g.id);
  if (lane && (before ? others.indexOf(before) : others.length) === others.filter((l) => start(l) < start(lane)).length) return { before: ids[ids.indexOf(id) + 1] || null, line };
  return { before: before && before.id, line };
}

// A finger held still on the graph opens the menu of what is under it. `at` is when it last did.
const longPress = { at: 0, cancel: () => {} };
const LONG_PRESS_MS = 500;

function setupGraphInput() {
  const vp = $("#viewport"), world = $("#world");
  let drag = null, pressTimer = 0;
  const touches = new Map(); // fingers on the graph: pointer id -> { clientX, clientY }
  const toWorld = (e) => {
    const r = vp.getBoundingClientRect();
    return { x: (e.clientX - r.left - view.x) / view.k, y: (e.clientY - r.top - view.y) / view.k };
  };
  const at = (e) => ({ clientX: e.clientX, clientY: e.clientY });
  // Two fingers: the distance between them sets the zoom, and the graph point under their midpoint stays under it.
  const pinch = () => {
    const [a, b] = touches.values(), r = vp.getBoundingClientRect();
    return { d: Math.max(1, Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY)), x: (a.clientX + b.clientX) / 2 - r.left, y: (a.clientY + b.clientY) / 2 - r.top };
  };
  longPress.cancel = () => {
    clearTimeout(pressTimer);
    if (drag && drag.mode === "pan" && !drag.moved) drag = null;
  };
  // The graph moves by its transform only. Focusing a card out of view would scroll the viewport under it.
  vp.addEventListener("scroll", () => { vp.scrollLeft = vp.scrollTop = 0; });
  vp.addEventListener("pointerdown", (e) => {
    // A stub pans and pinches like a card, and opens when tapped; a key press clicks it.
    if (e.button !== 0 || e.target.closest("button:not(.stub)")) return;
    if (e.pointerType === "touch") {
      touches.set(e.pointerId, at(e));
      try { vp.setPointerCapture(e.pointerId); } catch (err) { /* pointer already gone */ }
      e.preventDefault();
      if (touches.size > 2) return;
      if (touches.size === 2) {
        clearTimeout(pressTimer);
        if (drag) end({ type: "pointercancel" });
        stopGlide();
        const p = pinch();
        drag = { mode: "pinch", ...p, k: view.k, vx: view.x, vy: view.y };
        return;
      }
      clearTimeout(pressTimer);
      if (!picking) {
        const x = e.clientX, y = e.clientY, el = e.target;
        pressTimer = setTimeout(() => {
          if (!drag || drag.mode !== "pan" || drag.moved || touches.size !== 1) return;
          drag = null;
          longPress.at = Date.now();
          closeMenu();
          if (contextMenuAt(el, x, y) && navigator.vibrate) navigator.vibrate(10);
        }, LONG_PRESS_MS);
      }
    }
    const handle = !picking && e.target.closest(".handle");
    if (handle) {
      const from = handle.parentElement.dataset.id, p = lastLayout.pos.get(key(from)), incoming = handle.classList.contains("in");
      const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
      path.setAttribute("class", "edge temp");
      $("#edge-layer").append(path);
      const start = incoming ? inPort(p, lastLayout.vertical) : outPort(p, lastLayout.vertical);
      drag = { mode: "connect", from, incoming, path, start, target: null };
      world.classList.add("connecting");
    } else {
      drag = { mode: "pan", sx: e.clientX, sy: e.clientY, vx: view.x, vy: view.y, moved: false, card: e.target.closest(".card"), stub: e.target.closest(".stub"), edge: e.target.closest("#edge-hits path"), head: e.target.closest(".lane-head") };
    }
    try { vp.setPointerCapture(e.pointerId); } catch (err) { /* pointer already gone */ }
    e.preventDefault();
  });
  vp.addEventListener("pointermove", (e) => {
    if (e.pointerType === "touch" && touches.has(e.pointerId)) touches.set(e.pointerId, at(e));
    if (!drag) return;
    if (drag.mode === "pinch") {
      if (touches.size < 2) return;
      const p = pinch(), k = clamp(drag.k * p.d / drag.d, MIN_ZOOM, MAX_ZOOM);
      const wx = (drag.x - drag.vx) / drag.k, wy = (drag.y - drag.vy) / drag.k;
      Object.assign(view, { k, x: p.x - wx * k, y: p.y - wy * k });
      applyView(false);
      return;
    }
    if (drag.mode === "pan") {
      const dx = e.clientX - drag.sx, dy = e.clientY - drag.sy;
      // A finger wobbles while it taps, so it moves further before the tap becomes a pan.
      if (!drag.moved && Math.hypot(dx, dy) < (e.pointerType === "touch" ? 10 : 4)) return;
      clearTimeout(pressTimer);
      const arranging = !drag.moved && prefs.arrange === "manual" && !store.readOnly && !picking;
      const start = toWorld({ clientX: drag.sx, clientY: drag.sy });
      if (arranging && drag.card) {
        const id = drag.card.dataset.id;
        drag = { mode: "move", id, el: drag.card, p: lastLayout.pos.get(key(id)), start, target: null };
        drag.el.classList.add("moving");
        world.classList.add("dragging");
        return;
      }
      const lane = arranging && drag.head && drag.head.closest(".lane");
      if (lane && lane.dataset.group) {
        drag = { mode: "lane", id: lane.dataset.group, start, target: null };
        world.classList.add("dragging");
        return;
      }
      drag.moved = true;
      vp.classList.add("panning");
      view.x = drag.vx + dx;
      view.y = drag.vy + dy;
      applyView(false);
    } else if (drag.mode === "move") {
      const w = toWorld(e), v = lastLayout.vertical;
      const q = v ? { x: drag.p.x + w.x - drag.start.x, y: drag.p.y } : { x: drag.p.x, y: drag.p.y + w.y - drag.start.y };
      drag.el.style.transform = `translate(${q.x}px, ${q.y}px)`;
      drag.target = dropTarget(drag.id, v ? q.x + CW / 2 : q.y + CH / 2);
      const line = $("#drop-line"), t = drag.target;
      line.hidden = !t;
      if (t) Object.assign(line.style, v
        ? { transform: `translate(${t.line - 1.5}px, ${t.col + 10}px)`, width: "3px", height: `${CH - 20}px` }
        : { transform: `translate(${t.col + 10}px, ${t.line - 1.5}px)`, width: `${CW - 20}px`, height: "3px" });
    } else if (drag.mode === "lane") {
      const w = toWorld(e), L = lastLayout, v = L.vertical, l = L.lanes.find((x) => x.id === drag.id);
      if (!l) return;
      movingLane = { id: drag.id, shift: v ? w.x - drag.start.x : w.y - drag.start.y };
      shiftLane();
      drag.target = laneDropTarget(drag.id, (v ? l.left + l.width / 2 : l.top + l.height / 2) + movingLane.shift);
      const line = $("#drop-line");
      line.hidden = false;
      Object.assign(line.style, v
        ? { transform: `translate(${drag.target.line - 1.5}px, ${l.top}px)`, width: "3px", height: `${l.height}px` }
        : { transform: `translate(${l.left}px, ${drag.target.line - 1.5}px)`, width: `${l.width}px`, height: "3px" });
    } else {
      const w = toWorld(e);
      drag.path.setAttribute("d", drag.incoming ? edgePath(w, drag.start, lastLayout.vertical, 30) : edgePath(drag.start, w, lastLayout.vertical, 30));
      const over = document.elementFromPoint(e.clientX, e.clientY);
      const card = over && over.closest(".card");
      const target = card && !same(card.dataset.id, drag.from) ? card : null;
      if (drag.target !== target) {
        if (drag.target) drag.target.classList.remove("drop-target");
        if (target) target.classList.add("drop-target");
        drag.target = target;
      }
    }
  });
  const end = (e) => {
    if (!drag) return;
    const d = drag;
    drag = null;
    vp.classList.remove("panning");
    if (d.mode === "lane") {
      movingLane = null;
      world.classList.remove("dragging");
      $("#drop-line").hidden = true;
      const before = d.target && d.target.before, ids = board.groups.map((g) => g.id);
      const draft = clone(board);
      if (e.type === "pointerup" && d.target) ops.placeGroup(d.id, before)(draft);
      if (sameJson(draft.groups.map((g) => g.id), ids)) return renderGraph();
      commit(ops.placeGroup(d.id, before)).then((ok) => { if (!ok) renderGraph(); });
    } else if (d.mode === "move") {
      d.el.classList.remove("moving");
      world.classList.remove("dragging");
      $("#drop-line").hidden = true;
      const t = d.target, task = get(d.id);
      if (e.type !== "pointerup" || !t || !task) return renderGraph();
      const draft = clone(board);
      ops.move(d.id, t.group, t.before, t.after)(draft);
      if (sameJson(draft.tasks.map((x) => [x.id, x.group]), board.tasks.map((x) => [x.id, x.group]))) return renderGraph();
      const regrouped = t.group !== task.group;
      commit(ops.move(d.id, t.group, t.before, t.after)).then((ok) => {
        if (ok && regrouped) toast(`${d.id} moved to ${t.group ? (board.groups.find((g) => g.id === t.group) || { name: t.group }).name : "Ungrouped"}`);
        if (!ok) renderGraph();
      });
    } else if (d.mode === "connect") {
      d.path.remove();
      world.classList.remove("connecting");
      if (d.target) {
        d.target.classList.remove("drop-target");
        const [task, dep] = d.incoming ? [d.from, d.target.dataset.id] : [d.target.dataset.id, d.from];
        if (e.type === "pointerup") undoable(ops.addDep(task, dep), `${task} now depends on ${dep}`);
      }
    } else if (!d.moved && e.type === "pointerup") {
      const stub = d.stub && lastLayout.stubs.find((s) => stubEls.get(s.key) === d.stub);
      if (stub) toggleFold(stub.group);
      else if (picking) { if (d.card) pickToggle(d.card.dataset.id); }      else if (d.edge && !d.card) showEdgeMenu(d.edge, e.clientX, e.clientY);
      else if (d.card && multiClick(e)) toggleMulti(d.card.dataset.id);
      else if (d.card || !multi.size) select(d.card ? d.card.dataset.id : null);
    }
  };
  const up = (e) => {
    if (e.pointerType === "touch") {
      if (!touches.delete(e.pointerId)) return;
      clearTimeout(pressTimer);
      if (drag && drag.mode === "pinch") {
        const [rest] = touches.values();
        drag = rest ? { mode: "pan", sx: rest.clientX, sy: rest.clientY, vx: view.x, vy: view.y, moved: true } : null;
        return;
      }
      if (touches.size) return;
    }
    end(e);
  };
  vp.addEventListener("pointerup", up);
  vp.addEventListener("pointercancel", up);
  // A finger "hovers" from the moment it touches, which would light up arrows before the tap or long press decides anything.
  $("#edge-hits").addEventListener("pointerover", (e) => { if (e.pointerType !== "touch" && !drag && !menuEl && !picking && e.target.dataset.from) { const p = edgeFor(e.target); if (p) { p.classList.add("hover"); markEdge(p); } } });
  $("#edge-hits").addEventListener("pointerout", (e) => { if (e.target.dataset.from) { const p = edgeFor(e.target); if (p) { p.classList.remove("hover"); markEdge(p); } } });
  vp.addEventListener("wheel", (e) => {
    e.preventDefault();
    const r = vp.getBoundingClientRect();
    if (e.ctrlKey || e.metaKey) zoomAt(Math.exp(-e.deltaY * 0.0022), e.clientX - r.left, e.clientY - r.top);
    else {
      view.x -= e.shiftKey && !e.deltaX ? e.deltaY : e.deltaX;
      view.y -= e.shiftKey && !e.deltaX ? 0 : e.deltaY;
      applyView(false);
    }
  }, { passive: false });
  $("#cards").addEventListener("pointerover", (e) => {
    if (e.pointerType === "touch") return;
    const card = e.target.closest(".card");
    const id = card ? card.dataset.id : null;
    if (id !== ui.hover && !drag && !picking) { ui.hover = id; applyFocus(); }
  });
  $("#cards").addEventListener("pointerleave", () => { if (ui.hover) { ui.hover = null; applyFocus(); } });
  $("#zoom-in").onclick = () => { const r = vp.getBoundingClientRect(); zoomAt(1.2, r.width / 2, r.height / 2); };
  $("#zoom-out").onclick = () => { const r = vp.getBoundingClientRect(); zoomAt(1 / 1.2, r.width / 2, r.height / 2); };
  $("#zoom-fit").onclick = () => fit(true);
  $("#zoom-fill").onclick = fillScreen;
  $("#zoom-pct").onclick = () => { const r = vp.getBoundingClientRect(); zoomAt(1 / view.k, r.width / 2, r.height / 2); };
}

