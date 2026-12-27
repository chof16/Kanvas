ICONS.memory = '<ellipse cx="12" cy="6" rx="8" ry="3"/><path d="M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>';

const MEMORY_STALE_MS = 15000;
const taskMemories = new Map();
const openTaskMemories = new Set();

async function askMemory(read) {
  try {
    const r = await fetch(`api/memory/${read}`, { cache: "no-store" });
    const answer = await r.json();
    return r.ok ? answer : { available: true, error: answer.error || `server answered ${r.status}` };
  } catch (e) { return { available: false, reason: "Kanvas stopped running or cannot be reached" }; }
}

const memoryTime = (memory) => new Date(`${String(memory.created_at || "").slice(0, 19).replace(" ", "T")}Z`);

function memoryDay(date) {
  if (Number.isNaN(date.getTime())) return "Unknown date";
  const days = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(date).setHours(0, 0, 0, 0)) / 86400000);
  if (days === 0) return "Today";
  if (days === 1) return "Yesterday";
  return date.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric" });
}

function memoryItem(memory, opened, dated) {
  const date = memoryTime(memory);
  const body = h("div", { class: "mem-body md", hidden: true });
  const head = h("button", { type: "button", class: "mem-head", "aria-expanded": "false" },
    h("span", { class: "mem-type" }, memory.type || "memory"),
    h("span", { class: "mem-title" }, memory.title || "Untitled"),
    h("span", { class: "mem-when" }, dated ? memoryDay(date) : date.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })));
  const show = (m) => { body.innerHTML = markdown(m.content || ""); };
  const expand = async () => {
    head.setAttribute("aria-expanded", "true");
    body.hidden = false;
    show(memory);
    const answer = await askMemory(`observations/${encodeURIComponent(memory.id)}`);
    if (answer.data) show(answer.data);
  };
  head.addEventListener("click", () => {
    if (!opened.delete(memory.id)) { opened.add(memory.id); expand(); return; }
    head.setAttribute("aria-expanded", "false");
    body.hidden = true;
  });
  if (opened.has(memory.id)) expand();
  return h("div", { class: "mem" }, head, body);
}

function memoriesByDay(memories, opened) {
  let day = null;
  return memories.flatMap((m) => {
    const before = day;
    day = memoryDay(memoryTime(m));
    return [day === before ? null : h("h4", { class: "section-head" }, day), memoryItem(m, opened, false)];
  }).filter(Boolean);
}

function memoryDialog() {
  const opened = new Set(), types = new Set();
  let asked = 0, typing = null;
  const query = h("input", { type: "search", placeholder: "Search memories", "aria-label": "Search memories", autocomplete: "off" });
  const type = h("select", { "aria-label": "Type" }, h("option", { value: "" }, "All types"));
  const list = h("div", { class: "mem-list" }, h("p", {}, "Loading…"));
  const offerTypes = (memories) => {
    const wanted = type.value;
    for (const m of memories) if (m.type) types.add(m.type);
    type.replaceChildren(h("option", { value: "" }, "All types"), ...[...types].sort().map((name) => h("option", { value: name }, name)));
    type.value = wanted;
  };
  const show = async () => {
    clearTimeout(typing);
    const mine = ++asked, q = query.value.trim(), wanted = type.value;
    const search = new URLSearchParams({ q, limit: 100 });
    if (wanted) search.set("type", wanted);
    const answer = await askMemory(q ? `search?${search}` : "observations/recent?limit=200");
    if (mine !== asked) return;
    if (!answer.data) {
      list.replaceChildren(h("p", { role: "alert" }, answer.available === false ? answer.reason : answer.error));
      return;
    }
    offerTypes(answer.data);
    const memories = answer.data.filter((m) => !wanted || m.type === wanted);
    if (!memories.length) list.replaceChildren(h("p", {}, q || wanted ? "No memory matches." : "No memories of this project yet."));
    else list.replaceChildren(...(q ? memories.map((m) => memoryItem(m, opened, true)) : memoriesByDay(memories, opened)));
  };
  query.addEventListener("input", () => { clearTimeout(typing); typing = setTimeout(show, 200); });
  query.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); show(); } });
  type.addEventListener("change", show);
  list.addEventListener("click", (e) => { if (e.target.closest("a.tref")) list.closest("dialog").close(); });
  modal("Memory", h("div", { class: "memory" }, h("div", { class: "mem-filters" }, query, type), list), { ok: "Close", cancel: null })
    .then(() => { clearTimeout(typing); asked++; });
  show();
}

const mentionsTask = (memory, id) => new RegExp(`(^|[^A-Za-z0-9])${id}(?![A-Za-z0-9])`, "i").test([memory.title, memory.content, memory.topic_key].join("\n"));

function taskMemorySection(t) {
  if (store.kind !== "server") return null;
  const section = h("section", { class: "p-sec task-memory", hidden: true });
  let shown = null;
  const show = (memories) => {
    if (memories === shown) return;
    shown = memories;
    section.hidden = !memories.length;
    section.replaceChildren(h("div", { class: "section-head" }, "Memory", h("span", { class: "count" }, memories.length)),
      h("div", {}, memories.map((m) => memoryItem(m, openTaskMemories, true))));
  };
  let entry = taskMemories.get(key(t.id));
  if (!entry || Date.now() - entry.at > MEMORY_STALE_MS) {
    entry = { at: Date.now(), memories: entry?.memories };
    const asking = entry;
    asking.loaded = askMemory(`search?${new URLSearchParams({ q: t.id, limit: 50 })}`)
      .then((answer) => (asking.memories = (answer.data || []).filter((m) => mentionsTask(m, t.id))));
    taskMemories.set(key(t.id), entry);
  }
  if (entry.memories) show(entry.memories);
  entry.loaded.then(show);
  return section;
}

