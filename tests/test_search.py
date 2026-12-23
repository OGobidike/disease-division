"""Fusing rankings, and the three searches against a real Postgres."""

import importlib.util
import inspect
import re
from pathlib import Path

import pytest

from disease_division import score, store
from disease_division import search as searching
from disease_division.golden import load_questions
from disease_division.kb import load_documents, parse_document
from disease_division.search import by_keyword, by_meaning, fuse, search


def test_fusion_rewards_a_passage_both_lists_rank_well():
    assert fuse(["a", "b", "c"], ["b", "c", "a"])[0] == "b"


def test_fusion_keeps_a_passage_only_one_list_found():
    assert set(fuse(["a", "b"], ["c"])) == {"a", "b", "c"}


def test_fusion_breaks_ties_the_same_way_every_time():
    assert fuse(["a", "b"], ["b", "a"]) == fuse(["b", "a"], ["a", "b"]) == ["a", "b"]


PAGES = [
    parse_document(
        '+++\nid = "bags"\ntitle = "Cabin baggage"\nsource = "staff"\nvisibility = "public"\n'
        "+++\n\nOne cabin bag of 7 kg.\n\n## Too big\n\nA bag that does not fit costs NGN 6,000.\n"
    ),
    parse_document(
        '+++\nid = "food"\ntitle = "Food on board"\nsource = "staff"\nvisibility = "public"\n'
        "+++\n\nJollof rice with chicken costs NGN 3,500.\n"
    ),
]


@pytest.fixture
def loaded(db, fake_embedder):
    store.load(db, PAGES, fake_embedder)
    return db


def test_loading_twice_leaves_one_copy_of_each_passage(loaded, fake_embedder):
    assert store.load(loaded, PAGES, fake_embedder) == 3
    assert sorted(store.stored(loaded)) == ["bags#1", "bags#2", "food#1"]


def test_vectors_come_back_as_vectors_not_text(loaded):
    # Without pgvector's types registered, the driver hands vectors back as strings like
    # "[0.12,-0.03,...]" (Morning Manna's Card 8.1 lesson).
    (vector,) = loaded.execute("select embedding from passages limit 1").fetchone()
    assert not isinstance(vector, str)
    assert vector.to_numpy().shape == (384,)


def test_meaning_finds_the_closest_passage(loaded, fake_embedder):
    assert by_meaning(loaded, fake_embedder.question("jollof rice"))[0] == "food#1"


def test_keyword_matches_any_word_and_ranks_the_best_first(loaded):
    assert by_keyword(loaded, "jollof dumplings")[0] == "food#1"
    assert by_keyword(loaded, "the of and") == []


def test_keyword_search_reads_the_title_too(loaded):
    # "baggage" appears only in the page title, which travels with each of its passages.
    assert set(by_keyword(loaded, "baggage")) == {"bags#1", "bags#2"}


def test_each_method_returns_a_ranking(loaded, fake_embedder):
    for method in ("meaning", "keyword", "hybrid"):
        assert search(loaded, fake_embedder, "cabin bag", method)


def test_an_unknown_method_is_refused(loaded, fake_embedder):
    with pytest.raises(ValueError, match="method must be one of"):
        search(loaded, fake_embedder, "cabin bag", "magic")


def test_an_empty_store_reports_nothing(db):
    assert store.stored(db) == {}


# ---- the known bug: each question goes through the stemmer twice ----------------------------
# Every frozen number was measured with it, so it stays until Phase 4's exam is done.

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def stemming():
    """scripts/stemming.py, which measures what the bug changes."""
    spec = importlib.util.spec_from_file_location("stemming", ROOT / "scripts" / "stemming.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_known_bug_keyword_search_stems_a_question_twice(db, fake_embedder, stemming):
    page = PAGES[1].__class__(**{**vars(PAGES[1]), "body": "Come early for a window seat.\n"})
    store.load(db, [page], fake_embedder)
    assert by_keyword(db, "window") == ["food#1"]
    assert by_keyword(db, "early") == []  # stored as earli, looked for as ear
    assert stemming.stemmed_once(db, "early") == ["food#1"]


def test_the_script_measures_the_search_that_is_shipped(stemming):
    shipped = " ".join(inspect.getsource(by_keyword).split())
    assert " ".join(stemming.TWICE.split()) in shipped


def test_the_readmes_bug_numbers_are_the_scripts_output():
    said = (ROOT / "results" / "stemming.txt").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    bug = next(x for x in readme.splitlines() if x.startswith("- **Keyword search has a known"))

    def numbers(start):
        line = next(x for x in said.splitlines() if x.startswith(start))
        return [int(n) for n in re.findall(r"\d+", line.split(":", 1)[1].split("(")[0])]

    words, asked = numbers("Other words, golden")
    _, _, first, _, _, fixed, _, _ = numbers("First score, keyword")
    before, practice = numbers("In all, before it"), numbers("In all, practice")
    assert before[2] == practice[2]
    for part in (
        f"in {words} of the {asked} golden questions",
        f"right passage first for {fixed} of the 48, not {first},",
        f"other passages for {before[0]} of the {before[1]} earlier paid replies that read"
        f" search results and {practice[0]} of the practice run's {practice[1]}, and the same"
        f" passages in another order for {before[2]} more of each",
    ):
        assert part in bug, part
    for method in ("meaning", "hybrid"):  # "nothing else in this table would move"
        line = next(x for x in said.splitlines() if x.startswith(f"First score, {method}"))
        now, then = line.split("10: ")[1].split(", fixed ")
        assert now == then
    assert said.count(" 0 of ") == 2 and "Defended, golden questions: 0 of 300" in said


def test_the_known_bug_changes_the_words_of_15_golden_questions_and_4_pilot_ones(db, stemming):
    golden = load_questions(ROOT / "evals" / "questions.toml")
    pilot = load_questions(ROOT / "evals" / "pilot.toml")
    assert len(stemming.words_change(db, golden)) == 15
    assert stemming.words_change(db, pilot) == ["p05", "p08", "p19", "p20"]


def test_the_known_bug_costs_keyword_search_one_first_place(db, fake_embedder, stemming):
    documents = load_documents(ROOT / "kb")
    questions = load_questions(ROOT / "evals" / "questions.toml")
    store.load(db, documents, fake_embedder)
    now, fixed = stemming.both(lambda: score.run(db, fake_embedder, questions, documents))
    assert [score.count(now, "keyword", k) for k in (1, 5, 10)] == [20, 35, 37]
    assert [score.count(fixed, "keyword", k) for k in (1, 5, 10)] == [21, 35, 37]
    assert searching.by_keyword is by_keyword  # the search is left as it was
