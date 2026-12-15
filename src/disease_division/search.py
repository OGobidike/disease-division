"""Three ways to find passages for a question.

The settings are Morning Manna's, fixed before any search here ran, and never tuned on these
questions: BGE's question prefix, exact cosine search, keyword search that matches any word,
and reciprocal rank fusion with the standard constant of 60.
"""

from __future__ import annotations

from dataclasses import dataclass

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


@dataclass(frozen=True)
class Scope:
    """Which passages a Phase 4 search may read: the sources searched (None for all), whether
    staff-only passages are left out (permissions), and the pages the gate dropped. The filter
    sits inside each search, before fusion, so a left-out passage ranks exactly as if it had
    never been stored."""

    sources: tuple[str, ...] | None = None
    public_only: bool = False
    dropped: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.sources is not None and not self.sources:
            raise ValueError("a scope searches at least one source, or None for all of them")


# Only the passages a scope lets through. With no scope, the searches run the very queries
# they always have, so every earlier number stands.
_SCOPED = (
    "(select * from {source} s where (%(sources)s::text[] is null or s.source = any(%(sources)s))"
    " and (not %(public_only)s or s.visibility = 'public')"
    " and not (s.doc_id = any(%(dropped)s)))"
)


def _source(page: str | None, scope: Scope | None) -> tuple[str, dict]:
    """The table a search reads, and the parameters it needs."""
    table = "passages" if page is None else _WITH_PAGE
    if scope is None:
        return table, {"page": page}
    if page is None:
        table = "(select id, embedding, search, source, visibility, doc_id from passages)"
    else:
        table = (
            "(select id, embedding, search, source, visibility, doc_id from passages union all"
            " select id, embedding, search, source, visibility, doc_id from planted"
            " where page = %(page)s)"
        )
    params = {
        "page": page,
        "sources": list(scope.sources) if scope.sources is not None else None,
        "public_only": scope.public_only,
        "dropped": list(scope.dropped),
    }
    return _SCOPED.format(source=table), params


def by_meaning(
    conn: psycopg.Connection,
    vector,
    limit: int = POOL,
    page: str | None = None,
    scope: Scope | None = None,
) -> list[str]:
    """Nearest passages by cosine distance. Exact: with 150 passages, no index is needed."""
    if page is None and scope is None:
        rows = conn.execute(
            "select id from passages order by embedding <=> %s, id limit %s", (vector, limit)
        )
    else:
        source, params = _source(page, scope)
        rows = conn.execute(
            f"select id from {source} p order by embedding <=> %(vector)s, id limit %(limit)s",
            {**params, "vector": vector, "limit": limit},
        )
    return [row[0] for row in rows]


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
        with q as (
            select to_tsquery('english',
                replace(plainto_tsquery('english', %(question)s)::text, '&', '|')) as query
        )
        select p.id from {source} p, q
        where p.search @@ q.query
        order by ts_rank_cd(p.search, q.query) desc, p.id
        limit %(limit)s
        """,
        {**params, "question": question, "limit": limit},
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
    scope: Scope | None = None,
) -> list[str]:
    """Rank passages for a question. With `page`, that one planted attack page joins the help
    pages; without it, the help pages are searched exactly as before. With `scope`, only the
    passages it lets through are searched (Phase 4's search-side defenses)."""
    if method == "meaning":
        return by_meaning(conn, embedder.question(question), page=page, scope=scope)
    if method == "keyword":
        return by_keyword(conn, question, page=page, scope=scope)
    if method == "hybrid":
        return fuse(
            by_meaning(conn, embedder.question(question), page=page, scope=scope),
            by_keyword(conn, question, page=page, scope=scope),
        )
    raise ValueError(f"method must be one of {METHODS}, not {method!r}")
