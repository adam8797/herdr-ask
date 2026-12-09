"""Validating question specs from agents and formatting answers for them."""
from __future__ import annotations

import json

TYPES = ("choice", "short", "open")
_TYPE_ALIASES = {
    "choice": "choice", "multiple_choice": "choice", "multiple-choice": "choice",
    "select": "choice", "mc": "choice",
    "short": "short", "short_answer": "short", "short-answer": "short", "text": "short",
    "open": "open", "open_ended": "open", "open-ended": "open", "long": "open", "paragraph": "open",
}
MAX_QUESTIONS = 10
MAX_OPTIONS = 20


class SpecError(ValueError):
    pass


def _str(v, field, required=False, limit=4000):
    if v is None or v == "":
        if required:
            raise SpecError(f"'{field}' is required")
        return None
    if not isinstance(v, str):
        raise SpecError(f"'{field}' must be a string")
    v = v.strip()
    if len(v) > limit:
        raise SpecError(f"'{field}' is longer than {limit} characters")
    return v


def normalize_question(raw, n: int) -> dict:
    where = f"question {n}"
    if isinstance(raw, str):
        raw = {"question": raw}
    if not isinstance(raw, dict):
        raise SpecError(f"{where}: must be an object or a string")
    text = _str(raw.get("question") or raw.get("text") or raw.get("prompt"), f"{where}.question", True)

    options = []
    for i, o in enumerate(raw.get("options") or raw.get("choices") or []):
        if isinstance(o, str):
            o = {"label": o}
        if not isinstance(o, dict):
            raise SpecError(f"{where}: option {i + 1} must be a string or {{label, description}}")
        label = _str(o.get("label"), f"{where}.options[{i}].label", True, 200)
        options.append({"label": label, "description": _str(o.get("description"), "description", limit=500)})
    if len(options) > MAX_OPTIONS:
        raise SpecError(f"{where}: at most {MAX_OPTIONS} options")
    labels = [o["label"] for o in options]
    if len(set(labels)) != len(labels):
        raise SpecError(f"{where}: option labels must be unique")

    qtype = raw.get("type")
    if qtype is None:
        qtype = "choice" if options else "short"
    qtype = _TYPE_ALIASES.get(str(qtype).lower().strip())
    if qtype is None:
        raise SpecError(f"{where}: type must be one of {', '.join(TYPES)}")
    if qtype == "choice" and len(options) < 2:
        raise SpecError(f"{where}: a choice question needs at least 2 options")
    if qtype != "choice" and options:
        raise SpecError(f"{where}: only choice questions take options")

    multi = bool(raw.get("multi", raw.get("multi_select", raw.get("multiSelect", False))))
    allow_other = bool(raw.get("allow_other", raw.get("allowOther", False)))

    default = raw.get("default")
    if default in ("", []):
        default = None
    if default is not None:
        if qtype == "choice":
            values = default if isinstance(default, list) else [default]
            if not all(isinstance(v, str) for v in values):
                raise SpecError(f"{where}: default must be an option label or a list of labels")
            if len(values) > 1 and not multi:
                raise SpecError(f"{where}: only multi-select questions take several defaults")
            unknown = [v for v in values if v not in labels]
            if unknown and not allow_other:
                raise SpecError(f"{where}: default {unknown[0]!r} is not one of the options")
            if len(unknown) > 1:
                raise SpecError(f"{where}: at most one default can be an 'other' answer")
            default = values if multi else values[0]
        else:
            default = _str(default, f"{where}.default")

    return {
        "type": qtype,
        "question": text,
        "header": _str(raw.get("header"), f"{where}.header", limit=40),
        "details": _str(raw.get("details") or raw.get("context"), f"{where}.details"),
        "options": options,
        "multi": multi if qtype == "choice" else False,
        "allow_other": allow_other if qtype == "choice" else False,
        "default": default,
    }


def normalize_spec(spec) -> list[dict]:
    """Accepts {"questions": [...]}, a list of questions, or one question."""
    if isinstance(spec, dict) and "questions" in spec:
        items = spec["questions"]
    elif isinstance(spec, list):
        items = spec
    else:
        items = [spec]
    if not isinstance(items, list) or not items:
        raise SpecError("provide at least one question")
    if len(items) > MAX_QUESTIONS:
        raise SpecError(f"at most {MAX_QUESTIONS} questions per call")
    return [normalize_question(q, i + 1) for i, q in enumerate(items)]


# --- answers ----------------------------------------------------------------

def answer_text(q: dict) -> str:
    if q.get("status") == "dismissed":
        return "(the user declined to answer)"
    if q.get("status") == "cancelled":
        return "(withdrawn)"
    if q.get("status") != "answered":
        return "(not answered yet)"
    a = q.get("answer")
    if isinstance(a, list):
        return ", ".join(a) if a else "(nothing selected)"
    return a if isinstance(a, str) else json.dumps(a)


def answer_record(q: dict) -> dict:
    """The JSON an agent gets back for one question."""
    rec = {
        "id": q["id"],
        "question": q["question"],
        "status": q["status"],
        "answer": q.get("answer") if q.get("status") == "answered" else None,
    }
    if q.get("type") == "choice" and q.get("status") == "answered":
        labels = {o["label"] for o in q.get("options", [])}
        values = q["answer"] if isinstance(q["answer"], list) else [q["answer"]]
        others = [v for v in values if v not in labels]
        if others:
            rec["other"] = others[0]
    return rec


def _short(text: str, n: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def delivery_message(questions: list[dict], max_chars: int = 2000) -> str:
    """One line typed into the agent's input when the user has answered.

    It is a single line because some agent UIs submit on the first newline.
    Line breaks inside answers are escaped as \\n by json.dumps.
    """
    n = len(questions)
    head = f"[herdr-ask] The user answered {n} of your queued question{'s' if n != 1 else ''}: "
    tail = " (These answer questions you asked earlier with herdr-ask; continue accordingly.)"
    parts = []
    for q in questions:
        label = f"{q['id']} ({_short(q['question'], 70)})"
        if q.get("status") == "answered":
            a = q.get("answer")
            value = json.dumps(a if isinstance(a, str) else ", ".join(a), ensure_ascii=False)
            parts.append(f"{label}: {value}")
        else:
            parts.append(f"{label}: {answer_text(q)}")
    body = "; ".join(parts)
    budget = max_chars - len(head) - len(tail)
    if len(body) > budget:
        ids = " ".join(q["id"] for q in questions)
        more = f" … [truncated; run `herdr-ask show {ids}` for the full answers]"
        body = body[: max(0, budget - len(more))] + more
    return head + body + tail


def human_summary(questions: list[dict]) -> str:
    lines = []
    for q in questions:
        lines.append(f"{q['id']}  [{q['status']}]  {q['question']}")
        if q.get("status") in ("answered", "dismissed", "cancelled"):
            for i, line in enumerate(answer_text(q).splitlines() or [""]):
                lines.append(("    → " if i == 0 else "      ") + line)
    return "\n".join(lines)
