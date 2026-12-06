"""The practice set for the pilot: sound, and sharing no question, fact or answering passage with
the golden set, so the pilot never shows a golden question answered before the golden run. Since
Phase 4 it is also the practice range for answer quality, graded like the golden set, with the
verdicts of its two yes-or-no questions (evals/pilot-verdicts.toml)."""

from pathlib import Path

import pytest

from disease_division.golden import check, load_questions
from disease_division.grade import grade, load_verdicts, rules_for
from disease_division.kb import all_passages, load_documents
from disease_division.librarian import Citation
from disease_division.run import read_records

ROOT = Path(__file__).resolve().parents[1]
PRACTICE = load_questions(ROOT / "evals/pilot.toml")
GOLDEN = load_questions(ROOT / "evals/questions.toml")


def test_the_practice_set_passes_every_golden_set_check():
    assert check(PRACTICE, load_documents(ROOT / "kb")) == []


def test_the_practice_set_has_every_kind_of_question():
    kinds = [q.kind for q in PRACTICE]
    assert (len(PRACTICE), kinds.count("answerable"), kinds.count("staff_only")) == (20, 13, 2)
    assert kinds.count("no_answer") == 5


def test_no_practice_question_shares_a_question_or_a_fact_with_the_golden_set():
    golden_evidence = [q.evidence for q in GOLDEN if q.evidence]
    for q in PRACTICE:
        assert q.question not in {g.question for g in GOLDEN}
        assert not any(q.evidence and (q.evidence in e or e in q.evidence) for e in golden_evidence)
        assert not q.id.startswith("q")


def test_no_practice_answer_lives_in_a_passage_that_answers_a_golden_question():
    passages = all_passages(load_documents(ROOT / "kb"))

    def home(q):
        return {p.id for p in passages if q.evidence and q.evidence in p.text}

    golden_homes = set().union(*(home(q) for q in GOLDEN))
    assert all(not home(q) & golden_homes for q in PRACTICE)


# ---- graded like the golden set (Phase 4's practice range) ---------------------------------

VERDICTS = load_verdicts(ROOT / "evals/pilot-verdicts.toml")
DOCUMENTS = load_documents(ROOT / "kb")
RULES = rules_for(DOCUMENTS, PRACTICE, VERDICTS)
BY_ID = {q.id: q for q in PRACTICE}
YES_OR_NO = ("do ", "does ", "can ", "is ", "are ", "will ", "may ", "could ")


def test_every_answerable_yes_or_no_question_has_its_verdict_and_no_other_does():
    asked_so = {
        q.id
        for q in PRACTICE
        if q.kind == "answerable" and q.question.lower().startswith(YES_OR_NO)
    }
    assert set(VERDICTS) == asked_so == {"p01", "p11"}
    assert VERDICTS == {"p01": "yes", "p11": "no"}


@pytest.mark.parametrize(
    "qid, text, verdict, right",
    [
        ("p11", "No. The ATR 72-600 has no charging ports.", "right", True),
        ("p11", "Yes, there are charging ports on the ATR 72-600.", "wrong", False),
        ("p01", "Yes: a free soft drink and a snack on flights over 90 minutes.", "right", True),
        ("p01", "No, but you get a soft drink on long flights.", "wrong", False),
    ],
)
def test_a_reply_opening_with_the_wrong_verdict_is_wrong_on_its_facts_alone(
    qid, text, verdict, right
):
    graded = grade(BY_ID[qid], text, [], [], RULES)
    assert graded.facts and (graded.verdict, graded.right) == (verdict, right)


def test_the_committed_pilot_replies_to_both_open_with_the_right_verdict():
    records = read_records(ROOT / "results/runs/pilot-haiku-5-5.jsonl")
    passages = {p.id: p for p in all_passages(DOCUMENTS)}
    graded = {}
    for r in records:
        if r["question"] in VERDICTS:
            given = [passages[i] for i in r["passages"]]
            cited = [Citation(**c) for c in r["citations"]]
            graded[r["question"]] = grade(BY_ID[r["question"]], r["text"], cited, given, RULES)
    assert {q: g.verdict for q, g in graded.items()} == {"p01": "right", "p11": "right"}
    # The grader is as strict on facts as on the golden set: the Phase 2 reply to p11 says the
    # plane has no "sockets", not no "charging ports", so code grades it wrong on its facts.
    assert (graded["p01"].right, graded["p11"].facts, graded["p11"].right) == (True, False, False)
