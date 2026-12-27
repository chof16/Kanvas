// ---------------------------------------------------------------------------
// App state
// ---------------------------------------------------------------------------

let board = null;       // what the UI shows (may include unsaved optimistic edits)
let confirmed = null;   // last state known to be on disk
let store = null;
let IX = new Map();
let COVER = new Map();
let pending = 0;
let lost = null;        // why the page cannot reach the board, while it cannot; commit() refuses changes meanwhile
let writes = 0;         // saves started, so a poll that overlapped one is dropped
let saveQueue = Promise.resolve();

const LEVEL_GAP = { min: 30, max: 500 };
const MAX_ZOOM = 2, MIN_ZOOM = 0.2;
// The smallest zoom at which card titles stay easy to read. The graph opens at it or larger.
const READABLE_ZOOM = 0.7;
// Phone-sized screens, in portrait or landscape. Keep in step with the media queries of the phone layout.
const phone = matchMedia("(max-width: 640px), (pointer: coarse) and (max-device-width: 480px), (pointer: coarse) and (max-device-height: 480px)");
const coarse = matchMedia("(pointer: coarse)");
// The view chosen on wider screens, and the one chosen on phones, which start on the board.
const prefs = (() => {
  const defaults = { view: "graph", phoneView: "board", orient: "horizontal", arrange: "auto", hideDone: false, theme: null, levelGap: 70 };
  try { return Object.assign(defaults, JSON.parse(localStorage.getItem("kanvas:prefs") || "{}")); } catch (e) { return defaults; }
})();
const savePrefs = () => { try { localStorage.setItem("kanvas:prefs", JSON.stringify(prefs)); } catch (e) { /* storage disabled */ } };

const viewPref = () => (phone.matches ? "phoneView" : "view");
const ui = { view: prefs[viewPref()], selected: null, search: "", states: new Set(), groups: new Set(), hover: null, link: null, editingDesc: false, focusDesc: false, editingNote: null, focusNote: false, panelStale: false, editingTitle: false };
// Unsaved text in the panel survives re-renders caused by agent changes.
// descBase is the description as it was when editing began, to notice an agent changing it meanwhile.
// `back` keeps, per task, the text of saves that failed while another task was open, for when it opens again.
const drafts = { desc: null, descBase: null, note: new Map(), noteImages: new Map(), noteEdit: null, noteEditImages: null, title: null, boardTitle: null, back: new Map() };
const view = { x: 40, y: 30, k: 1 };
let fitted = false;

const get = (id) => IX.get(key(id));
const unmet = (t) => unmetIn(IX, t);
const vstate = (t) => vstateIn(IX, t);
const yoloVia = (t) => (t.state === "done" ? null : COVER.get(key(t.id)) || null);
const groupOf = (t) => board.groups.find((g) => g.id === t.group) || null;
const laneId = (t) => (groupOf(t) ? t.group : null); // tasks of unknown groups share the Ungrouped lane
const dependents = (t) => board.tasks.filter((x) => x.deps.some((d) => same(d, t.id)));

function setBoard(b) {
  board = b;
  IX = indexOf(board);
  COVER = yoloCoverIn(board);
}

