// ---------------------------------------------------------------------------
// Opening a board without the server
// ---------------------------------------------------------------------------

function showWelcome() {
  const w = $("#welcome");
  const canPick = "showOpenFilePicker" in window;
  const fileInput = h("input", { type: "file", accept: ".json,application/json", hidden: true });
  fileInput.addEventListener("change", () => fileInput.files[0] && openFromFile(fileInput.files[0]));
  w.replaceChildren(h("div", { class: "welcome-card" },
    h("h1", {}, $(".logo").cloneNode(true), "Kanvas"),
    h("p", {}, "A task board you share with your AI agents. Open your board file to plan, approve and review work."),
    h("div", { class: "row" },
      h("button", { class: "primary", onclick: () => (canPick ? pickFile() : fileInput.click()) }, icon("folder-open"), "Open kanvas.json"),
      h("button", { onclick: () => open(memoryStore("kanvas.json", { kanvas: 1, title: "New board", groups: [], tasks: [] })) }, icon("plus"), "Start an empty board")),
    h("div", { class: "drop" }, "or drop the file here"),
    h("p", {}, canPick
      ? "Changes are written straight back to the file, and agent changes show up live."
      : "This browser cannot write files directly: changes stay in the tab until you save them."),
    h("p", {}, "Live sync in any browser: ", serveHint("run ")),
    fileInput));
  w.hidden = false;
  w.addEventListener("dragover", (e) => { e.preventDefault(); w.classList.add("drag"); });
  w.addEventListener("dragleave", () => w.classList.remove("drag"));
  w.addEventListener("drop", async (e) => {
    e.preventDefault();
    w.classList.remove("drag");
    const item = [...e.dataTransfer.items].find((it) => it.kind === "file");
    if (!item) return;
    if (item.getAsFileSystemHandle) {
      const handle = await item.getAsFileSystemHandle();
      if (handle && handle.kind === "file" && (await grant(handle))) return openHandle(handle);
    }
    openFromFile(item.getAsFile());
  });
}

async function grant(handle) {
  try {
    if ((await handle.queryPermission({ mode: "readwrite" })) === "granted") return true;
    return (await handle.requestPermission({ mode: "readwrite" })) === "granted";
  } catch (e) { return false; }
}

async function pickFile() {
  try {
    const [handle] = await window.showOpenFilePicker({ types: [{ description: "Kanvas board", accept: { "application/json": [".json"] } }] });
    if (await grant(handle)) openHandle(handle);
    else openFromFile(await handle.getFile());
  } catch (e) {
    if (e.name !== "AbortError") toast(e.message, "error");
  }
}

async function openHandle(handle) {
  try { await open(fileStore(handle)); } catch (e) { toast(`Cannot open ${handle.name}: ${e.message}`, "error"); }
}

async function openFromFile(file) {
  try { await open(memoryStore(file.name, JSON.parse(await file.text()))); } catch (e) { toast(`Cannot open ${file.name}: ${e.message}`, "error"); }
}

function download() {
  const a = h("a", { href: URL.createObjectURL(new Blob([serialize(board)], { type: "application/json" })), download: store.name || "kanvas.json" });
  a.click();
  // Some browsers start the download after click() returns, and need the URL until then.
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  store.dirty = false;
  setSync("ok");
}

