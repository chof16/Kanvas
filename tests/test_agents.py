import json
import unittest

from test_kanvas import run_html_js, task

TREE = """
const b = normalize(input.board);
const brief = (n) => n.kind === "worktree"
  ? { worktree: n.name, children: n.children.map(brief) }
  : { [n.kind]: n.kind === "agent" ? n.key.slice(2) : n.key.split(":").pop(), state: n.state, role: n.role, startedBy: n.startedBy,
      children: n.children.map(brief) };
const sections = agentTree(input.worktrees, b), shown = new Map();
const walk = (n, tasks) => {
  if (n.kind === "worktree") tasks = n.tasks.length ? n.tasks : tasks;
  else for (const id of tasks) shown.set(key(id), (shown.get(key(id)) || new Map()).set(n.key, n.state));
  n.children.forEach((c) => walk(c, tasks));
};
sections.forEach((s) => s.nodes.forEach((n) => walk(n, [])));
const tally = ([id, states]) => [id, { working: [...states.values()].filter((x) => x === "working").length,
  blocked: [...states.values()].filter(needsYou).length }];
console.log(JSON.stringify({
  sections: sections.map((s) => ({ task: s.task && s.task.id, nodes: s.nodes.map(brief) })),
  counts: [...agentCounts(input.worktrees)],
  shownCounts: [...shown].map(tally),
}));
"""


def agent(pane, state="working", parent=None, subagents=(), children=()):
    return {"paneKey": pane, "parentPaneKey": parent, "state": state, "stateStartedAt": 1, "agentType": "claude",
            "subagents": list(subagents), "children": list(children)}


def sub(name, state="working"):
    return {"id": name, "state": state, "startedAt": 1, "agentType": "claude"}


def worktree(name, agents=(), tasks=(), parent=None, display=None):
    return {"worktreeId": f"repo::/{name}", "parentWorktreeId": f"repo::/{parent}" if parent else None,
            "branch": f"refs/heads/{name}", "displayName": display or name, "tasks": list(tasks), "agents": list(agents)}


def shown(nodes):
    out = []
    for node in nodes:
        if "worktree" in node:
            out.append((node["worktree"], shown(node["children"])))
        else:
            name = node.get("agent", node.get("subagent"))
            out.append((name, shown(node["children"])) if node["children"] else name)
    return out


class AgentTreeTests(unittest.TestCase):
    def build(self, worktrees, tasks=()):
        board = {"kanvas": 1, "title": "Test", "groups": [], "tasks": list(tasks) or [task("DV-01", "doing")]}
        out = json.loads(run_html_js(self, TREE, json.dumps({"board": board, "worktrees": worktrees})))
        self.assertEqual(dict(out["counts"]), dict(out["shownCounts"]), "cards and the Agents view count differently")
        return out

    def sections(self, worktrees, tasks=()):
        return [(s["task"], shown(s["nodes"])) for s in self.build(worktrees, tasks)["sections"]]

    def test_the_tree_is_built_from_parents_children_and_subagents(self):
        nested = agent("nested", subagents=[sub("inner")])
        root = agent("root", subagents=[sub("helper")], children=[nested])
        flat = agent("flat", parent="root")
        self.assertEqual(self.sections([worktree("one", [flat, root], ["DV-01"])]), [
            ("DV-01", [("one", [("root", ["flat", ("nested", ["inner"]), "helper"])])]),
        ])

    def test_a_missing_parent_does_not_lose_the_agent(self):
        agents = [agent("orphan", parent="gone"), agent("a", parent="b"), agent("b", parent="a"),
                  agent("self", parent="self")]
        self.assertEqual(self.sections([worktree("one", agents)]), [
            (None, [("one", [("b", ["a"]), "orphan", "self"])]),
        ])

    def test_blocked_and_waiting_agents_sort_first(self):
        tasks = [task("DV-01", "doing"), task("DV-02", "doing"), task("DV-03", "doing")]
        worktrees = [
            worktree("calm", [agent("z")], ["DV-01"]),
            worktree("mixed", [agent("a-done", "done"), agent("b-working"), agent("c-waiting", "waiting"),
                               agent("d-blocked", "blocked"),
                               agent("e-parent", "done", subagents=[sub("s1"), sub("s2", "blocked")])], ["DV-02"]),
            worktree("done", [agent("y", "done")], ["DV-03"]),
            worktree("loose", [agent("x", "waiting")]),
        ]
        self.assertEqual(self.sections(worktrees, tasks), [
            ("DV-02", [("mixed", ["c-waiting", "d-blocked", ("e-parent", ["s2", "s1"]), "b-working", "a-done"])]),
            (None, [("loose", ["x"])]),
            ("DV-01", [("calm", ["z"])]),
            ("DV-03", [("done", ["y"])]),
        ])

    def test_a_child_worktree_is_matched_to_its_parent_by_worktree_id(self):
        worktrees = [worktree("main", [agent("lead")]), worktree("kid", [agent("w")], parent="main"),
                     worktree("lost", [agent("l")], parent="not-listed"),
                     worktree("round", [agent("r")], parent="trip"), worktree("trip", [agent("t")], parent="round")]
        self.assertEqual(self.sections(worktrees), [
            (None, [("lost", ["l"]), ("main", ["lead", ("kid", ["w"])]), ("trip", ["t", ("round", ["r"])])]),
        ])

    def test_a_child_worktree_goes_under_its_parent_and_stays_under_its_own_task(self):
        tasks = [task("DV-01", "doing"), task("DV-02", "doing")]
        worktrees = [
            worktree("main", [agent("lead", "done"), agent("other", "done")]),
            worktree("one", [agent("first", parent="lead")], ["DV-01"], parent="main"),
            worktree("two", [agent("second")], ["DV-02"], parent="one"),
            worktree("two-again", [agent("third")], ["DV-02"], parent="two"),
        ]
        below_two = ("two", ["second", ("two-again", ["third"])])
        below_one = ("one", ["first", below_two])
        self.assertEqual(self.sections(worktrees, tasks), [
            ("DV-01", [below_one]),
            ("DV-02", [below_two]),
            (None, [("main", [("lead", [below_one]), "other"])]),
        ])

    def test_a_worker_in_a_worktree_without_a_parent_goes_under_the_agent_that_started_it(self):
        worktrees = [worktree("main", [agent("lead")]), worktree("aside", [agent("worker", parent="lead")])]
        out = self.build(worktrees)["sections"]
        self.assertEqual(shown(out[0]["nodes"]), [("main", [("lead", [("aside", ["worker"])])])])
        worker = out[0]["nodes"][0]["children"][0]["children"][0]["children"][0]
        self.assertEqual(worker["startedBy"], "claude in main")

    def test_role_and_kanvas_flow_come_only_from_the_display_name_and_the_task(self):
        flow = dict(task("DV-01", "doing"), started={"at": "2026-01-01T00:00:00Z", "by": "kanvas-flow"})
        human = dict(task("DV-02", "doing"), started={"at": "2026-01-01T00:00:00Z", "by": "claude-coder"})

        def labels(display, linked="DV-01"):
            lead = agent("lead", subagents=[sub("s")], children=[agent("child")])
            out = self.build([worktree("one", [lead], [linked], display=display)], [flow, human])["sections"]
            top = out[0]["nodes"][0]["children"][0]
            child = next(c for c in top["children"] if "agent" in c)
            return (top["role"], top["startedBy"]), (child["role"], child["startedBy"])

        self.assertEqual(labels("DV-01 · Reviewer"), (("Reviewer", "Kanvas Flow"), (None, "Reviewer")))
        for name in ("one", "DV-09 · Reviewer", "DV-01 Reviewer", "DV-01 · fix the tests", "DV-01 · "):
            with self.subTest(name=name):
                self.assertEqual(labels(name), ((None, "Kanvas Flow"), (None, "claude")))
        self.assertEqual(labels("DV-02 · Coder", "DV-02"), (("Coder", None), (None, "Coder")))

    def test_cards_count_working_agents_and_blocked_ones_with_their_subagents(self):
        worktrees = [
            worktree("one", [agent("a", subagents=[sub("s"), sub("t", "waiting")])], ["DV-01"]),
            worktree("two", [agent("b", "blocked"), agent("c", "done")], ["DV-01", "DV-02"]),
            worktree("loose", [agent("d")]),
        ]
        self.assertEqual(self.build(worktrees)["counts"],
                         [["DV-01", {"working": 2, "blocked": 2}], ["DV-02", {"working": 0, "blocked": 1}]])

    def test_a_worker_in_a_worktree_without_a_task_counts_for_the_task_it_hangs_under(self):
        tasks = [task("DV-01", "doing"), task("DV-02", "doing")]
        worktrees = [
            worktree("one", [agent("lead")], ["DV-01"]),
            worktree("fix-tests", [agent("w", "waiting", subagents=[sub("s")])], parent="one"),
            worktree("deeper", [agent("d")], parent="fix-tests"),
            worktree("aside", [agent("x", "blocked", parent="lead")]),
            worktree("two", [agent("y")], ["DV-02"], parent="fix-tests"),
            worktree("under-two", [agent("z", "waiting")], parent="two"),
            worktree("loose", [agent("l", "blocked")]),
        ]
        self.assertEqual(self.build(worktrees, tasks)["counts"],
                         [["DV-01", {"working": 3, "blocked": 2}], ["DV-02", {"working": 1, "blocked": 1}]])


if __name__ == "__main__":
    unittest.main()
