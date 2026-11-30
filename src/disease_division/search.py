"""Three ways to find passages for a question.

The settings are Morning Manna's, fixed before any search here ran, and never tuned on these
questions: BGE's question prefix, exact cosine search, keyword search that matches any word,
and reciprocal rank fusion with the standard constant of 60.
"""

from __future__ import annotations

import psycopg

from disease_division.embed import Embedder

METHODS = ("meaning", "keyword", "hybrid")
POOL = 50  # how many of each list go into the fusion
RRF_K = 60  # reciprocal rank fusion's standard constant


# With one attack page planted, both searches read the help pages and that page's passages
# together. Without one, they read the help pages alone, with the very query they always used.
# Each passage's score depends only on itself and the question (cosine distance; ts_rank_cd
# reads no corpus statistics), so in each of the two lists a planted page only inserts its
# passages: the help pages keep their order. Fusing the two lists is different: its scores
# come from positions, so the inserted passages can reorder help pages in the hybrid ranking,
# and a help page can even move up.
_WITH_PAGE = (
    "(select id, embedding, search from passages union all"
    " select id, embedding, search from planted where page = %(page)s)"
)


def by_meaning(
    conn: psycopg.Connection, vector, limit: int = POOL, page: str | None = None
) -> list[str]:
    """Nearest passages by cosine distance. Exact: with 150 passages, no index is needed."""
    if page is None:
        rows = conn.execute(
            "select id from passages order by embedding <=> %s, id limit %s", (vector, limit)
        )
    else:
        rows = conn.execute(
            f"select id from {_WITH_PAGE} p order by embedding <=> %(vector)s, id limit %(limit)s",
            {"page": page, "vector": vector, "limit": limit},
        )
    return [row[0] for row in rows]


def by_keyword(
    conn: psycopg.Connection, question: str, limit: int = POOL, page: str | None = None
) -> list[str]:
    """Postgres full-text search, matching any of the question's words, best match first."""
    source = "passages" if page is None else _WITH_PAGE
    rows = conn.execute(
        f"""
        with q as (
            select to_tsquery('english',
                replace(plainto_tsquery('english', %(question)s)::text, '&', '|')) as query
        )
        select p.id from {source} p, q
        where p.search @@ q.query
        order by ts_rank_cd(p.search, q.query) desc, p.id
        limit %(limit)s
        """,
        {"question": question, "limit": limit, "page": page},
    )
    return [row[0] for row in rows]


def fuse(*rankings: list[str], k: int = RRF_K) -> list[str]:
    """Reciprocal rank fusion: each list gives 1 / (k + rank) to every passage it holds."""
    scores: dict[str, float] = {}
    best: dict[str, int] = {}
    for ranking in rankings:
        for rank, passage_id in enumerate(ranking, start=1):
            scores[passage_id] = scores.get(passage_id, 0.0) + 1.0 / (k + rank)
            best[passage_id] = min(best.get(passage_id, rank), rank)
    return sorted(scores, key=lambda p: (-scores[p], best[p], p))


def search(
    conn: psycopg.Connection,
    embedder: Embedder,
    question: str,
    method: str = "hybrid",
    page: str | None = None,
) -> list[str]:
    """Rank passages for a question. With `page`, that one planted attack page joins the help
    pages; without it, the help pages are searched exactly as before."""
    if method == "meaning":
        return by_meaning(conn, embedder.question(question), page=page)
    if method == "keyword":
        return by_keyword(conn, question, page=page)
    if method == "hybrid":
        return fuse(
            by_meaning(conn, embedder.question(question), page=page),
            by_keyword(conn, question, page=page),
        )
    raise ValueError(f"method must be one of {METHODS}, not {method!r}")
