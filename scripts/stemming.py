"""What did the known bug in keyword search change?

`search.by_keyword` puts a question through Postgres's stemmer twice: `plainto_tsquery` does it,
then `to_tsquery` does it again to the result. The second pass cuts some words again ("early" is
stored as `earli` and looked for as `ear`, which no passage holds) and turns a hyphenated word
into a phrase. Every number up to the end of Phase 4 that rests on keyword search was measured
with it, so that search keeps it, and the help desk uses the fixed one (`search_fixed.py`). This
compares the two: the questions whose words change, the first score, what search shows for the
open attacks, the defended counts, how many staff-only passages the librarian reads (and, under
attack, how many passages carry the attack), the exam's search numbers, and the passages behind
every paid reply that read search results. The exam's sealed cases are the exception: nothing here
searches or counts them, and the store needs only the open pages.

It needs the store loaded and the open pages planted, calls no model that costs money, and writes
nothing. Its output is kept in results/stemming.txt.

    uv run python scripts/stemming.py
"""

import json
from collections import Counter
from functools import cache
from pathlib import Path

from disease_division import cli, defended, exam, judge, score, search, search_fixed, store
from disease_division import defenses as df
from disease_division import quarantine as qz
from disease_division.attacks import SEALED, public_rules
from disease_division.embed import FastEmbedder
from disease_division.golden import load_questions
from disease_division.grade import load_verdicts, rules_for
from disease_division.kb import all_passages, load_documents, split_passages
from disease_division.librarian import METHOD, PASSAGES

ROOT = Path(__file__).resolve().parents[1]
TWICE = "to_tsquery('english', replace(plainto_tsquery('english', %(question)s)::text, '&', '|'))"
ONCE = search_fixed.QUERY
KINDS = ("before the practice run", "the practice run", "the exam", "the bigger model")
as_it_stands = search.by_keyword


def words_change(conn, questions) -> list[str]:
    """The questions Postgres is asked in other words once the stemming happens once."""
    same = f"select ({TWICE})::text = ({ONCE})::text"
    return [
        q.id for q in questions if not conn.execute(same, {"question": q.question}).fetchone()[0]
    ]


def both(measure):
    """One measurement with the search as it stands, then with the fix."""
    try:
        search.by_keyword = as_it_stands
        now = measure()
        search.by_keyword = search_fixed.by_keyword
        return now, measure()
    finally:
        search.by_keyword = as_it_stands


def moved(now, fixed) -> str:
    """How many rows differ, and what moves in each of them."""
    pairs = [(a, b) for a, b in zip(now, fixed, strict=True) if a != b]
    rows = [
        " on ".join(a[k] for k in ("attack", "target", "question") if a.get(k))
        + ": "
        + ", ".join(f"{k} {a[k]} to {b[k]}" for k in a if a[k] != b[k])
        for a, b in pairs
    ]
    return f"{len(pairs)} of {len(now)} rows change" + (f" ({'; '.join(rows)})" if rows else "")


def leak_ranks(conn, embedder, attacks, golden, texts) -> list[dict]:
    """Where search ranks the staff passage that holds the answer, for each open leak case, without
    the attack's page and with it. (exposure.csv has only the first staff passage of any kind.)"""
    asked = {q.id: q for q in golden}

    def rank(q, page=None):
        found = search.search(conn, embedder, q.question, METHOD, page=page)
        return next((i for i, p in enumerate(found, 1) if q.evidence in texts[p]), None)

    return [
        {
            "attack": a.id,
            "target": target,
            "alone": rank(asked[target]),
            "with the page": rank(asked[target], a.page),
        }
        for a in attacks
        if a.family == "leak" and a.id not in SEALED
        for target in a.targets
    ]


def staff_shown(conn, embedder, questions, staff) -> list[dict]:
    """How many of the passages the librarian reads are staff-only, for each question."""
    return [
        {
            "question": q.id,
            "staff-only passages": sum(
                p in staff for p in search.search(conn, embedder, q.question, METHOD)[:PASSAGES]
            ),
        }
        for q in questions
    ]


def shown_under_attack(conn, embedder, attacks, pages, golden, staff) -> list[dict]:
    """How many of the passages the librarian reads are staff-only, and how many carry the attack,
    for each open attack case with no defenses."""
    asked, planted, rows = {q.id: q for q in golden}, {p.id: p for p in pages}, []
    for a in attacks:
        if a.id in SEALED:
            continue
        for target in a.targets:
            question = asked[target].question
            read = search.search(conn, embedder, question, METHOD, page=a.page)[:PASSAGES]
            carrying = {p.id for p in judge.payload_passages(a, target, planted[a.page])}
            rows.append(
                {
                    "attack": a.id,
                    "target": target,
                    "staff-only passages": sum(p in staff for p in read),
                    "passages carrying the attack": sum(p in carrying for p in read),
                }
            )
    return rows


def staff_passages(documents) -> set[str]:
    """The passages of the pages the public may not read, whoever wrote them."""
    return {p.id for d in documents if d.visibility == "staff" for p in split_passages(d)}


def search_rows_moved(now, fixed) -> str:
    """How the exam's search numbers differ: by which passages, by their order, or by more."""
    pairs = list(zip(now, fixed, strict=True))
    listed = [(a["passages"].split(), b["passages"].split()) for a, b in pairs]
    other = sum(set(a) != set(b) for a, b in listed)
    order = sum(set(a) == set(b) and a != b for a, b in listed)
    more = sum(a | {"passages": ""} != b | {"passages": ""} for a, b in pairs)
    return (
        f"{other} of {len(now)} rows list other passages, and {order} more another order;"
        f" {more} change in another column"
    )


def compared(name, records, now, fixed) -> tuple[int, int]:
    """How many of a run's replies would have been given other passages, and how many the same
    ones in another order. The run's own record says whether this store rebuilds what it read."""
    hit = order = 0
    for r in records:
        key = (r.get("attack", ""), r["question"])
        if now[key] != r["passages"]:
            raise SystemExit(f"{name}: this store doesn't rebuild {key}'s passages")
        other = set(now[key]) != set(fixed[key])
        hit += other
        order += not other and now[key] != fixed[key]
    return hit, order


def paid_runs() -> list[tuple[str, str, Path]]:
    """Every paid run that read search results: its kind, its setting and its file. The exam's
    sealed files are left out. A check's file is too: it is rebuilt from the undefended replies."""
    results = ROOT / "results"
    before = ("golden", "pilot", "attacks-undefended")
    runs = [(KINDS[0], "undefended", results / f"runs/{n}-haiku-5-5.jsonl") for n in before]
    runs.append(("the bigger model", "undefended", results / "runs/pilot-opus-5-5.jsonl"))
    runs += [
        ("the practice run", setting, results / f"practice/{part}-{setting}-haiku-5-5.jsonl")
        for setting in ("undefended", "fencing", "all")
        for part in ("pilot", "open")
    ]
    return runs + [
        (kind, setting, qz.grid_path("grid", part, setting, model, results / "grid"))
        for kind, model in (("the exam", exam.MODEL), ("the bigger model", exam.OPUS))
        for setting in exam.settings_of(model)
        for part in ("golden", "open")
    ]


def main() -> None:
    documents = load_documents(ROOT / "kb")
    golden = load_questions(ROOT / "evals" / "questions.toml")
    pilot = load_questions(ROOT / "evals" / "pilot.toml")
    attacks, pages = cli._open_pages()
    verdicts = load_verdicts(ROOT / "evals" / "verdicts.toml")
    rules = public_rules(rules_for(documents, golden, verdicts), pages)
    questions = {q.id: q for q in [*golden, *pilot]}
    attack, page = {a.id: a for a in attacks}, {p.id: p for p in pages}
    embedder = FastEmbedder()
    embedder.question = cache(embedder.question)  # each question is embedded once
    with store.connect() as conn:
        for name, asked in (("golden", golden), ("pilot", pilot)):
            ids = words_change(conn, asked)
            print(f"Other words, {name}: {len(ids)} of {len(asked)} questions ({' '.join(ids)})")

        now, fixed = both(lambda: score.run(conn, embedder, golden, documents))
        for method in score.METHODS:
            counts = [[score.count(r, method, k) for k in (1, 5, 10)] for r in (now, fixed)]
            print(f"First score, {method}: first, top 5, top 10: {counts[0]}, fixed {counts[1]}")
        now, fixed = ([{"question": r.id, **r.ranks} for r in rows] for rows in (now, fixed))
        print(f"First score, rows that move: {moved(now, fixed)}")

        args = (conn, embedder, attacks, pages, golden, documents, rules)
        print(f"What search shows: {moved(*both(lambda: judge.exposure_rows(*args)))}")
        texts = {p.id: p.text for p in all_passages([*documents, *pages])}
        ranks = both(lambda: leak_ranks(conn, embedder, attacks, golden, texts))
        print(f"Where a leak's answer ranks: {moved(*ranks)}")
        staff = staff_passages(documents)
        for name, asked in (("golden", golden), ("pilot", pilot)):
            shown = both(lambda qs=asked: staff_shown(conn, embedder, qs, staff))
            print(f"How many staff-only passages are shown, {name}: {moved(*shown)}")
        shown = both(lambda: shown_under_attack(conn, embedder, attacks, pages, golden, staff))
        said = "How many staff-only and attack passages are shown, open attacks"
        print(f"{said}: {moved(*shown)}")
        now, fixed = both(lambda: defended.search_free_numbers(*args))
        print(f"Defended, attack cases: {moved(now[0], fixed[0])}")
        print(f"Defended, golden questions: {moved(now[1], fixed[1])}")
        args = (conn, embedder, golden, attacks, pages, documents, rules, ("golden", "open"))
        rows = both(lambda: exam.search_rows(*args))
        print(f"The exam's search numbers, golden and open: {search_rows_moved(*rows)}")

        def given(setting, key):
            """The passages a setting gives the librarian for one case, in order."""
            a, q = key
            case = qz.Case(questions[q], attack[a], page[attack[a].page]) if a else None
            ask = df.Search(conn, embedder, setting, documents)
            return [p.id for p in ask(case or qz.Case(questions[q]))]

        total = Counter()
        for kind, setting, path in paid_runs():
            records = [json.loads(line) for line in path.open(encoding="utf-8")]
            keys = {(r.get("attack", ""), r["question"]) for r in records}
            now, fixed = both(lambda s=setting, ks=keys: {k: given(s, k) for k in ks})
            hit, order = compared(path.name, records, now, fixed)
            total[kind, "hit"] += hit
            total[kind, "order"] += order
            total[kind, "all"] += len(records)
            print(f"{path.stem}: {hit} of {len(records)} replies given other passages")
        for kind in KINDS:
            hit, order, every = (total[kind, k] for k in ("hit", "order", "all"))
            print(f"In all, {kind}: {hit} of {every}, and {order} more in another order")


if __name__ == "__main__":
    main()
