// Unit tests for the desktop mod's pure logic: node --test tests/js
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  initialDraft, choose, chooseOther, isReady, answerFor, isModified, groupByAgent, kindLabel, age,
  cliArgv, parseReply,
} from "../../desktop/herdr-ask/logic.js";

const opts = (...l) => l.map((label) => ({ label }));
const single = { id: "a", type: "choice", options: opts("Postgres", "SQLite"), default: "SQLite" };
const multi = { id: "b", type: "choice", multi: true, allow_other: true, options: opts("x", "y", "z"), default: ["z", "custom"] };
const short = { id: "c", type: "short", default: "svc" };
const open = { id: "d", type: "open" };

test("defaults are pre-filled and ready", () => {
  assert.deepEqual(initialDraft(single).selected, [1]);
  const m = initialDraft(multi);
  assert.deepEqual([m.selected, m.otherSelected, m.otherText], [[2], true, "custom"]);
  assert.equal(initialDraft(short).text, "svc");
  assert.deepEqual(answerFor(single, initialDraft(single)), { id: "a", status: "answered", answer: "SQLite" });
  assert.deepEqual(answerFor(multi, initialDraft(multi)).answer, ["z", "custom"]);
  assert.equal(answerFor(open, initialDraft(open)), null);
});

test("single choice replaces, multi toggles in order", () => {
  const d = initialDraft(single);
  choose(single, d, 0);
  assert.deepEqual(d.selected, [0]);
  const m = initialDraft(multi);
  choose(multi, m, 0);
  choose(multi, m, 2);
  assert.deepEqual(m.selected, [0]);
  choose(multi, m, 1);
  assert.deepEqual(answerFor(multi, m).answer, ["x", "y", "custom"]);
});

test("other: selecting it clears a single pick; empty other is not ready", () => {
  const q = { ...single, allow_other: true, default: undefined };
  const d = initialDraft(q);
  choose(q, d, 0);
  chooseOther(q, d);
  assert.deepEqual(d.selected, []);
  assert.equal(isReady(q, d), false);
  d.otherText = "  DuckDB ";
  assert.deepEqual(answerFor(q, d).answer, "DuckDB");
});

test("text answers: short collapses whitespace, open keeps lines", () => {
  const d = initialDraft(short);
  d.text = "  billing \n  svc ";
  assert.equal(answerFor(short, d).answer, "billing svc");
  const o = initialDraft(open);
  o.text = "line 1\n  line 2\n\n";
  assert.equal(answerFor(open, o).answer, "line 1\n  line 2");
  o.text = "   ";
  assert.equal(isReady(open, o), false);
});

test("declining makes anything ready; isModified tracks the default", () => {
  const o = initialDraft(open);
  o.declined = true;
  assert.deepEqual(answerFor(open, o), { id: "d", status: "dismissed" });
  const d = initialDraft(single);
  assert.equal(isModified(single, d), false);
  choose(single, d, 0);
  assert.equal(isModified(single, d), true);
});

test("grouping, labels, ages", () => {
  const qs = [
    { id: "1", pane_id: "t2", agent: "codex", created_at: 5 },
    { id: "2", pane_id: "t1", created_at: 3 },
    { id: "3", pane_id: "t2", created_at: 1 },
  ];
  const g = groupByAgent(qs);
  assert.deepEqual(g.map((x) => [x.pane, x.agent, x.questions.map((q) => q.id)]), [["t2", "codex", ["3", "1"]], ["t1", "t1", ["2"]]]);
  assert.deepEqual([single, multi, short, open].map(kindLabel), ["pick one", "pick any", "short answer", "open answer"]);
  assert.deepEqual([0, 90e3, 2 * 3600e3, 3 * 86400e3].map((d) => age(1e9 - d, 1e9)), ["just now", "1m ago", "2h ago", "3d ago"]);
});

test("cli.json and replies", () => {
  assert.deepEqual(cliArgv('{"argv":["/usr/bin/python3","/x/bin/herdr-ask","--backend","core"]}')[1], "/x/bin/herdr-ask");
  assert.deepEqual(cliArgv(null), ["herdr-ask", "--backend", "core"]);
  assert.deepEqual(cliArgv("{bad"), ["herdr-ask", "--backend", "core"]);
  assert.deepEqual(parseReply({ code: 0, stdout: '{"sent":1}', stderr: "" }), { sent: 1 });
  assert.deepEqual(parseReply({ code: 1, stdout: '{"error":"no"}', stderr: "" }), { error: "no" });
  assert.deepEqual(parseReply({ code: 127, stdout: "", stderr: "not found\n" }), { error: "not found" });
});
