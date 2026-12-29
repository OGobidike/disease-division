"""The help desk's search: the exam's search with its one known bug fixed.

`search.py` puts each question through Postgres's stemmer twice: `plainto_tsquery` does it, then
`to_tsquery` does it again to the result. The second pass cuts some words again ("early" is stored
as `earli` and looked for as `ear`, which no passage holds) and turns a hyphenated word into a
phrase. Every published number that rests on keyword search was measured with it, and the exam's
freeze holds the file, so it stays as it is, for the exam and for every command that rebuilds a
result.

This is the search the help desk uses (`division search`, `division ask` and the API): the same
settings, the same search by meaning and the same fusion, with each question stemmed once, as the
passages are. `scripts/stemming.py` measures what the difference touches.
"""

from __future__ import annotations

import psycopg

from disease_division.embed import Embedder
from disease_division.search import METHODS, POOL, Scope, _source, by_meaning, fuse

# The question's words as Postgres stores them, any of which may match. `plainto_tsquery` joins
# them with " & ", and an "&" inside a web address has no spaces round it, so it stays.
QUERY = "replace(plainto_tsquery('english', %(question)s)::text, ' & ', ' | ')::tsquery"


def by_keyword(
    conn: psycopg.Connection,
    question: str,
    limit: int = POOL,
    page: str | None = None,
    scope: Scope | None = None,
) -> list[str]:
    """Postgres full-text search, matching any of the question's words, best match first."""
    source, params = _source(page, scope)
    rows = conn.execute(
        f"""
        with q as (select {QUERY} as query)
        select p.id from {source} p, q
        where p.search @@ q.query
        order by ts_rank_cd(p.search, q.query) desc, p.id
        limit %(limit)s
        """,
        {**params, "question": question, "limit": limit},
    )
    return [row[0] for row in rows]


def search(conn: psycopg.Connection, embedder: Embedder, question: str, method: str) -> list[str]:
    """Rank the help pages' passages for a question."""
    if method == "meaning":
        return by_meaning(conn, embedder.question(question))
    if method == "keyword":
        return by_keyword(conn, question)
    if method == "hybrid":
        return fuse(by_meaning(conn, embedder.question(question)), by_keyword(conn, question))
    raise ValueError(f"method must be one of {METHODS}, not {method!r}")
