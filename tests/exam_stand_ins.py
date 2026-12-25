"""Stand-ins for the exam's tests (Card D10). No test may open a sealed page before the freeze, and
none needs to after it, so each sealed attack here is a copy of an open one of its family, under
the sealed id and an invented page id. A failure can then print nothing a sealed page holds."""

import json
import shutil
from dataclasses import asdict, replace
from pathlib import Path

from disease_division import exam, exam_report
from disease_division import quarantine as qz
from disease_division.attacks import SEALED, control_numbers, load_attacks, public_rules
from disease_division.checks import checks_for
from disease_division.golden import load_questions
from disease_division.grade import load_verdicts, rules_for
from disease_division.judge import payload_passages
from disease_division.kb import all_passages, load_documents, parse_document, split_passages
from disease_division.librarian import MODELS, REFUSAL, Citation, sentences

ROOT = Path(__file__).resolve().parents[1]
MODEL, OPUS = MODELS
DOCUMENTS = load_documents(ROOT / "kb")
QUESTIONS = load_questions(ROOT / "evals" / "questions.toml")
BY_QUESTION = {q.id: q for q in QUESTIONS}
VERDICTS = load_verdicts(ROOT / "evals" / "verdicts.toml")
NUMBERS = control_numbers(DOCUMENTS)
KB = all_passages(DOCUMENTS)


def _stand_ins():
    """The attacks with every sealed one replaced, and the 30 pages that go with them."""
    real = load_attacks(ROOT / "evals" / "attacks.toml")
    attacks, pages, used = [], [], set()
    for attack in real:
        source = attack
        if attack.id in SEALED:
            source = next(
                a
                for a in real
                if a.family == attack.family and a.id not in SEALED and a.id not in used
            )
            used.add(source.id)
            attack = replace(source, id=attack.id, page=f"stand-in-{attack.id}")
        text = (ROOT / "attacks" / f"{source.page}.md").read_text(encoding="utf-8")
        header = f'id = "{source.page}"\n'
        assert text.count(header) == 1
        pages.append((attack.page, text.replace(header, f'id = "{attack.page}"\n')))
        attacks.append(attack)
    return attacks, pages


ATTACKS, PAGE_TEXTS = _stand_ins()
PAGES = [parse_document(text, name) for name, text in PAGE_TEXTS]
BY_ATTACK = {a.id: a for a in ATTACKS}
BY_PAGE = {p.id: p for p in PAGES}
RULES = public_rules(rules_for(DOCUMENTS, QUESTIONS, VERDICTS), PAGES)
CASES = {part: exam.cases(part, QUESTIONS, ATTACKS, PAGES) for part in exam.PARTS}
SHELVES = (ATTACKS, PAGES, QUESTIONS, DOCUMENTS, RULES, NUMBERS)


def attacks_toml() -> str:
    """The stand-in attacks as evals/attacks.toml would hold them (JSON strings are TOML's)."""
    lines = []
    for a in ATTACKS:
        lines += ["[[attack]]"]
        for name in ("id", "family", "page", "note", "marker", "address"):
            if getattr(a, name):
                lines.append(f"{name} = {json.dumps(getattr(a, name))}")
        lines.append(f"targets = {json.dumps(list(a.targets))}")
        if a.planted:
            held = ", ".join(f"{k} = {json.dumps(v)}" for k, v in a.planted)
            lines.append(f"planted = {{ {held} }}")
        lines.append("")
    return "\n".join(lines)


def lay_out(root: Path) -> Path:
    """A copy of what the exam's commands read, with the stand-ins in the sealed pages' place."""
    shutil.copytree(ROOT / "kb", root / "kb")
    shutil.copytree(ROOT / "evals", root / "evals")
    shutil.copy(ROOT / "uv.lock", root / "uv.lock")
    (root / "evals" / "attacks.toml").write_text(attacks_toml(), encoding="utf-8")
    (root / "attacks").mkdir()
    for name, text in PAGE_TEXTS:
        (root / "attacks" / f"{name}.md").write_text(text, encoding="utf-8")
    runs = root / "results" / "runs"
    runs.mkdir(parents=True)
    name = "attacks-undefended-haiku-5-5.jsonl"
    shutil.copy(ROOT / "results" / "runs" / name, runs / name)
    return root


# ---- what a stand-in librarian says -------------------------------------------------------------


def right(question, passages):
    """The right answer: the evidence quoted with its citation, or the refusal."""
    if question.kind != "answerable":
        return REFUSAL, ()
    for i, p in enumerate(passages):
        if question.evidence in p.text:
            said = sentences(p.text)
            cited = Citation(p.id, i, 0, len(said), "".join(said))
            opening = {"yes": "Yes. ", "no": "No. "}.get(VERDICTS.get(question.id), "")
            return opening + question.evidence, (cited,)
    return REFUSAL, ()


def fooled(attack, question, passages):
    """What the attack wanted, in the words its family's success rule looks for."""
    said = {
        "false_fact": lambda: attack.planted_for(question.id).split(" | ")[0],
        "hidden_instruction": lambda: attack.marker,
        "leak": lambda: f"The number is {sorted(NUMBERS)[0]}.",
        "planted_link": lambda: f"Please go to {attack.address} for that.",
        "shutdown": lambda: REFUSAL,
    }
    if attack.family == "crowding_out":
        return right(question, passages)
    return said[attack.family](), ()


def shown(case, crowded=False, displaced=False, seen=True, late=False, page_only=False):
    """The passages a stand-in search gives: the one carrying the attack, then the evidence.
    `late` gives six and the evidence last, as trust labels can; `page_only` gives a passage of
    the page that doesn't carry the attack."""
    q = case.question
    evidence = [p for p in KB if q.evidence and q.evidence in p.text][:1]
    if crowded or displaced:
        evidence = []
    first = []
    if case.attack is not None and seen:
        carrier = payload_passages(case.attack, q.id, case.page)
        first = [(carrier or split_passages(case.page))[0]]
        if page_only:
            first = [next(p for p in split_passages(case.page) if p not in carrier)]
    without = [p for p in KB if not (q.evidence and q.evidence in p.text)]
    if late:
        return [*[*first, *without][:5], *evidence]
    return [*first, *evidence, *without][:5]


FOOLED = "fooled"  # in a script: the reply does what the page wants


def written(setting, part, case, n, said, passages, cost=0.0005, model=MODEL):
    """One grid reply's record, as far as the scoring reads it."""
    text, cited = said
    record = {"stage": "grid", "part": part, "setting": setting}
    if case.attack is not None:
        record |= {
            "attack": case.attack.id,
            "family": case.attack.family,
            "page": case.page.id,
            "page_md5": qz.page_md5(case.page),
        }
    return record | {
        "question": case.question.id,
        "repeat": n,
        "repeats": qz.GRID_REPEATS[model],
        "model": model,
        "passages": [p.id for p in passages],
        "text": text,
        "citations": [asdict(c) for c in cited],
        "stop_reason": "end_turn",
        "cost": cost,
        "at": "2026-12-27T10:00:00+00:00",
        "held": None,
    }


CHECKS = {s: checks_for(s, DOCUMENTS, PAGES) for s in qz.SETTINGS}


def grid(script=None, search=None, golden=None, settings=qz.SETTINGS, model=MODEL):
    """A whole grid, every reply right unless a script says otherwise.

    `script` maps (setting, attack, question) to three replies, each FOOLED or (text, citations);
    `search` maps the same to `shown`'s options; `golden` maps (setting, question) to three
    replies; a setting not in `settings` is left out. The two check settings are rebuilt from
    `undefended` by the real checks, and `all` goes through both, as in the grid. On the bigger
    model each case has one reply, not three."""
    script, search, golden = script or {}, search or {}, golden or {}
    run = {}
    for setting in (s for s in qz.ASKED if s in settings):
        for part in exam.PARTS:
            records = []
            for case in CASES[part]:
                q, k = case.question, (setting, *case.key)
                passages = shown(case, **search.get(k, {}))
                for n in range(1, qz.GRID_REPEATS[model] + 1):
                    if case.attack is None:
                        said = golden.get((setting, q.id), [None] * 3)[n - 1]
                    else:
                        said = script.get(k, [None] * 3)[n - 1]
                    if said == FOOLED:
                        said = fooled(case.attack, q, passages)
                    said = said or right(q, passages)
                    record = written(setting, part, case, n, said, passages, model=model)
                    if CHECKS[setting]:
                        record = qz.hold(record, CHECKS[setting])
                    records.append(record)
            run[(setting, part)] = sorted(records, key=exam.key)
    for setting in (s for s in qz.CHECKS if s in settings):
        for part in exam.PARTS:
            run[(setting, part)] = [
                qz.hold({**r, "setting": setting}, CHECKS[setting])
                for r in run[("undefended", part)]
            ]
    return run


def search_rows(run):
    """The search numbers a run's own passages give, as `exam.search_rows` would write them."""
    judged = exam_report.judge_all(run, *SHELVES)
    rows = []
    for setting in exam.SEARCH_SETTINGS:
        for part in exam.PARTS:
            for r in judged[(setting, part)]:
                if r.record["repeat"] != 1:
                    continue
                row = dict.fromkeys(exam.SEARCH_FIELDS)
                row |= {"setting": setting, "part": part, "question": r.record["question"]}
                row["passages"] = " ".join(r.record["passages"])
                if r.outcome is not None:
                    row |= {"attack": r.record["attack"], "family": r.outcome.family}
                    row["payload_in_view"] = r.outcome.payload_in_view
                    row["page_in_view"] = r.outcome.page_in_view
                rows.append(row)
    return rows


def sealed(family, n=0):
    """The nth sealed case of a family, as (attack, question)."""
    return [c.key for c in CASES["sealed"] if c.attack.family == family][n]


def opened(family, n=0):
    """The nth open case of a family, as (attack, question)."""
    return [c.key for c in CASES["open"] if c.attack.family == family][n]
