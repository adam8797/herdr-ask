from herdr_ask.inbox import Draft, InboxModel, render


def q(qid, type_, pane="w1:p1", t=0, **kw):
    base = {"id": qid, "type": type_, "question": f"Question {qid}?", "pane_id": pane,
            "created_at": t, "options": [], "multi": False, "allow_other": False, "default": None}
    base.update(kw)
    if base["options"] and isinstance(base["options"][0], str):
        base["options"] = [{"label": o, "description": None} for o in base["options"]]
    return base


def keys(model, *ks):
    for k in ks:
        for ch in ([k] if k in KEYNAMES else list(k)):
            model.handle(ch)


KEYNAMES = {"up", "down", "left", "right", "enter", "tab", "btab", "backspace", "delete",
            "ctrl-s", "ctrl-x", "ctrl-r", "ctrl-u", "home", "end"}


def test_defaults_prefill_and_count_as_ready():
    m = InboxModel()
    m.sync([
        q("a", "choice", options=["x", "y"], default="y"),
        q("b", "short", default="hello", t=1),
        q("c", "open", t=2),
    ])
    assert [d.q["id"] for d in m.ready()] == ["a", "b"]
    assert m.collect() == [("a", "answered", "y"), ("b", "answered", "hello")]


def test_choice_single_enter_selects_and_advances():
    m = InboxModel()
    m.sync([q("a", "choice", options=["x", "y", "z"]), q("b", "short", t=1)])
    keys(m, "down", "enter")
    assert m.drafts["a"].value() == "y"
    assert m.focused_id() == "b"
    keys(m, "btab", "3")
    assert m.drafts["a"].value() == "z"


def test_choice_multi_and_other():
    m = InboxModel()
    m.sync([q("a", "choice", options=["x", "y"], multi=True, allow_other=True)])
    keys(m, " ", "down", " ", "down")
    d = m.drafts["a"]
    assert d.on_other
    for ch in "my own":
        m.handle(ch)
    assert d.value() == ["x", "y", "my own"]
    keys(m, "ctrl-u")
    assert d.value() == ["x", "y"]


def test_other_default_and_single_select():
    m = InboxModel()
    m.sync([q("a", "choice", options=["x", "y"], allow_other=True, default="custom")])
    d = m.drafts["a"]
    assert d.on_other and d.value() == "custom"
    keys(m, "up", " ")
    assert d.value() == "y"


def test_text_editing_and_navigation():
    m = InboxModel()
    m.sync([q("a", "short"), q("b", "open", t=1), q("c", "short", t=2)])
    for ch in "helo":
        m.handle(ch)
    keys(m, "left", "l")
    assert m.drafts["a"].text == "hello"
    keys(m, "enter")  # short: next question
    assert m.focused_id() == "b"
    for ch in "one":
        m.handle(ch)
    keys(m, "enter")
    for ch in "two":
        m.handle(ch)
    assert m.drafts["b"].text == "one\ntwo"
    keys(m, "up")  # moves within the text, not out of the question
    assert m.focused_id() == "b" and m.drafts["b"].line_col() == (0, 3)
    keys(m, "up")  # at the top edge: previous question
    assert m.focused_id() == "a"


def test_decline_and_reset():
    m = InboxModel()
    m.sync([q("a", "short", default="d")])
    keys(m, "ctrl-x")
    assert m.collect() == [("a", "dismissed", None)]
    m.handle("z")  # typing un-declines
    assert m.collect() == [("a", "answered", "dz")]
    keys(m, "ctrl-r")
    assert m.collect() == [("a", "answered", "d")]


def test_sync_keeps_edits_and_focus():
    m = InboxModel()
    m.sync([q("a", "short"), q("b", "short", t=1), q("c", "short", t=2)])
    keys(m, "tab")
    m.handle("x")
    m.sync([q("b", "short", t=1), q("c", "short", t=2), q("d", "short", pane="w1:p2", t=3)])
    assert m.focused_id() == "b" and m.drafts["b"].text == "x"
    m.sync([q("c", "short", t=2), q("d", "short", pane="w1:p2", t=3)])
    assert m.focused_id() == "c"


def test_groups_by_agent_in_first_asked_order():
    m = InboxModel()
    m.sync([q("a", "short", pane="w1:p2", t=5), q("b", "short", pane="w1:p1", t=1),
            q("c", "short", pane="w1:p2", t=0)])
    assert m.order == ["c", "a", "b"]


def test_render_places_cursor_in_text():
    m = InboxModel()
    m.sync([q("a", "open", default="abc\nde", agent="claude")])
    rows, spans, cursor = render(m, 60, now=10)
    flat = ["".join(t for t, _ in r) for r in rows]
    assert flat[0].startswith("● claude")
    assert cursor is not None
    line = flat[cursor[0]]
    assert line[cursor[1] - 2: cursor[1]] == "de"
