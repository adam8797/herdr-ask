import pytest

from herdr_ask.questions import SpecError, delivery_message, normalize_spec


def test_infers_types():
    qs = normalize_spec({"questions": [
        {"question": "Which DB?", "options": ["Postgres", "SQLite"]},
        {"question": "Name?"},
        "Plain string question?",
        {"question": "Notes?", "type": "open-ended"},
    ]})
    assert [q["type"] for q in qs] == ["choice", "short", "short", "open"]
    assert qs[0]["options"][0] == {"label": "Postgres", "description": None}


def test_defaults_validated():
    q = normalize_spec({"question": "DB?", "options": ["a", "b"], "default": "b"})[0]
    assert q["default"] == "b"
    # Every choice question has "Other", so an unlisted default pre-fills it.
    q = normalize_spec({"question": "DB?", "options": ["a", "b"], "default": "c"})[0]
    assert q["default"] == "c" and q["allow_other"] is True
    q = normalize_spec({"question": "DB?", "options": ["a", "b"], "allow_other": False})[0]
    assert q["allow_other"] is True
    assert normalize_spec({"question": "Name?"})[0]["allow_other"] is False
    q = normalize_spec({"question": "Langs?", "options": ["a", "b"], "multiSelect": True, "default": ["a", "b"]})[0]
    assert q["multi"] and q["default"] == ["a", "b"]
    with pytest.raises(SpecError, match="several defaults"):
        normalize_spec({"question": "DB?", "options": ["a", "b"], "default": ["a", "b"]})


@pytest.mark.parametrize("spec,msg", [
    ({"question": ""}, "required"),
    ({"question": "x", "type": "choice", "options": ["only"]}, "at least 2"),
    ({"question": "x", "type": "short", "options": ["a", "b"]}, "only choice"),
    ({"question": "x", "options": ["a", "a"]}, "unique"),
    ({"question": "x", "type": "essay"}, "type must be"),
    ({"questions": []}, "at least one"),
])
def test_rejects_bad_specs(spec, msg):
    with pytest.raises(SpecError, match=msg):
        normalize_spec(spec)


def test_delivery_message_is_one_line_and_truncates():
    qs = [
        {"id": "q_1", "question": "Which DB?", "status": "answered", "answer": "Postgres"},
        {"id": "q_2", "question": "Notes?", "status": "answered", "answer": "line one\nline two"},
        {"id": "q_3", "question": "Skip?", "status": "dismissed", "answer": None},
        {"id": "q_4", "question": "Langs?", "status": "answered", "answer": ["Go", "Rust"]},
    ]
    msg = delivery_message(qs)
    assert "\n" not in msg
    assert msg.startswith("[herdr-ask] The user answered 4")
    assert 'q_1 (Which DB?): "Postgres"' in msg
    assert '"line one\\nline two"' in msg
    assert "declined" in msg and '"Go, Rust"' in msg

    long = [{"id": "q_9", "question": "Essay?", "status": "answered", "answer": "x" * 5000}]
    msg = delivery_message(long, max_chars=500)
    assert len(msg) <= 500 and "herdr-ask show q_9" in msg
