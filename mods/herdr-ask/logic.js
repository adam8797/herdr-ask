// Pure helpers for the herdr-ask inbox mod: no Herdr or GPUI imports, so they
// can be unit-tested outside the app.
//
// A draft is the person's in-progress answer to one question:
//   { selected: number[], otherSelected: boolean, otherText: string,
//     text: string, declined: boolean }
// (main.js keeps the text in InputState/TextareaState and passes the values in.)

/** The draft a question starts with: its default, pre-filled. */
export function initialDraft(q) {
  const d = { selected: [], otherSelected: false, otherText: "", text: "", declined: false };
  const dflt = q.default;
  if (q.type === "choice") {
    const labels = (q.options || []).map((o) => o.label);
    const values = Array.isArray(dflt) ? dflt : dflt ? [dflt] : [];
    for (const v of values) {
      const i = labels.indexOf(v);
      if (i >= 0) d.selected.push(i);
      else if (q.allow_other) {
        d.otherSelected = true;
        d.otherText = v;
      }
    }
  } else {
    d.text = dflt || "";
  }
  return d;
}

/** Click on option i. Single choice: it replaces any other pick. */
export function choose(q, d, i) {
  d.declined = false;
  if (q.multi) {
    d.selected = d.selected.includes(i) ? d.selected.filter((x) => x !== i) : [...d.selected, i].sort((a, b) => a - b);
  } else {
    d.selected = [i];
    d.otherSelected = false;
  }
  return d;
}

/** Click on (or type into) "Other". */
export function chooseOther(q, d, on = !d.otherSelected) {
  d.declined = false;
  d.otherSelected = on;
  if (on && !q.multi) d.selected = [];
  return d;
}

export function isReady(q, d) {
  if (d.declined) return true;
  if (q.type === "choice") {
    if (d.otherSelected && d.otherText.trim()) return true;
    return d.selected.length > 0 && (!d.otherSelected || Boolean(d.otherText.trim()));
  }
  return Boolean(d.text.trim());
}

/** What `herdr-ask gui submit` takes for this question, or null if not ready. */
export function answerFor(q, d) {
  if (!isReady(q, d)) return null;
  if (d.declined) return { id: q.id, status: "dismissed" };
  if (q.type === "choice") {
    const values = d.selected.map((i) => q.options[i].label);
    if (d.otherSelected && d.otherText.trim()) values.push(d.otherText.trim());
    return { id: q.id, status: "answered", answer: q.multi ? values : values[0] };
  }
  return { id: q.id, status: "answered", answer: q.type === "short" ? d.text.trim().replace(/\s+/g, " ") : d.text.replace(/\s+$/, "") };
}

/** True when the draft differs from the agent's default. */
export function isModified(q, d) {
  const a = initialDraft(q);
  const same = (x, y) => x.length === y.length && x.every((v, i) => v === y[i]);
  return d.declined !== a.declined || !same(d.selected, a.selected) || d.otherSelected !== a.otherSelected
    || d.otherText !== a.otherText || d.text !== a.text;
}

/** Questions grouped by the agent that asked, agents in order of their first question. */
export function groupByAgent(questions) {
  const groups = new Map();
  const sorted = [...questions].sort((a, b) => (a.created_at - b.created_at) || ((a.seq || 0) - (b.seq || 0)));
  for (const q of sorted) {
    if (!groups.has(q.pane_id)) groups.set(q.pane_id, { pane: q.pane_id, agent: q.agent || q.pane_id, questions: [] });
    const g = groups.get(q.pane_id);
    if (g.agent === g.pane && q.agent) g.agent = q.agent;
    g.questions.push(q);
  }
  return [...groups.values()];
}

export function kindLabel(q) {
  if (q.type === "choice") return q.multi ? "pick any" : "pick one";
  return q.type === "short" ? "short answer" : "open answer";
}

export function age(ms, now) {
  const s = Math.max(0, Math.floor((now - ms) / 1000));
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

/** The command line from cli.json (written by `herdr-ask install-desktop`). */
export function cliArgv(text) {
  try {
    const argv = JSON.parse(text || "null")?.argv;
    if (Array.isArray(argv) && argv.length && argv.every((a) => typeof a === "string")) return argv;
  } catch (_e) { /* fall through */ }
  return ["herdr-ask", "--backend", "core"];
}

/** Parses a `herdr-ask gui` reply; failures become { error }. */
export function parseReply(r) {
  try {
    const out = JSON.parse(r.stdout);
    if (out && typeof out === "object") return out;
  } catch (_e) { /* fall through */ }
  return { error: (r.stderr || r.stdout || `exit ${r.code}`).trim().slice(0, 300) };
}
