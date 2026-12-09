// herdr-ask inbox for the Herdr desktop app: open questions from the agents in
// this space, answered in place. One pane per space; it closes itself when
// nothing is left to answer.
//
// The queue lives in herdr-ask (Python), shared with the terminal version.
// This mod only draws it and calls `herdr-ask gui list|submit|release`.
import { View, div } from "gpui-kit";
import { v_flex, h_flex, InputState, Input, TextareaState, Textarea } from "gpui-base";
import {
  exec, readTextFile, appHome, props, spaces, panes, agents, run, theme, notify, watchFolder, checking,
} from "herdr";
import {
  initialDraft, choose, chooseOther, isReady, answerFor, isModified, groupByAgent, kindLabel, age,
  cliArgv, parseReply,
} from "./logic.js";

const MOD = "herdr-ask";
const CLOSE_DELAY = 1200; // ms the "sent" message shows before the pane closes
const POLL = 5000;        // fallback refresh, and how the pane tells herdr-ask it's alive

export default class Inbox extends View {
  init(_props, cx) {
    this.questions = [];
    this.drafts = new Map(); // id -> { values, input, other }
    this.message = "";
    this.error = "";
    this.sending = false;
    this.loaded = false;
    this.closing = false;
    this.inbox = null;
    this.store = null;
    this.argv = null;
    this.handle = cx.focus_handle();
    if (checking()) return; // `herdr-app check`: render the empty state only
    cx.spawn(async (cx) => {
      this.argv = cliArgv(await readTextFile(`${appHome()}/mods/${MOD}/cli.json`).catch(() => null));
      await this.refresh(cx);
      // Re-read whenever herdr-ask's state folder changes.
      while (this.store && !this.gone) {
        try {
          this.watch = watchFolder(this.store);
          await this.watch;
        } catch (_e) {
          return; // too many watches: the timer below still refreshes
        }
        if (this.gone) return;
        await this.refresh(cx);
      }
    });
    cx.timer.every(POLL, (cx) => { this.refresh(cx); });
  }

  async close(_cx) {
    this.gone = true;
    this.watch?.cancel();
  }

  space() {
    return props()?.space ?? spaces().find((s) => s.active)?.id ?? null;
  }

  async cli(args) {
    if (!this.argv) return { error: "starting" };
    try {
      return parseReply(await exec(this.argv[0], [...this.argv.slice(1), ...args], { timeout: 60000 }));
    } catch (e) {
      return { error: `could not run ${this.argv[0]}: ${e?.message ?? e}. Run \`herdr-ask install-desktop\` again.` };
    }
  }

  // --- data ---------------------------------------------------------------

  async refresh(cx) {
    const space = this.space();
    if (!space || this.gone) return;
    if (this.refreshing) { this.again = true; return; }
    this.refreshing = true;
    try {
      do {
        this.again = false;
        const out = await this.cli(["gui", "list", "--space", space]);
        if (out.error) {
          this.error = out.error;
        } else {
          this.error = "";
          this.store = out.store;
          this.inbox = out.inbox;
          this.apply(out.questions || [], cx);
        }
      } while (this.again);
    } finally {
      this.refreshing = false;
    }
    this.loaded = true;
    this.maybeClose(cx);
    cx.notify();
  }

  apply(questions, cx) {
    const ids = new Set(questions.map((q) => q.id));
    for (const [id, d] of this.drafts) {
      if (!ids.has(id)) {
        d.input?.release();
        d.other?.release();
        this.drafts.delete(id);
      }
    }
    const fresh = questions.filter((q) => !this.drafts.has(q.id));
    for (const q of fresh) this.drafts.set(q.id, this.makeDraft(q));
    if (fresh.length && this.loaded) {
      const q = fresh[0];
      notify({
        title: `${q.agent || q.pane_id} has a question`,
        body: q.question + (fresh.length > 1 ? ` (+${fresh.length - 1} more)` : ""),
        level: "info",
        action: this.inbox?.pane ? { name: "pane.focus", args: { pane: this.inbox.pane } } : undefined,
      });
    }
    this.questions = questions;
    if (questions.length) this.closing = false;
  }

  makeDraft(q) {
    const values = initialDraft(q);
    const d = { values, input: null, other: null };
    const changed = (fn) => (_e, cx) => { fn(); cx.notify(); };
    if (q.type === "short") {
      d.input = InputState.new({ value: values.text, placeholder: "Type an answer" });
      d.input.on("change", changed(() => { values.text = d.input.value(); values.declined = false; }));
    } else if (q.type === "open") {
      d.input = TextareaState.new({ value: values.text, placeholder: "Type an answer", rows: 3 });
      d.input.set_auto_grow(3, 12);
      d.input.on("change", changed(() => { values.text = d.input.value(); values.declined = false; }));
    } else if (q.allow_other) {
      d.other = InputState.new({ value: values.otherText, placeholder: "Your own answer" });
      d.other.on("change", changed(() => {
        values.otherText = d.other.value();
        if (values.otherText.trim() && !values.otherSelected) chooseOther(q, values, true);
      }));
    }
    return d;
  }

  reset(q, d) {
    Object.assign(d.values, initialDraft(q)); // in place: the input callbacks hold this object
    d.input?.set_value(d.values.text);
    d.other?.set_value(d.values.otherText);
  }

  ready() {
    return this.questions.filter((q) => isReady(q, this.drafts.get(q.id).values));
  }

  submit(cx) {
    if (this.sending) return;
    const answers = this.ready().map((q) => answerFor(q, this.drafts.get(q.id).values));
    if (!answers.length) {
      this.message = "Nothing to send yet: answer or decline a question first.";
      cx.notify();
      return;
    }
    this.sending = true;
    this.message = "Sending…";
    cx.notify();
    cx.spawn(async (cx) => {
      const out = await this.cli(["gui", "submit", "--space", this.space(), "--answers", JSON.stringify(answers)]);
      this.sending = false;
      if (out.error) {
        this.message = `Not sent: ${out.error}`;
      } else {
        const s = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
        this.message = `Sent ${s(out.sent, "answer")} to ${s(out.agents, "agent")}.`
          + (out.deferred ? " Busy agents get theirs when they finish." : "");
      }
      await this.refresh(cx);
    });
  }

  maybeClose(cx) {
    if (!this.loaded || this.questions.length || this.closing || this.error) return;
    this.closing = true;
    cx.timer.after(CLOSE_DELAY, (cx) => {
      cx.spawn(async (cx) => {
        if (!this.closing || this.gone) return;
        const out = await this.cli(["gui", "release", "--space", this.space()]);
        if (!out.released) {
          this.closing = false;
          await this.refresh(cx);
          return;
        }
        this.closeOwnPane(out);
      });
    });
  }

  closeOwnPane(rec) {
    if (rec.tab) return run("tab.close", { id: rec.tab });
    if (rec.pane) return run("pane.close", { pane: rec.pane });
    // Opened by hand (command palette): close this mod's panes in this space.
    const space = spaces().find((s) => s.id === this.space());
    const tabs = new Set((space?.tabs ?? []).map((t) => t.id));
    for (const p of panes()) if (p.mod === MOD && tabs.has(p.tab)) run("pane.close", { pane: p.pane });
  }

  key(e, cx) {
    if (e.keystroke === "cmd-enter" || e.keystroke === "cmd-s") {
      cx.stop_propagation();
      this.submit(cx);
    }
  }

  // --- drawing ----------------------------------------------------------------

  render(_cx) {
    // theme() is typed Record<string, string>; its values are "#rrggbb" colors.
    const t = /** @type {Record<string, `#${string}`>} */ (theme());
    const ready = this.ready().length;
    const n = this.questions.length;
    const root = v_flex().id("herdr-ask").track_focus(this.handle).on_key_down((e, cx) => this.key(e, cx))
      .size_full().bg(t.surface).text_color(t.foreground).text_size(13);

    const bar = h_flex().px(14).py(9).gap(10).items_center().border_b_1().border_color(t.border).bg(t.chrome)
      // The pane's own title bar already says "Agent questions".
      .child(div().text_color(t.muted).text_size(12).child(n ? `${n} open${ready ? ` · ${ready} ready` : ""}` : ""))
      .child(div().flex_1())
      .when(n > 0, (el) => el
        .child(div().text_color(t.dim).text_size(11).child("⌘↵"))
        .child(this.button("hq-send", this.sending ? "Sending…" : ready ? `Send ${ready}` : "Send", ready > 0, t,
          (_e, cx) => this.submit(cx))));

    if (!n) {
      const text = this.error ? `herdr-ask: ${this.error}` : this.loaded ? (this.message || "No questions waiting.") : "Loading…";
      return root.child(bar).child(v_flex().flex_1().items_center().justify_center().p(20)
        .child(div().text_color(this.error ? t.blocked : t.muted).child(text)));
    }

    const now = Date.now();
    const list = v_flex().id("hq-list").flex_1().min_h(0).overflow_y_scrollbar().p(14).gap(18)
      .children(groupByAgent(this.questions).map((g) => this.group(g, t, now)));
    return root.child(bar).child(list)
      .when(Boolean(this.message || this.error), (el) => el.child(
        div().px(14).py(7).border_t_1().border_color(t.border).text_size(12)
          .text_color(this.error ? t.blocked : t.muted).child(this.error || this.message)));
  }

  group(g, t, now) {
    const status = agents().find((a) => a.address === g.pane)?.status;
    const first = g.questions[0];
    return v_flex().gap(10)
      .child(h_flex().gap(7).items_center()
        .child(div().w(8).h(8).rounded(4).bg(t[status] ?? t.dim))
        .child(div().font_semibold().child(g.agent))
        .child(div().text_color(t.dim).text_size(12)
          .child(`${g.agent === g.pane ? "" : `${g.pane} · `}${status ? `${status} · ` : ""}asked ${age(first.created_at * 1000, now)}`)))
      .children(g.questions.map((q) => this.card(q, t)));
  }

  card(q, t) {
    const d = this.drafts.get(q.id);
    const v = d.values;
    const ok = isReady(q, v);
    const state = v.declined ? ["declined", t.blocked] : ok ? ["✓ ready", t.done] : null;
    const head = h_flex().gap(8).items_start()
      .child(v_flex().flex_1().gap(3)
        .child(h_flex().gap(6).items_center()
          .when(Boolean(q.header), (el) => el.child(div().px(6).rounded(4).bg(t.raised).text_size(11)
            .text_color(t.muted).child(q.header)))
          .child(div().text_size(11).text_color(t.dim).child(kindLabel(q))))
        .child(div().font_semibold().text_size(13.5).child(q.question)))
      .when(Boolean(state), (el) => el.child(div().text_size(11.5).text_color(state[1]).child(state[0])));

    let body;
    if (q.type === "choice") {
      body = v_flex().gap(2).children(q.options.map((o, i) => this.option(q, v, i, o, t)))
        .when(Boolean(d.other), (el) => el.child(this.otherRow(q, d, t)));
    } else if (q.type === "short") {
      body = Input.new(d.input).h(32).px(10).rounded(7).border_1().border_color(t.input).bg(t.background);
    } else {
      body = Textarea.new(d.input).px(10).py(6).rounded(7).border_1().border_color(t.input).bg(t.background);
    }

    const actions = h_flex().gap(14).text_size(11.5)
      .child(this.link(`hq-decline-${q.id}`, v.declined ? "Answer instead" : "Decline", t,
        (_e, cx) => { v.declined = !v.declined; cx.notify(); }))
      .when(q.default != null && isModified(q, v), (el) => el.child(
        this.link(`hq-reset-${q.id}`, "Use suggested answer", t, (_e, cx) => { this.reset(q, d); cx.notify(); })));

    return v_flex().id(`hq-${q.id}`).gap(10).p(12).rounded(10).border_1()
      .border_color(ok && !v.declined ? t.accent : t.border).bg(t.background)
      .child(head)
      .when(Boolean(q.details), (el) => el.child(div().text_size(12).text_color(t.muted).child(q.details)))
      .child(v.declined ? body.opacity(0.45) : body)
      .child(actions);
  }

  option(q, v, i, o, t) {
    const sel = v.selected.includes(i);
    return h_flex().id(`hq-${q.id}-${i}`).gap(9).items_start().px(8).py(6).rounded(7).cursor_pointer()
      .when(sel, (el) => el.bg(t.selected)).hover((s) => s.bg(t.hover))
      .on_click((_e, cx) => { choose(q, v, i); cx.notify(); })
      .child(this.mark(sel, q.multi, t))
      .child(v_flex().flex_1().gap(1)
        .child(div().when(sel, (el) => el.font_medium()).child(o.label))
        .when(Boolean(o.description), (el) => el.child(div().text_size(12).text_color(t.dim).child(o.description))));
  }

  otherRow(q, d, t) {
    const v = d.values;
    return h_flex().gap(9).items_center().px(8).py(4)
      .child(h_flex().id(`hq-${q.id}-other`).gap(9).items_center().cursor_pointer()
        .on_click((_e, cx) => { chooseOther(q, v); if (v.otherSelected) d.other.focus(); cx.notify(); })
        .child(this.mark(v.otherSelected, q.multi, t))
        .child(div().text_color(t.muted).child("Other")))
      .child(Input.new(d.other).flex_1().h(30).px(8).rounded(6).border_1()
        .border_color(v.otherSelected ? t.accent : t.input).bg(t.surface));
  }

  mark(on, multi, t) {
    // h_flex, not div: centering only applies to a flex container.
    const box = h_flex().mt(2).w(16).h(16).flex_none().items_center().justify_center().border_1()
      .border_color(on ? t.accent : t.input).bg(on && multi ? t.accent : t.background);
    if (multi) return h_flex().child(box.rounded(4).text_size(12).font_semibold().text_color(t.accent_foreground).child(on ? "✓" : ""));
    return h_flex().child(box.rounded(8).when(on, (el) => el.child(div().w(8).h(8).rounded(4).bg(t.accent))));
  }

  button(id, text, primary, t, onClick) {
    return h_flex().id(id).h(28).px(12).items_center().rounded(7).border_1()
      .border_color(primary ? t.solid : t.input).bg(primary ? t.solid : t.raised)
      .text_color(primary ? t.solid_foreground : t.muted).text_size(12.5).font_medium().cursor_pointer()
      .hover((s) => s.opacity(0.88)).on_click(onClick).child(text);
  }

  link(id, text, t, onClick) {
    return div().id(id).text_color(t.dim).cursor_pointer().hover((s) => s.text_color(t.foreground))
      .on_click(onClick).child(text);
  }
}
