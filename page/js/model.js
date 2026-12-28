// ---------------------------------------------------------------------------
// Board model (mirrors kanvas.py)
// ---------------------------------------------------------------------------

function normalize(b) {
  if (!isObj(b)) throw new Error("the board must be a JSON object");
  b.title = String(b.title || "");
  b.groups = Array.isArray(b.groups) ? b.groups.filter(isObj) : [];
  b.tasks = Array.isArray(b.tasks) ? b.tasks.filter(isObj) : [];
  for (const g of b.groups) { g.id = String(g.id || ""); g.name = String(g.name || g.id); }
  for (const t of b.tasks) {
    t.id = String(t.id || "");
    t.title = String(t.title || "");
    t.state = t.state || "todo";
    t.group = t.group || null;
    t.desc = String(t.desc || "");
    t.deps = Array.isArray(t.deps) ? t.deps.map(String) : [];
    for (const flag of ["yolo", "yolo_before"]) if (t[flag]) t[flag] = true; else delete t[flag];
    t.notes = Array.isArray(t.notes) ? t.notes.filter(isObj) : [];
  }
  return b;
}

// Defines the key as an own property, so keys such as "__proto__" are kept like any other.
const put = (obj, k, v) => Object.defineProperty(obj, k, { value: v, enumerable: true, writable: true, configurable: true });

function ordered(obj, keys, keep) {
  const out = {};
  for (const k of keys) {
    const v = obj[k];
    if (keep.includes(k) || !(v == null || v === "" || (Array.isArray(v) && !v.length))) out[k] = v == null ? "" : v;
  }
  for (const k of Object.keys(obj)) if (!keys.includes(k)) put(out, k, obj[k]);
  return out;
}

function canonical(b) {
  const out = { kanvas: 1, title: b.title || "" };
  out.groups = b.groups.map((g) => ordered(g, ["id", "name"], ["id", "name"]));
  out.tasks = b.tasks.map((t) => {
    const o = ordered(t, ["id", "title", "state", "group", "deps", "yolo", "at", "by", "desc", "notes", "started", "yolo_before"], ["id", "title", "state"]);
    if (o.notes) o.notes = o.notes.map((n) => ordered(n, ["at", "by", "edited", "text"], ["at", "by", "text"]));
    return o;
  });
  for (const k of Object.keys(b)) if (!Object.prototype.hasOwnProperty.call(out, k)) put(out, k, b[k]);
  return out;
}

// Same formatting as kanvas.py dumps(): short string arrays stay on one line.
const STR_ARRAY = /\[\n\s*("(?:[^"\\\n]|\\.)*"(?:,\n\s*"(?:[^"\\\n]|\\.)*")*)\n\s*\]/g;
function serialize(b) {
  return JSON.stringify(canonical(b), null, 2).replace(STR_ARRAY, (_, items) => "[" + items.replace(/,\n\s*/g, ", ") + "]") + "\n";
}

const indexOf = (b) => new Map(b.tasks.map((t) => [key(t.id), t]));
const unmetIn = (ix, t) => t.deps.filter((d) => { const x = ix.get(key(d)); return !x || x.state !== "done"; });
const vstateIn = (ix, t) => (t.state === "todo" && unmetIn(ix, t).length ? "blocked" : t.state);

// The task and everything it transitively depends on, as upper-case keys.
function upstreamOf(b, id) {
  const ix = indexOf(b), seen = new Set(), stack = [key(id)];
  while (stack.length) {
    const k = stack.pop();
    if (seen.has(k)) continue;
    seen.add(k);
    const t = ix.get(k);
    if (t) stack.push(...t.deps.map(key));
  }
  return seen;
}

// A YOLO mark counts until its task goes to review (mirrors yolo_active in kanvas.py).
const yoloActive = (t) => !!t.yolo && t.state !== "review" && t.state !== "done";
// So does a task YOLO stops before, whose chain agents finish up to it (mirrors yolo_stop in kanvas.py).
const yoloStop = (t) => !!t.yolo_before && t.state !== "review" && t.state !== "done";

// Task key -> ID of the YOLO task covering it (mirrors yolo_cover in kanvas.py). Only the last YOLO task of a chain
// covers it: a YOLO task that another one depends on is covered by that one. A task YOLO stops before covers what
// it depends on, and no chain covers it.
function yoloCoverIn(b) {
  const ix = indexOf(b);
  const upstream = (t) => {
    const seen = new Set(), stack = t.deps.map(key);
    while (stack.length) {
      const k = stack.pop();
      if (seen.has(k)) continue;
      seen.add(k);
      const d = ix.get(k);
      if (d) stack.push(...d.deps.map(key));
    }
    return seen;
  };
  const stops = b.tasks.filter(yoloStop), out = new Set(stops.map((t) => key(t.id)));
  const reach = b.tasks.filter((t) => yoloActive(t) && !out.has(key(t.id))).map((t) => [t, upstream(t)]);
  const held = stops.map((t) => [t, upstream(t)]);
  const inside = new Set([...reach, ...held].flatMap(([, up]) => [...up]));
  const cover = new Map(), put = (k, id) => { if (!out.has(k) && !cover.has(k)) cover.set(k, id); };
  for (const [t, up] of reach) {
    if (inside.has(key(t.id))) continue;
    for (const k of [key(t.id), ...up]) put(k, t.id);
  }
  for (const [t, up] of held) for (const k of up) put(k, t.id);
  return cover;
}

// Turning YOLO on approves the chain's proposals and accepts what waits for review. The chain keeps one YOLO mark,
// so the marks of tasks inside it go. With `before`, YOLO stops before the task, which keeps its state, as do the
// other tasks in the chain that YOLO stops before.
function yoloOn(b, id, before = false) {
  const ix = indexOf(b), t = ix.get(key(id));
  if (before) { t.yolo_before = true; delete t.yolo; } else { t.yolo = true; delete t.yolo_before; }
  for (const k of upstreamOf(b, t.id)) {
    const x = ix.get(k);
    if (!x || x.state === "done" || (x === t ? before : yoloStop(x))) continue;
    if (x !== t) delete x.yolo;
    if (x.state === "proposed") x.state = "todo";
    else if (x.state === "review" && x !== t) x.state = "done";
  }
}

// A link the human makes approves the proposals it brings into a YOLO chain, as turning YOLO on does. Proposals
// that agents link into a chain stay proposals until the human approves them. `before` is yoloCoverIn before the link.
function approveJoining(b, before) {
  const ix = indexOf(b);
  for (const k of yoloCoverIn(b).keys()) {
    const x = ix.get(k);
    if (x && x.state === "proposed" && !before.has(k)) x.state = "todo";
  }
}

// The note in which the agent working on `t` asked the human something in its chat, while it waits. The next note,
// from anyone, ends the wait unless it is a status, and so does the task leaving doing (mirrors open_question in
// board_model.py).
const QUESTION = "Question:";
const WAITING = "Waiting:";
const isStatus = (n) => n.by !== "human" && String(n.text || "").startsWith(WAITING);
function openQuestion(t) {
  const last = t.state === "doing" ? t.notes.filter((n) => !isStatus(n)).pop() : null;
  return last && last.by !== "human" && String(last.text || "").startsWith(QUESTION) ? last : null;
}
const questionText = (n) => String(n.text || "").slice(QUESTION.length).trim();

// Who started the task's current run: an agent, "human" for a start in the board, or null for a run started before
// Kanvas recorded it (mirrors started_by in kanvas.py).
const startedBy = (t) => (isObj(t.started) && typeof t.started.by === "string" && t.started.by) || null;

// Who works on a task in progress or did it, and when they last did something: tasks started before Kanvas
// recorded starts name the author of their last note.
function worker(t) {
  const last = t.notes[t.notes.length - 1], by = startedBy(t) || (last && (last.by || "?"));
  const at = [isObj(t.started) && t.started.at, last && last.at].filter((x) => typeof x === "string" && x).sort().pop();
  return by ? { by, at, text: last ? last.text : `Started by ${by}` } : null;
}

// The note in which the human asked for changes to a proposal, until an agent answers it: a note from an agent after
// it answers it unless it is a status, and so does the task leaving proposed (mirrors change_request in
// board_model.py).
const CHANGES = "Changes requested:";
function changeRequest(t) {
  if (t.state !== "proposed") return null;
  for (let i = t.notes.length - 1; i >= 0; i--) {
    if (isStatus(t.notes[i])) continue;
    if (t.notes[i].by !== "human") return null;
    if (String(t.notes[i].text || "").startsWith(CHANGES)) return t.notes[i];
  }
  return null;
}
const changesText = (n) => String(n.text || "").slice(CHANGES.length).trim();

// Deletes a group along with those of `ids` still in it. Its other tasks become ungrouped, and dependencies on the
// deleted tasks go.
function removeGroup(b, gid, ids = []) {
  const gone = new Set(b.tasks.filter((t) => t.group === gid && ids.some((id) => same(id, t.id))).map((t) => key(t.id)));
  b.groups = b.groups.filter((g) => g.id !== gid);
  b.tasks = b.tasks.filter((t) => !gone.has(key(t.id)));
  for (const t of b.tasks) {
    if (t.group === gid) t.group = null;
    t.deps = t.deps.filter((d) => !gone.has(key(d)));
  }
}

function reaches(b, from, to) {
  const ix = indexOf(b), target = key(to), seen = new Set(), stack = [key(from)];
  while (stack.length) {
    const k = stack.pop();
    if (k === target) return true;
    if (seen.has(k)) continue;
    seen.add(k);
    const t = ix.get(k);
    if (t) stack.push(...t.deps.map(key));
  }
  return false;
}

function nextId(b, prefix) {
  prefix = prefix.toUpperCase();
  let n = 0;
  for (const t of b.tasks) {
    const i = t.id.lastIndexOf("-");
    const num = t.id.slice(i + 1);
    if (i > 0 && t.id.slice(0, i).toUpperCase() === prefix && /^\d+$/.test(num)) n = Math.max(n, +num);
  }
  return `${prefix}-${String(n + 1).padStart(2, "0")}`;
}

function suggestPrefix(name, taken) {
  taken = new Set([...taken].map((p) => p.toUpperCase()));
  const words = (String(name).match(/[A-Za-z0-9]+/g) || []).map((w) => w.toUpperCase());
  const cands = [];
  if (words.length >= 2) cands.push(words.slice(0, 3).map((w) => w[0]).join(""));
  if (words.length) {
    const w = words[0];
    for (const c of w.slice(1)) if (!"AEIOU".includes(c)) cands.push(w[0] + c);
    cands.push(w.slice(0, 2), w.slice(0, 3));
  }
  for (const c of cands) if (PREFIX_RE.test(c) && !taken.has(c)) return c;
  const letter = (words.join("").match(/[A-Z]/) || [UNGROUPED])[0];
  let n = 2;
  while (taken.has(letter + n)) n++;
  return letter + n;
}

function chainDepths(deps) {
  const depth = new Map();
  for (const root of deps.keys()) {
    const stack = [[root, false]], onPath = new Set();
    while (stack.length) {
      const [k, expanded] = stack.pop();
      if (expanded) {
        onPath.delete(k);
        let best = 0;
        for (const d of deps.get(k)) if (depth.has(d)) best = Math.max(best, depth.get(d) + 1);
        depth.set(k, best);
      } else if (!depth.has(k) && !onPath.has(k)) {
        onPath.add(k);
        stack.push([k, true]);
        for (const d of deps.get(k)) if (deps.has(d) && !depth.has(d)) stack.push([d, false]);
      }
    }
  }
  return depth;
}

function findCycles(b) {
  const ix = indexOf(b), color = new Map(), cycles = [], seen = new Set();
  for (const root of ix.keys()) {
    if (color.get(root)) continue;
    color.set(root, 1);
    const path = [root], stack = [[root, ix.get(root).deps.map(key), 0]];
    while (stack.length) {
      const top = stack[stack.length - 1];
      if (top[2] >= top[1].length) { color.set(top[0], 2); stack.pop(); path.pop(); continue; }
      const next = top[1][top[2]++];
      if (!ix.has(next)) continue;
      if (color.get(next) === 1) {
        const cyc = path.slice(path.indexOf(next));
        const sig = [...cyc].sort().join(",");
        if (cyc.length > 1 && !seen.has(sig)) { seen.add(sig); cycles.push(cyc.map((k) => ix.get(k).id)); }
      } else if (!color.get(next)) {
        color.set(next, 1);
        path.push(next);
        stack.push([next, ix.get(next).deps.map(key), 0]);
      }
    }
  }
  return cycles;
}

function problemsOf(b) {
  const errors = [], warnings = [], ix = indexOf(b), seen = new Set();
  const groupIds = new Set(b.groups.map((g) => g.id));
  for (const t of b.tasks) {
    if (!ID_RE.test(t.id)) errors.push(`Invalid task id "${t.id}"`);
    else if (seen.has(key(t.id))) errors.push(`Duplicate task id ${t.id}`);
    seen.add(key(t.id));
    if (!STATES.includes(t.state)) errors.push(`${t.id}: unknown state "${t.state}"`);
    if (t.group && !groupIds.has(t.group)) warnings.push(`${t.id}: unknown group "${t.group}"`);
    for (const d of t.deps) {
      if (same(d, t.id)) errors.push(`${t.id} depends on itself`);
      else if (!ix.has(key(d))) errors.push(`${t.id} depends on missing task ${d}`);
    }
    if (["doing", "review", "done"].includes(t.state)) {
      const pending = unmetIn(ix, t).filter((d) => ix.has(key(d)));
      if (pending.length) warnings.push(`${t.id} is ${t.state} but depends on unfinished ${pending.join(", ")}`);
    }
  }
  for (const c of findCycles(b)) errors.push(`Circular dependency: ${[...c, c[0]].join(" → ")}`);
  return { errors, warnings };
}

// The order of the board view's columns: the groups in their order, then ungrouped tasks and those of unknown groups,
// each in file order.
function boardOrder(b) {
  const order = new Map(b.groups.map((g, i) => [g.id, i])), last = b.groups.length;
  return b.tasks.map((t, i) => ({ t, i }))
    .sort((x, y) => (order.get(x.t.group) ?? last) - (order.get(y.t.group) ?? last) || x.i - y.i)
    .map(({ t }) => t);
}

// The task in review that the board view shows after `id`, among those `shown` lets through, going round to the
// first; null when none is left. `id` has usually left review by then, and keeps its place in the order.
function nextReview(b, id, shown) {
  const all = boardOrder(b), at = all.findIndex((t) => same(t.id, id));
  return [...all.slice(at + 1), ...all.slice(0, at + 1)].find((t) => t.state === "review" && !same(t.id, id) && shown(t)) || null;
}

const AGENT_STATE = { blocked: "Blocked", waiting: "Waiting for you", working: "Working", done: "Done", idle: "Idle", unknown: "Unknown" };
const agentState = (state) => (Object.prototype.hasOwnProperty.call(AGENT_STATE, state) ? state : "unknown");
const needsYou = (state) => state === "blocked" || state === "waiting";
const agentRank = (state) => (needsYou(state) ? 0 : state === "working" ? 1 : 2);
const FLOW_ACTOR = "kanvas-flow";
const ROLE_NAME = /^(\S+) · ([A-Za-z]+)$/;

function worktreeRole(w) {
  const match = ROLE_NAME.exec(w.displayName || "");
  return match && w.tasks.includes(match[1]) ? match[2] : null;
}

const worktreeName = (w) => w.displayName || String(w.branch || "").replace("refs/heads/", "") || "worktree";

function listedAgents(worktrees) {
  const byPane = new Map(), nested = [];
  const add = (agent, worktree, nestedUnder) => {
    const pane = agent.paneKey || `${worktree}:${byPane.size}`;
    if (!byPane.has(pane)) byPane.set(pane, { pane, agent, worktree, parent: agent.parentPaneKey || nestedUnder });
    for (const child of agent.children || []) nested.push([child, worktree, pane]);
  };
  worktrees.forEach((w, i) => { for (const agent of w.agents) add(agent, i, null); });
  for (let i = 0; i < nested.length; i++) add(...nested[i]);
  return byPane;
}

function forestParents(keys, wanted) {
  const parent = new Map();
  const isUnder = (k, top) => { for (; k !== undefined; k = parent.get(k)) if (k === top) return true; return false; };
  for (const k of keys) {
    const p = wanted(k);
    if (p !== undefined && !isUnder(p, k)) parent.set(k, p);
  }
  return parent;
}

function agentForest(worktrees) {
  const byPane = listedAgents(worktrees), panes = [...byPane.keys()].sort();
  const bossOf = forestParents(panes, (pane) => (byPane.has(byPane.get(pane).parent) ? byPane.get(pane).parent : undefined));
  const byId = new Map(worktrees.map((w, i) => [w.worktreeId, i]).filter(([id]) => id));
  const indexes = worktrees.map((w, i) => i);
  const parentTree = (i) => { const p = byId.get(worktrees[i].parentWorktreeId); return p === i ? undefined : p; };
  const anchorOf = (i) => {
    const parent = parentTree(i);
    const bosses = panes.filter((p) => byPane.get(p).worktree === i).map((p) => bossOf.get(p))
      .filter((p) => p !== undefined && byPane.get(p).worktree !== i);
    const boss = parent === undefined ? bosses[0] : bosses.find((p) => byPane.get(p).worktree === parent);
    if (boss !== undefined) return { pane: boss, worktree: byPane.get(boss).worktree };
    return parent === undefined ? undefined : { worktree: parent };
  };
  const anchors = indexes.map(anchorOf);
  const above = forestParents(indexes, (i) => anchors[i]?.worktree);
  const tasksOf = (i) => { while (i !== undefined && !worktrees[i].tasks.length) i = above.get(i); return i === undefined ? [] : worktrees[i].tasks; };
  return { byPane, panes, bossOf, indexes, anchors, above, tasksOf };
}

function agentCounts(worktrees) {
  const counts = new Map(), { byPane, tasksOf } = agentForest(worktrees);
  for (const { agent, worktree } of byPane.values()) {
    const states = [agent, ...(agent.subagents || [])].map((a) => a.state);
    for (const id of tasksOf(worktree)) {
      const c = counts.get(key(id)) || { working: 0, blocked: 0 };
      c.working += states.filter((x) => x === "working").length;
      c.blocked += states.filter(needsYou).length;
      counts.set(key(id), c);
    }
  }
  return counts;
}

function agentTree(worktrees, b) {
  const { byPane, panes, bossOf, indexes, anchors, above } = agentForest(worktrees);
  const anchored = (worktree, pane) => indexes.filter((i) => above.has(i) && anchors[i].worktree === worktree && anchors[i].pane === pane);
  const byFlow = (w) => b.tasks.some((t) => w.tasks.includes(t.id) && startedBy(t) === FLOW_ACTOR);
  const label = (pane) => { const boss = byPane.get(pane); return worktreeRole(worktrees[boss.worktree]) || boss.agent.agentType || "an agent"; };
  const ordered = (nodes) => nodes.filter(Boolean).sort((x, y) => x.rank - y.rank || x.name.localeCompare(y.name) || x.key.localeCompare(y.key));
  const node = (fields, ownRank, children) => ({ ...fields, children, rank: Math.min(ownRank, ...children.map((c) => c.rank)) });
  const subagentNode = (pane) => (sub, i) => {
    const state = agentState(sub.state), name = sub.agentType || "agent";
    return node({ kind: "subagent", key: `s:${pane}:${sub.id ?? i}`, name, state, since: sub.startedAt }, agentRank(state), []);
  };
  const agentNode = (pane) => {
    const { agent, worktree } = byPane.get(pane), w = worktrees[worktree], boss = bossOf.get(pane);
    const elsewhere = boss !== undefined && byPane.get(boss).worktree !== worktree;
    const startedByName = boss === undefined ? (byFlow(w) ? "Kanvas Flow" : null)
      : elsewhere ? `${label(boss)} in ${worktreeName(worktrees[byPane.get(boss).worktree])}` : label(boss);
    const state = agentState(agent.state), role = boss === undefined || elsewhere ? worktreeRole(w) : null;
    return node({ kind: "agent", key: `a:${pane}`, name: role || agent.agentType || "agent", state, since: agent.stateStartedAt, agent, role, startedBy: startedByName },
      agentRank(state), ordered([
        ...(agent.subagents || []).map(subagentNode(pane)),
        ...panes.filter((p) => bossOf.get(p) === pane && byPane.get(p).worktree === worktree).map(agentNode),
        ...anchored(worktree, pane).map(worktreeNode),
      ]));
  };
  function worktreeNode(i) {
    const w = worktrees[i];
    const roots = panes.filter((p) => byPane.get(p).worktree === i && (!bossOf.has(p) || byPane.get(bossOf.get(p)).worktree !== i));
    const children = ordered([...roots.map(agentNode), ...anchored(i, undefined).map(worktreeNode)]);
    if (!children.length) return null;
    return node({ kind: "worktree", key: `w:${w.worktreeId || i}`, name: worktreeName(w), branch: String(w.branch || "").replace("refs/heads/", ""), tasks: w.tasks }, 3, children);
  }
  const isLinked = (i, t) => worktrees[i].tasks.includes(t.id);
  const coveredBy = (i, t) => { for (let p = above.get(i); p !== undefined; p = above.get(p)) if (isLinked(p, t)) return true; return false; };
  const section = (task, roots) => {
    const nodes = ordered(roots.map(worktreeNode));
    return nodes.length ? { task, nodes, rank: nodes[0].rank } : null;
  };
  const sections = boardOrder(b).map((t) => section(t, indexes.filter((i) => isLinked(i, t) && !coveredBy(i, t))));
  sections.push(section(null, indexes.filter((i) => !above.has(i) && !b.tasks.some((t) => isLinked(i, t)))));
  return sections.filter(Boolean).sort((x, y) => x.rank - y.rank);
}

