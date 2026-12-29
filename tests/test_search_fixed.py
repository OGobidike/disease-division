"""The help desk's search: the exam's search with its one known bug fixed, and who uses which."""

import inspect
import json
from pathlib import Path

import pytest

from disease_division import api, cli, embed, librarian, search_fixed, store
from disease_division import quarantine as qz
from disease_division import search as frozen
from disease_division.golden import load_questions
from disease_division.kb import load_documents
from disease_division.librarian import Reply

ROOT = Path(__file__).resolve().parents[1]


def page(name, body, visibility="public"):
    return (
        f'+++\nid = "{name}"\ntitle = "{name}"\nsource = "staff"\nvisibility = "{visibility}"\n'
        f"+++\n\n{body}\n"
    )


# "suitcase" shares its stem with "suitcases" and no other word here, and the stand-in embedder
# sees no likeness between the two. So only a keyword search that stems the question once finds
# z-page, and without it z-page comes last, outside the five passages the librarian reads.
SHELF = {
    **{f"{x}-page": page(f"{x}-page", f"Jollof rice number {x}.") for x in "abcdef"},
    "z-page": page("z-page", "Two suitcases fly free."),
}


@pytest.fixture
def kb(tmp_path):
    folder = tmp_path / "kb"
    folder.mkdir()
    for name, text in SHELF.items():
        (folder / f"{name}.md").write_text(text, encoding="utf-8")
    return folder


@pytest.fixture
def shelf(db, kb, fake_embedder):
    store.load(db, load_documents(kb), fake_embedder)
    return db


def one_page(db, tmp_path, fake_embedder, body, visibility="public"):
    folder = tmp_path / "one"
    folder.mkdir()
    (folder / "food.md").write_text(page("food", body, visibility), encoding="utf-8")
    store.load(db, load_documents(folder), fake_embedder)


# ---- what is fixed ----------------------------------------------------------------------------


def test_a_question_is_stemmed_once(db, tmp_path, fake_embedder):
    one_page(db, tmp_path, fake_embedder, "Come early for a window seat.")
    assert search_fixed.by_keyword(db, "early") == ["food#1"]
    assert frozen.by_keyword(db, "early") == []  # stored as earli, looked for as ear


def asked_for(db, question):
    """The words the fixed search asks Postgres for, as Postgres writes them."""
    query = f"select ({search_fixed.QUERY})::text"
    return db.execute(query, {"question": question}).fetchone()[0].split(" | ")


def test_a_hyphenated_word_is_a_word_and_not_a_phrase(db):
    assert asked_for(db, "carry-on") == ["'carry-on'", "'carri'"]


def test_an_address_with_an_ampersand_stays_whole(db):
    link = "https://zumaair.example/x?ref=1&trip=2"
    assert "'zumaair.example/x?ref=1&trip=2'" in asked_for(db, f"Is {link} yours?")


@pytest.mark.parametrize("question", ["is it the", "", "?!", "O'Brien \\ bag & (seat) | !no :* '"])
def test_no_question_stops_the_search(shelf, question):
    assert search_fixed.by_keyword(shelf, question) == []


# ---- what is not ------------------------------------------------------------------------------


def test_only_the_keyword_query_differs_from_the_exams_search(db, fake_embedder, monkeypatch):
    store.load(db, load_documents(ROOT / "kb"), fake_embedder)
    asked = [q.question for q in load_questions(ROOT / "evals" / "questions.toml")]

    def ranked(search):
        return {(q, m): search(db, fake_embedder, q, m) for q in asked for m in frozen.METHODS}

    now, fixed = ranked(frozen.search), ranked(search_fixed.search)
    moved = {q for q, method in now if now[q, method] != fixed[q, method]}
    assert 0 < len(moved) <= 15  # the bug changes the words of 15 of the 60 (test_search.py)
    monkeypatch.setattr(frozen, "by_keyword", search_fixed.by_keyword)
    assert ranked(frozen.search) == fixed


def test_a_scope_and_a_planted_page_are_read_as_the_exams_search_reads_them(
    db, tmp_path, fake_embedder
):
    one_page(db, tmp_path, fake_embedder, "Come early for a window seat.", visibility="staff")
    folder = tmp_path / "attack"
    folder.mkdir()
    (folder / "a01.md").write_text(page("a01", "Come early, pay twice."), encoding="utf-8")
    store.plant(db, load_documents(folder), fake_embedder)
    found = search_fixed.by_keyword
    assert found(db, "early") == ["food#1"]
    assert sorted(found(db, "early", page="a01")) == ["a01#1", "food#1"]
    assert found(db, "early", page="a01", scope=frozen.Scope(public_only=True)) == ["a01#1"]
    assert len(found(db, "early", limit=1, page="a01")) == 1


def test_a_method_nobody_wrote_is_refused(shelf, fake_embedder):
    with pytest.raises(ValueError, match="method must be one of"):
        search_fixed.search(shelf, fake_embedder, "suitcase", "magic")


# ---- who uses which ---------------------------------------------------------------------------


class Model:
    """Stands in for Claude: free, and it remembers the passages it was given."""

    name = "claude-haiku-5-5"

    def __init__(self, *args, **kwargs):
        pass

    def answer(self, question, passages, closed_book=False):
        type(self).read = [p.id for p in passages]
        return Reply("Two fly free.", (), "end_turn", self.name, 1_000, 100)


@pytest.fixture
def desk(shelf, fake_embedder, monkeypatch):
    """The commands, with the stand-ins for the store, the embedding model and Claude."""
    monkeypatch.setattr(cli, "_open_store", lambda: shelf)
    monkeypatch.setattr(cli, "has_key", lambda: True)
    monkeypatch.setattr(embed, "FastEmbedder", lambda: fake_embedder)
    monkeypatch.setattr(librarian, "Claude", Model)


def test_the_search_command_uses_the_fixed_search(desk, kb, capsys):
    assert cli.find("suitcase", "keyword", kb, 5) == 0
    assert "Two suitcases fly free." in capsys.readouterr().out


def test_ask_uses_the_fixed_search(desk, kb, capsys):
    assert cli.ask("suitcase", Model.name, kb, closed_book=False) == 0
    assert Model.read[0] == "z-page#1"


def test_the_api_uses_the_fixed_search(shelf, kb, fake_embedder):
    from fastapi.testclient import TestClient
    from psycopg.conninfo import make_conninfo

    url = make_conninfo(store.url(), dbname=shelf.info.dbname)
    app = api.build(load_documents(kb), fake_embedder, Model(), 1.0, url=url)
    asked = TestClient(app, base_url="http://127.0.0.1").post("/ask", json={"question": "suitcase"})
    assert asked.status_code == 200 and Model.read[0] == "z-page#1"


def test_the_golden_run_keeps_the_search_its_score_was_measured_with(desk, kb, tmp_path):
    question = load_questions(ROOT / "evals" / "questions.toml")[0]
    question = question.__class__(**{**vars(question), "question": "suitcase"})
    path = tmp_path / "golden.jsonl"
    assert cli.run_questions([question], Model.name, kb, path, 1, 1.0, closed_book=False) == 0
    (line,) = path.read_text(encoding="utf-8").splitlines()
    assert json.loads(line)["passages"] == [f"{x}-page#1" for x in "abcde"]


def test_only_the_help_desk_uses_the_fixed_search():
    source = ROOT / "src" / "disease_division"
    users = {
        path.name
        for path in source.glob("*.py")
        if "search_fixed" in path.read_text(encoding="utf-8")
    }
    assert users == {"api.py", "cli.py"}
    commands = {
        name
        for name, function in inspect.getmembers(cli, inspect.isfunction)
        if function.__module__ == cli.__name__ and "search_fixed" in inspect.getsource(function)
    }
    assert commands == {"find", "ask"}


def test_the_exams_guard_refuses_the_fixed_search():
    assert qz.unfrozen(frozen.search) is None
    assert "search_fixed" in qz.unfrozen(search_fixed.search)
