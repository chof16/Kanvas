const EVENTS_KEPT = 500;
let agentEvents = [], lastEvent = 0, eventsRead = false;
const timeline = h("section", { class: "atask alog", "aria-label": "Timeline", hidden: true });
let taskTimeline = { task: null, el: null };

async function readEvents() {
  const stop = new AbortController(), timer = setTimeout(() => stop.abort(), ACTIVITY_TIMEOUT_MS);
  try {
    const r = await fetch(`api/events?after=${lastEvent}`, { cache: "no-store", signal: stop.signal });
    if (r.ok) takeEvents(await r.json());
  } catch (e) {
  } finally {
    clearTimeout(timer);
  }
}

function takeEvents({ last, events }) {
  if (last < lastEvent) {
    agentEvents = [];
    lastEvent = 0;
    eventsRead = false;
    return;
  }
  if (eventsRead && !events.length) return;
  const news = eventsRead ? events : [];
  eventsRead = true;
  agentEvents = [...agentEvents, ...events].slice(-EVENTS_KEPT);
  lastEvent = last;
  drawTimeline();
  drawTaskTimeline();
  announceAgents(news);
}

function eventWords(e) {
  const name = h("b", {}, e.name);
  if (e.kind === "child") return [h("b", {}, e.parent_name || "An agent"), " created ", name];
  if (e.kind === "blocked") return [name, e.state === "waiting" ? " is waiting for you" : " is blocked"];
  return [name, e.kind === "disappeared" ? " disappeared without finishing" : ` ${e.kind}`];
}

function eventTime(at) {
  const when = new Date(at), today = when.toDateString() === new Date().toDateString();
  return h("time", { datetime: at, title: when.toLocaleString() },
    when.toLocaleString([], today ? { hour: "2-digit", minute: "2-digit" } : { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }));
}

function eventRow(e, linked) {
  return h("li", { class: `aev k-${e.kind}` }, eventTime(e.at),
    h("span", { class: "aev-what", title: e.title || null }, eventWords(e)),
    h("span", { class: "aev-where" }, e.where),
    linked ? e.tasks.filter((id) => get(id)).map((id) => h("button", { class: "aev-task", "data-focus": `${e.seq}:${id}`, onclick: () => select(id) }, id)) : null);
}

const eventList = (list, linked) => h("ol", {}, [...list].reverse().map((e) => eventRow(e, linked)));

function drawTimeline() {
  const focused = timeline.contains(document.activeElement) ? document.activeElement.dataset.focus : null;
  timeline.hidden = false;
  timeline.replaceChildren(h("h2", {}, "Timeline"),
    agentEvents.length ? eventList(agentEvents, true) : h("div", { class: "empty-line" }, "Nothing recorded yet."));
  if (focused) timeline.querySelector(`[data-focus="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
}

function timelineSection(t) {
  if (!servesAgents()) return null;
  if (taskTimeline.task !== t.id) {
    taskTimeline = { task: t.id, el: h("section", { class: "p-sec alog", "aria-label": "Agent timeline" }) };
    drawTaskTimeline();
  }
  return taskTimeline.el;
}

function drawTaskTimeline() {
  const { task, el } = taskTimeline;
  if (!el) return;
  const own = agentEvents.filter((e) => e.tasks.some((id) => same(id, task)));
  el.hidden = !own.length;
  el.replaceChildren(h("div", { class: "section-head" }, "Agent timeline", h("span", { class: "count" }, own.length)), eventList(own, false));
}

const urgentEvent = (e) => e.kind === "blocked" || e.kind === "disappeared";

function announceAgents(news) {
  const worth = news.filter((e) => e.top || urgentEvent(e));
  const calm = worth.filter((e) => !urgentEvent(e)), urgent = worth.filter(urgentEvent);
  for (const [list, style, ms] of [[calm, "activity agent-news", 4200], [urgent, "activity agent-news urgent", 10000]]) {
    if (list.length > 3) toast(h("span", { class: "msg" }, `${list.length} ${urgentEvent(list[0]) ? "agents blocked or gone" : "agent updates"}`), style, ms, () => setView("agents"));
    else for (const e of list) toast(agentToast(e), style, ms, () => goAgentEvent(e));
  }
}

function agentToast(e) {
  const task = e.tasks.find((id) => get(id));
  return [agentMark(e.type), h("span", { class: "msg" }, eventWords(e), task ? [" on ", h("span", { class: "cid" }, task)] : ` in ${e.where}`)];
}

function goAgentEvent(e) {
  const task = e.tasks.find((id) => get(id));
  if (task) select(get(task).id);
  else setView("agents");
}

