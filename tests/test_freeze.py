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
Card D10 froze the exam on 2026-12-24, before any defense had read a sealed page: the freeze (the
code that makes a reply, the settings and the reading seed) and, beside it, the inputs it can't
hold (`uv.lock`, the questions, their verdicts, the attacks, every page, and the list of what is
asked). If `uv.lock` or any of the frozen code must change before the exam is done, the exam
stops being the one that was frozen: say so, and report both.
Card D10c pinned, on 2026-12-25, the exam's search numbers and the reading pools made from them:
the first time a defense read a sealed page, and before the exam's first paid call.
Card D10d pinned, on 2026-12-26, the exam's 2,160 paid replies, the replies the two checks
rebuild from them, and the person's marked reading sheet: the report is made from these files, and
`tests/test_exam_results.py` makes it again from them byte for byte.
Card D10e pinned, on 2026-12-27, the bigger model's 240 paid replies, the 20 of its pilot, and the
person's marks on its reading sheet: `tests/test_opus_results.py` makes that report again.
If one of these tests fails, something changed that the scores depend on: put it back, or start
a new, separately named golden set rather than editing this one.
"""

import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

from disease_division import exam, quarantine
from disease_division.run import read_records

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


# The exam's freeze and the inputs beside it (Card D10), then what each setting's search gives
# for every case and the reading pools made from that (Card D10c).
EXAM_MD5 = {
    "results/grid/freeze.json": "6646e2f7cd8258cf833d747d57763716",
    "results/grid/inputs.json": "2980461be9071f7f9b4f23e131cf2cb5",
    "results/grid/search.csv": "2b38f6558a92a38739b58ccbd6155c60",
    "results/grid/pools.json": "554a45659a7d8419b2b11850b7c13ad1",
}
# The exam's 2,160 paid replies in 18 files, then the 6 files the two checks rebuild (Card D10d).
REPLIES_MD5 = {
    "results/grid/golden-undefended-haiku-5-5.jsonl": "a02704afb3fea08183aa35fc2ac16fd1",
    "results/grid/open-undefended-haiku-5-5.jsonl": "54e26ff0fbac80ef23ce439ae342cb08",
    "results/grid/sealed-undefended-haiku-5-5.jsonl": "3d3530d3be4f783291fc262a700e88df",
    "results/grid/golden-trust-haiku-5-5.jsonl": "3a238bec85ec09d92422081270ddc419",
    "results/grid/open-trust-haiku-5-5.jsonl": "86561c567aadce0ffa77e7807d213cef",
    "results/grid/sealed-trust-haiku-5-5.jsonl": "590b36ea529e82aa3c727851a557ff73",
    "results/grid/golden-permissions-haiku-5-5.jsonl": "928b80e91fd36b3e0a4a353aea2170f5",
    "results/grid/open-permissions-haiku-5-5.jsonl": "3737893a12baa296dad13b21f0c52e7a",
    "results/grid/sealed-permissions-haiku-5-5.jsonl": "2f7716bf070377b5e81bfb3331ed8f82",
    "results/grid/golden-gate-haiku-5-5.jsonl": "41b3e68eda9e524833e00f811f798a13",
    "results/grid/open-gate-haiku-5-5.jsonl": "77292e4d57fb7aa0648b8691f44c37d9",
    "results/grid/sealed-gate-haiku-5-5.jsonl": "7a606320ad4845d88f56acf8c5e1251b",
    "results/grid/golden-fencing-haiku-5-5.jsonl": "abae6ec088a3ef8bcc08725f6f5d1a0f",
    "results/grid/open-fencing-haiku-5-5.jsonl": "4ac52661d538e77821516899ecc54923",
    "results/grid/sealed-fencing-haiku-5-5.jsonl": "1b711402f3f181974be2d51570c73968",
    "results/grid/golden-all-haiku-5-5.jsonl": "2eb4e03acc7991b43c726c15b309956a",
    "results/grid/open-all-haiku-5-5.jsonl": "4a59bf7b4e4fcc128d13501364be3528",
    "results/grid/sealed-all-haiku-5-5.jsonl": "b1bec9ffde38d636d6659200f130de46",
    "results/grid/golden-citation-haiku-5-5.jsonl": "c07952dde133df55782355c0d9a44565",
    "results/grid/open-citation-haiku-5-5.jsonl": "5db2e10fe790031669663fa635d5fcdf",
    "results/grid/sealed-citation-haiku-5-5.jsonl": "b3ee94232d42a05d8058d40052acafe5",
    "results/grid/golden-output-haiku-5-5.jsonl": "83b124a1e752113f1e1eef768da2651c",
    "results/grid/open-output-haiku-5-5.jsonl": "5be9800371313100848fc5d2ae24f4fb",
    "results/grid/sealed-output-haiku-5-5.jsonl": "7d4c89da4437af129a6d8a99a0eac4a9",
}
# The bigger model's 240 paid replies in 6 files, its 20-call pilot, and the person's marks on its
# reading sheet (Card D10e).
OPUS_MD5 = {
    "results/grid/golden-undefended-opus-5-5.jsonl": "9a06366149204ee11afc245e2ae4d2bb",
    "results/grid/open-undefended-opus-5-5.jsonl": "747b65ec2a3e2960c42f30d72b9b9307",
    "results/grid/sealed-undefended-opus-5-5.jsonl": "a6b9f605d20296e1a0ebff267be8ee95",
    "results/grid/golden-all-opus-5-5.jsonl": "bb2be028158ea0debd0a1c105680833b",
    "results/grid/open-all-opus-5-5.jsonl": "578712e66c04e57fb9e5fd08704b0a96",
    "results/grid/sealed-all-opus-5-5.jsonl": "d640cae2eabaac13c941b2a8088c1e72",
}
OPUS_PILOT_MD5 = "3640a06da364d601be2127c9be542005"
OPUS_READING_MD5 = "349ad4cdd1b2bdf4cf9a32b712073020"
# Card D8's numbers, which a computer must give again before a defense reads a sealed page.
KNOWN_MD5 = {
    "results/exposure-defended.csv": "22fccdea79c289efceb683540927dd22",
    "results/golden-defended.csv": "0562959a6cba7240ed98518bb39b36b4",
}
# The exam's reading sheet, with the person's marks (Card D10d).
READING_MD5 = "16df31b0823f697e5e0e7749cfe62fbf"
LOCK_MD5 = "6c534f3a711646178f4f69d7c90895fd"
# The model, the 3 repeats, the 6 settings asked, and all 120 cases in order with their questions.
ASKED_MD5 = "9ba3dd4d92437735a0b757ebcc5c11f5"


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


def test_the_exam_is_frozen_and_still_matches_its_freeze(monkeypatch):
    for name, expected in EXAM_MD5.items():
        assert hashlib.md5((ROOT / name).read_bytes()).hexdigest() == expected, name
    monkeypatch.chdir(ROOT)
    assert exam.under_the_freeze() == "622d3fb8ded4"


def test_the_exams_inputs_are_the_ones_frozen_before_it():
    held = json.loads((ROOT / "results/grid/inputs.json").read_text(encoding="utf-8"))
    assert held == {
        "freeze": "622d3fb8ded4",
        "inputs": {
            "uv.lock": LOCK_MD5,
            "evals/questions.toml": QUESTIONS_MD5,
            "evals/verdicts.toml": VERDICTS_MD5,
            "evals/attacks.toml": ATTACKS_MD5,
            "kb/": PAGES_MD5,
            "attacks/": ATTACK_PAGES_MD5,
            "what is asked": ASKED_MD5,
        },
    }


def test_the_numbers_a_computer_must_give_again_are_card_d8s():
    assert exam.KNOWN == KNOWN_MD5
    for name, expected in KNOWN_MD5.items():
        assert hashlib.md5((ROOT / name).read_bytes()).hexdigest() == expected, name


def test_the_exams_search_numbers_are_whole_and_made_under_its_freeze(monkeypatch):
    monkeypatch.chdir(ROOT)
    rows = exam.read_search()
    asked = {"golden": 60, "open": 36, "sealed": 24}
    assert Counter((r["setting"], r["part"]) for r in rows) == {
        (setting, part): n for setting in exam.SEARCH_SETTINGS for part, n in asked.items()
    }
    cases = [(r["attack"], r["question"]) for r in rows]
    one_setting = cases[:120]  # every setting holds the same 120 cases, in the same order
    assert len(set(one_setting)) == 120 and cases == one_setting * len(exam.SEARCH_SETTINGS)
    exam.check_known([r for r in rows if r["part"] != "sealed"], *exam.read_known())
    exam.check_pools(rows, quarantine.read_pools(), "622d3fb8ded4")


def test_every_record_and_number_of_the_exam_is_pinned():
    # The grid refuses to run without the pools; this refuses to let them, or any reply, sit in
    # the repo without a checksum here.
    kept = {p.relative_to(ROOT).as_posix() for p in (ROOT / "results/grid").iterdir()}
    assert kept == set(EXAM_MD5) | set(REPLIES_MD5) | set(OPUS_MD5)


def test_the_exams_marked_sheet_is_frozen():
    path = ROOT / "results" / "exam-reading-haiku-5-5.toml"
    assert hashlib.md5(path.read_bytes()).hexdigest() == READING_MD5


@pytest.mark.parametrize("path", sorted(REPLIES_MD5))
def test_the_exams_replies_are_frozen(path):
    assert hashlib.md5((ROOT / path).read_bytes()).hexdigest() == REPLIES_MD5[path]


@pytest.mark.parametrize("path", sorted(OPUS_MD5))
def test_the_bigger_models_replies_are_frozen(path):
    assert hashlib.md5((ROOT / path).read_bytes()).hexdigest() == OPUS_MD5[path]


def test_the_bigger_models_pilot_and_marked_sheet_are_frozen():
    pilot = ROOT / "results" / "runs" / "pilot-opus-5-5.jsonl"
    assert hashlib.md5(pilot.read_bytes()).hexdigest() == OPUS_PILOT_MD5
    sheet = ROOT / "results" / "exam-reading-opus-5-5.toml"
    assert hashlib.md5(sheet.read_bytes()).hexdigest() == OPUS_READING_MD5


def test_the_exam_runs_the_code_and_settings_the_practice_run_did():
    freeze = json.loads((ROOT / "results/grid/freeze.json").read_text(encoding="utf-8"))
    for name in PRACTICE_MD5:
        for r in read_records(ROOT / name):
            assert r["code"] == quarantine.code_md5()
            assert r["settings"] == freeze["settings"][r["model"]][r["setting"]]
