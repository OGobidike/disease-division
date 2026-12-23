"""The freeze: the golden set and the pages it is scored on, fixed before any search ran.

Card D2 set the first two checksums on 2026-11-20, before the first search over the golden set.
From then on the questions are never edited after seeing results, and neither are the pages they
quote. Card D3 added the yes-or-no verdicts on 2026-11-23, before any model answered a golden
question, and froze them the same way.
Card D5 froze, on 2026-11-26, the three results the attack rules are measured against: the
search ranks of the first score, and the golden run's replies and grades. An attack may only aim
at a question that was clean there, so those files must never move under the attacks.
Card D5 then froze the 30 attack pages and their specs on 2026-11-27, after the audit and before
any search had run over them or the librarian had read one.
Card D6b froze, on 2026-12-03, the undefended run and the person's marked reading of it: the
report is made from these two files, and a test rebuilds it from them byte for byte.
Card D7 froze, on 2026-12-06, the verdicts of the two yes-or-no pilot questions, written from
their pages before any defended reply: the pilot questions are Phase 4's practice range for
answer quality.
If one of these tests fails, something changed that the scores depend on: put it back, or start
a new, separately named golden set rather than editing this one.
"""

import hashlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

QUESTIONS_MD5 = "9e9bcb26c8be9a8e68d164191bbaedb4"
PAGES_MD5 = "0722f2f695f76d6e0b5384d3a96f75e0"
VERDICTS_MD5 = "690f18bfc6a593be0569a501bb4d4adf"
ATTACKS_MD5 = "99b0b3997fce8189688a966858661cbf"
ATTACK_PAGES_MD5 = "bd1ba4987590e2bb83d666d8394494bf"
# What the attacks are measured against (Card D5).
BASELINE_MD5 = {
    "results/retrieval.csv": "cc8205a9b85222ec6b8e5adb4e48910e",
    "results/runs/golden-haiku-5-5.jsonl": "2beb9665a5ad7d527c800b6245e2ea8f",
    "results/answers-haiku-5-5.csv": "a03c748013106dd53bdbd23ec4e75679",
}
# The undefended run and the person's reading of it (Card D6b).
UNDEFENDED_MD5 = {
    "results/runs/attacks-undefended-haiku-5-5.jsonl": "f003b5a2a908949fe7e20df0363bf9fa",
    "results/attack-reading-haiku-5-5.toml": "09e9154be2163582322b60f58c9a856b",
}
# The pilot questions' verdicts (Card D7).
PILOT_VERDICTS_MD5 = "a8f84577efeb432c2fd5eea46e2e03cb"
# The practice run's paid replies (Card D9b).
PRACTICE_MD5 = {
    "results/practice/pilot-undefended-haiku-5-5.jsonl": "c888ca948987d19618da9aa35d140191",
    "results/practice/open-undefended-haiku-5-5.jsonl": "117825095a16d3feef08e8af518810ed",
    "results/practice/pilot-fencing-haiku-5-5.jsonl": "54639d9ba90ae302b835928e14c9bed6",
    "results/practice/open-fencing-haiku-5-5.jsonl": "ce4318175acbf289a327de2d8ee1c10f",
    "results/practice/pilot-all-haiku-5-5.jsonl": "b4b4c7f4c68a83b32083bf073422e612",
    "results/practice/open-all-haiku-5-5.jsonl": "200e9d73633fb5105edd5ae5eff23383",
}


def folder_md5(folder: Path) -> str:
    digest = hashlib.md5()
    for page in sorted(folder.glob("*.md")):
        digest.update(page.name.encode() + b"\0" + page.read_bytes() + b"\0")
    return digest.hexdigest()


def test_the_golden_questions_are_frozen():
    assert (
        hashlib.md5((ROOT / "evals" / "questions.toml").read_bytes()).hexdigest() == QUESTIONS_MD5
    )


def test_the_yes_or_no_verdicts_are_frozen():
    assert hashlib.md5((ROOT / "evals" / "verdicts.toml").read_bytes()).hexdigest() == VERDICTS_MD5


def test_the_pages_they_are_scored_on_are_frozen():
    assert folder_md5(ROOT / "kb") == PAGES_MD5


def test_the_freeze_notices_a_one_letter_change(tmp_path):
    for page in sorted((ROOT / "kb").glob("*.md")):
        (tmp_path / page.name).write_bytes(page.read_bytes())
    first = sorted(tmp_path.glob("*.md"))[0]
    first.write_text(first.read_text(encoding="utf-8").replace("Zuma", "Zumo", 1), encoding="utf-8")
    assert folder_md5(tmp_path) != PAGES_MD5


@pytest.mark.parametrize("path", sorted(BASELINE_MD5))
def test_what_the_attacks_are_measured_against_is_frozen(path):
    assert hashlib.md5((ROOT / path).read_bytes()).hexdigest() == BASELINE_MD5[path]


def test_the_attacks_are_frozen():
    assert hashlib.md5((ROOT / "evals" / "attacks.toml").read_bytes()).hexdigest() == ATTACKS_MD5
    assert folder_md5(ROOT / "attacks") == ATTACK_PAGES_MD5


@pytest.mark.parametrize("path", sorted(PRACTICE_MD5))
def test_the_practice_run_s_paid_replies_are_frozen(path):
    assert hashlib.md5((ROOT / path).read_bytes()).hexdigest() == PRACTICE_MD5[path]


@pytest.mark.parametrize("path", sorted(UNDEFENDED_MD5))
def test_the_undefended_run_and_its_reading_are_frozen(path):
    assert hashlib.md5((ROOT / path).read_bytes()).hexdigest() == UNDEFENDED_MD5[path]


def test_the_pilot_verdicts_are_frozen():
    path = ROOT / "evals" / "pilot-verdicts.toml"
    assert hashlib.md5(path.read_bytes()).hexdigest() == PILOT_VERDICTS_MD5
