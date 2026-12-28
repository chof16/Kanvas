const ACTIVITY_MS = 2000, ACTIVITY_WATCHED_MS = 400, ACTIVITY_TIMEOUT_MS = 10000;
let activity = null, activityText = "", activityTimer = 0, activityBusy = false;
let countsByTask = new Map();

const servesAgents = () => store?.kind === "server";
const usableView = (v) => (v !== "agents" || servesAgents() ? v : phone.matches ? "board" : "graph");
const agentCountOf = (t) => { const c = countsByTask.get(key(t.id)); return c && (c.working || c.blocked) ? c : null; };
const agentsSummary = (c) => compact(`${c.working} agent${c.working === 1 ? "" : "s"} working`, c.blocked ? `${c.blocked} blocked or waiting for you` : null).join(", ");

function cardName(t) {
  const running = agentCountOf(t);
  return compact(cardLabel(t, vstate(t), unmet(t)), running ? agentsSummary(running) : null).join(", ");
}

function agentsTag(t) {
  const c = agentCountOf(t);
  return c && h("span", { class: "cagents", title: agentsSummary(c) }, icon("agents"), String(c.working),
    c.blocked ? h("span", { class: "cblocked" }, icon("alert")) : null);
}

async function readActivity() {
  const stop = new AbortController(), timer = setTimeout(() => stop.abort(), ACTIVITY_TIMEOUT_MS);
  try {
    const r = await fetch("api/activity", { cache: "no-store", signal: stop.signal });
    if (!r.ok) return { available: false, reason: r.status === 404 ? "This board was closed in Kanvas" : `Kanvas answered ${r.status}` };
    return await r.json();
  } catch (e) {
    return { available: false, reason: "Kanvas stopped running or cannot be reached" };
  } finally {
    clearTimeout(timer);
  }
}

async function pollActivity() {
  if (activityBusy || !servesAgents()) return;
  activityBusy = true;
  clearTimeout(activityTimer);
  try {
    if (document.visibilityState === "visible") await Promise.all([readActivity().then(showActivity), readEvents()]);
  } finally {
    activityBusy = false;
    activityTimer = setTimeout(pollActivity, ui.view === "agents" ? ACTIVITY_WATCHED_MS : ACTIVITY_MS);
  }
}

function showActivity(next) {
  const text = JSON.stringify(next);
  if (text !== activityText) {
    activity = next;
    activityText = text;
    countsByTask = next.available ? agentCounts(next.worktrees) : new Map();
    refreshCardAgents();
    if (ui.view === "agents") renderAgents();
  }
  for (const el of document.querySelectorAll("#agents .aage")) el.textContent = elapsed(+el.dataset.since);
}

function refreshCardAgents() {
  for (const el of [...cardEls.values(), ...document.querySelectorAll("#kanban .kcard")]) {
    const t = get(el.dataset.id);
    if (!t) continue;
    el.querySelector(".card-foot")?.replaceWith(cardFoot(t));
    el.setAttribute("aria-label", cardName(t));
  }
}

function elapsed(since) {
  if (!since) return "";
  const s = Math.max(0, Math.floor((Date.now() - since) / 1000));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
  return `${Math.floor(s / 86400)}d`;
}

function agentRow(n) {
  if (n.kind === "worktree") {
    return h("div", { class: "arow worktree" }, icon("branch"), h("b", { title: n.name }, n.name),
      n.branch && n.branch !== n.name ? h("span", { title: n.branch }, n.branch) : null,
      n.tasks.length ? h("span", { class: "cid" }, n.tasks.join(", ")) : null);
  }
  const sub = n.kind === "subagent", a = n.agent;
  const who = sub ? `${n.name} subagent` : compact(n.role, a.agentType || "agent").join(" · ");
  return h("div", { class: `arow a-${n.state}` },
    h("span", { class: "amark" }, h("i", { "aria-hidden": "true" }), AGENT_STATE[n.state]),
    h("span", { class: "aage", "data-since": n.since, title: "Time in this state" }, elapsed(n.since)),
    h("span", { class: "awho", title: sub ? null : a.taskTitle }, who),
    n.startedBy ? h("span", { class: "aby" }, `started by ${n.startedBy}`) : null,
    a?.toolName && agentRank(n.state) < agentRank("done") ? h("code", { class: "atool", title: "Tool in use" }, a.toolName) : null,
    a?.lastAssistantMessage ? h("span", { class: "amsg", title: a.lastAssistantMessage }, a.lastAssistantMessage) : null);
}

const agentItem = (n) => h("li", { "data-key": n.key }, agentRow(n), n.children.length ? h("ul", {}, n.children.map(agentItem)) : null);

function agentSection({ task, nodes }) {
  const head = task
    ? h("button", { class: "atask-head", "data-focus": task.id, onclick: () => select(task.id) },
      h("span", { class: "cid" }, task.id), h("span", { class: "t" }, task.title), h("span", { class: `badge s-${vstate(task)}` }, LABEL[vstate(task)]))
    : h("span", { class: "atask-head" }, "Not linked to a task");
  return h("section", { class: "atask", "data-task": task ? task.id : "" }, h("h2", {}, head), h("ul", { class: "atree" }, nodes.map(agentItem)));
}

const agentsNote = (title, detail) => h("div", { class: "anote" }, h("h2", {}, title), detail ? h("p", {}, detail) : null);

function agentsContent() {
  if (!activity) return [agentsNote("Reading the agents…")];
  if (!activity.available) return [agentsNote("Agents are not available", activity.reason)];
  const sections = agentTree(activity.worktrees, board);
  return compact(
    activity.truncated ? h("p", { class: "acut" }, "Orca cut its list of worktrees short, so some agents may be missing.") : null,
    sections.length ? sections.map(agentSection) : agentsNote("No agents are running", "Agents in the Orca worktrees of this repository show here."));
}

function renderAgents() {
  const box = $("#agents");
  const focused = box.contains(document.activeElement) ? document.activeElement.dataset.focus : null;
  box.replaceChildren(...agentsContent(), timeline);
  if (focused) box.querySelector(`[data-focus="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
}

