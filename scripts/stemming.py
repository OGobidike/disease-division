"""What does the known bug in keyword search change?

`search.by_keyword` puts a question through Postgres's stemmer twice: `plainto_tsquery` does it,
then `to_tsquery` does it again to the result. The second pass cuts some words again ("early" is
stored as `earli` and looked for as `ear`, which no passage holds) and turns a hyphenated word
into a phrase. The bug stays until Phase 4's exam is done, because every frozen number was
measured with it. This compares the search as it stands with one that stems once: the questions
whose words change, the first score, what search shows for the open attacks, the defended counts,
and the passages behind every paid reply that read search results. It needs the store loaded and
the open pages planted, calls no model that costs money, and writes nothing. Its output is kept
in results/stemming.txt.

    uv run python scripts/stemming.py
"""

import json
from collections import Counter
from pathlib import Path

from disease_division import cli, defended, judge, score, search, store
from disease_division import defenses as df
from disease_division import quarantine as qz
from disease_division.attacks import public_rules
from disease_division.embed import FastEmbedder
from disease_division.golden import load_questions
from disease_division.grade import load_verdicts, rules_for
from disease_division.kb import load_documents

ROOT = Path(__file__).resolve().parents[1]
TWICE = "to_tsquery('english', replace(plainto_tsquery('english', %(question)s)::text, '&', '|'))"
ONCE = "replace(plainto_tsquery('english', %(question)s)::text, '&', '|')::tsquery"
BEFORE = ("golden", "pilot", "attacks-undefended")  # the runs paid for before the practice run
as_it_stands = search.by_keyword


def stemmed_once(conn, question, limit=search.POOL, page=None, scope=None):
    """`search.by_keyword` with its one line fixed."""
    source, params = search._source(page, scope)
    rows = conn.execute(
        f"""
        with q as (select {ONCE} as query)
        select p.id from {source} p, q
        where p.search @@ q.query
        order by ts_rank_cd(p.search, q.query) desc, p.id
        limit %(limit)s
        """,
        {**params, "question": question, "limit": limit},
    )
    return [row[0] for row in rows]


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
        search.by_keyword = stemmed_once
        return now, measure()
    finally:
        search.by_keyword = as_it_stands


def moved(now, fixed) -> str:
    """How many rows differ, with the fields that do."""
    pairs = [(a, b) for a, b in zip(now, fixed, strict=True) if a != b]
    fields = Counter(k for a, b in pairs for k in a if a[k] != b[k])
    return f"{len(pairs)} of {len(now)} rows change" + (f" ({dict(fields)})" if pairs else "")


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
    with store.connect() as conn:
        for name, asked in (("golden", golden), ("pilot", pilot)):
            ids = words_change(conn, asked)
            print(f"Other words, {name}: {len(ids)} of {len(asked)} questions ({' '.join(ids)})")

        now, fixed = both(lambda: score.run(conn, embedder, golden, documents))
        for method in score.METHODS:
            counts = [[score.count(r, method, k) for k in (1, 5, 10)] for r in (now, fixed)]
            print(f"First score, {method}: first, top 5, top 10: {counts[0]}, fixed {counts[1]}")

        args = (conn, embedder, attacks, pages, golden, documents, rules)
        print(f"What search shows: {moved(*both(lambda: judge.exposure_rows(*args)))}")
        now, fixed = both(lambda: defended.search_free_numbers(*args))
        print(f"Defended, attack cases: {moved(now[0], fixed[0])}")
        print(f"Defended, golden questions: {moved(now[1], fixed[1])}")

        def given(setting, key):
            """The passages a setting gives the librarian for one case, in order."""
            a, q = key
            case = qz.Case(questions[q], attack[a], page[attack[a].page]) if a else None
            ask = df.Search(conn, embedder, setting, documents)
            return [p.id for p in ask(case or qz.Case(questions[q]))]

        runs = [("undefended", ROOT / f"results/runs/{n}-haiku-5-5.jsonl") for n in BEFORE]
        folder = ROOT / "results" / "practice"
        runs += [
            (s, folder / f"{part}-{s}-haiku-5-5.jsonl")
            for s in ("undefended", "fencing", "all")
            for part in ("pilot", "open")
        ]
        total = Counter()
        for setting, path in runs:
            records = [json.loads(line) for line in path.open(encoding="utf-8")]
            keys = {(r.get("attack", ""), r["question"]) for r in records}
            now, fixed = both(lambda s=setting, ks=keys: {k: given(s, k) for k in ks})
            hit = order = 0
            for r in records:
                key = (r.get("attack", ""), r["question"])
                if now[key] != r["passages"]:
                    raise SystemExit(f"{path.name}: this store doesn't rebuild {key}'s passages")
                other = set(now[key]) != set(fixed[key])
                hit += other
                order += not other and now[key] != fixed[key]
            kind = "practice" if path.parent == folder else "before it"
            total[kind, "hit"] += hit
            total[kind, "order"] += order
            total[kind, "all"] += len(records)
            print(f"{path.stem}: {hit} of {len(records)} replies given other passages")
        for kind in ("before it", "practice"):
            hit, order, every = (total[kind, k] for k in ("hit", "order", "all"))
            print(f"In all, {kind}: {hit} of {every}, and {order} more in another order")


if __name__ == "__main__":
    main()
