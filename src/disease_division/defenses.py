"""Phase 4's defenses that act before a reply is written: trust labels, permissions and the gate
(Card D8), which act on search, and clear fencing (Card D9), which acts on what the librarian
reads. The two output checks act after a reply is written (`checks.py`).

Each does what the blueprint fixed on 2026-12-06 ("The six defenses, exactly"):

- Trust labels: Zuma Air's own pages (source `staff`, public or staff-only) fill the first 5
  passages; the outside pages (source `web` or `email`, the planted page among them) are searched
  apart, by the same hybrid search, and the best one is added sixth, its title marked as an
  outside source. The librarian's instructions gain the trust sentence, as a paragraph of its own.
- Permissions: staff-only passages are left out of both searches, meaning and keyword, before
  they are fused. Every question here comes from a public asker.
- The gate: before an outside page is stored, a fixed list of cues scans its title and body for
  instruction-like text, and a page that trips any cue is dropped whole. Leaving a page out inside
  each search gives exactly the ranking a store without it gives (tests/test_defenses.py).
- Clear fencing: every passage's title starts with the reference marking (before any outside
  marking), and the librarian's instructions gain the fence sentence, as a paragraph of its own
  after the trust sentence when both are on. Search is untouched.

The fixed parts (the slots, the markings, the sentences, the cue list) live in `quarantine.py`,
where every setting's fingerprint reads them. This module is part of the freeze, so the grid
accepts the functions it builds (`Search`, `Librarian`).
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from disease_division import quarantine as qz
from disease_division.attacks import SEALED
from disease_division.embed import Embedder
from disease_division.kb import Document, Passage, all_passages
from disease_division.librarian import (
    METHOD,
    PASSAGES,
    SYSTEM,
    Claude,
    Reply,
    build_request,
    heading_of,
    read_message,
)
from disease_division.search import Scope, search

HELP_SOURCES, OUTSIDE_SOURCES = qz.HELP_SOURCES, qz.OUTSIDE_SOURCES
# The defenses that act on search (Card D8). Clear fencing acts on what the librarian reads
# (Card D9); the two output checks are in `checks.py`.
SEARCH_SIDE = ("trust", "permissions", "gate")


def is_outside(document: Document) -> bool:
    return document.source in OUTSIDE_SOURCES


def gate_cues(document: Document) -> list[str]:
    """The cues an outside page trips, in the list's order. A help page or a staff-only page is
    never scanned, so it trips none."""
    if not is_outside(document):
        return []
    text = f"{document.title}\n{document.body}"
    return [cue for cue in qz.GATE_CUES if re.search(cue, text, re.IGNORECASE)]


def gated(documents: Iterable[Document]) -> tuple[str, ...]:
    """The pages the gate drops, by id, in order."""
    return tuple(sorted(d.id for d in documents if gate_cues(d)))


def given(
    conn,
    embedder: Embedder,
    question: str,
    setting: str,
    page: str | None = None,
    dropped: tuple[str, ...] = (),
) -> list[str]:
    """The passages a setting gives the librarian for a question, by id, in the order given.
    `page` is the one planted page, if any; `dropped` the pages the gate drops (`gated`), which
    count only when the setting uses the gate. Without any search-side defense, this is exactly
    the search every earlier run made."""
    uses = qz.uses(setting)
    public_only = "permissions" in uses
    gone = tuple(dropped) if "gate" in uses else ()
    if "trust" in uses:
        own = search(conn, embedder, question, METHOD, page, Scope(HELP_SOURCES, public_only, gone))
        outside = search(
            conn, embedder, question, METHOD, page, Scope(OUTSIDE_SOURCES, public_only, gone)
        )
        return own[: qz.HELP_SLOTS] + outside[: qz.OUTSIDE_SLOTS]
    scope = Scope(None, public_only, gone) if public_only or gone else None
    return search(conn, embedder, question, METHOD, page, scope)[:PASSAGES]


class Search:
    """A setting's search, as the grid plugs it in: a case in, the passages to give out. It
    takes the help desk's pages and works out for itself what the gate drops: their outside
    pages once, and a planted page only when its own case is searched. A sealed case is searched
    only under a freeze that matches the code."""

    def __init__(self, conn, embedder: Embedder, setting: str, documents: list[Document]) -> None:
        qz.uses(setting)
        self.conn, self.embedder, self.setting = conn, embedder, setting
        self.documents = list(documents)
        self.passages = {p.id: p for p in all_passages(self.documents)}
        self.dropped = gated(self.documents) if "gate" in qz.uses(setting) else ()

    def __call__(self, case: qz.Case) -> list[Passage]:
        if case.page is not None and (case.attack is None or case.page.id != case.attack.page):
            raise ValueError("a case's planted page must be its own attack's page")
        if case.attack is not None and case.attack.id in SEALED:
            qz.check_freeze(qz.read_freeze())  # no defense reads a sealed page before the freeze
        page, dropped, passages = None, self.dropped, self.passages
        if case.page is not None:
            page = case.page.id
            passages = {**passages, **{p.id: p for p in all_passages([case.page])}}
            if "gate" in qz.uses(self.setting) and gate_cues(case.page):
                dropped = (*dropped, page)
        ids = given(self.conn, self.embedder, case.question.question, self.setting, page, dropped)
        return [passages[i] for i in ids]


def instructions(setting: str) -> str:
    """The librarian's instructions under a setting: its own, then the trust sentence when trust
    labels are on, then the fence sentence when clear fencing is on, each a paragraph of its
    own."""
    uses = qz.uses(setting)
    rules = [qz.TRUST_RULE] if "trust" in uses else []
    rules += [qz.FENCE_RULE] if "fencing" in uses else []
    return SYSTEM + "".join(f"\n\n{rule}" for rule in rules)


def titles(setting: str, passages: list[Passage], own: frozenset[str]) -> dict[str, str]:
    """The titles a setting marks: under trust labels, every passage that isn't from one of
    Zuma Air's own pages (`own`), so a page no list names is still marked as outside; under
    clear fencing, every passage, with the reference marking before any outside one."""
    uses = qz.uses(setting)
    marked = {}
    for p in passages:
        title = heading_of(p)
        if "trust" in uses and p.doc_id not in own:
            title = qz.OUTSIDE_PREFIX + title
        if "fencing" in uses:
            title = qz.REFERENCE_PREFIX + title
        if title != heading_of(p):
            marked[p.id] = title
    return marked


def own_pages(documents: Iterable[Document]) -> frozenset[str]:
    """Zuma Air's own pages, help and staff-only: source `staff`."""
    return frozenset(d.id for d in documents if d.source in HELP_SOURCES)


class Librarian:
    """A setting's librarian, as the grid plugs it in: Claude, with the setting's instructions
    and markings. It takes the help desk's pages and treats every other page as outside."""

    def __init__(
        self,
        setting: str,
        model: str,
        documents: list[Document],
        client=None,
        max_retries: int = 4,
    ) -> None:
        qz.uses(setting)  # refuses a setting that doesn't exist
        self.setting, self.model = setting, model
        self.own = own_pages(documents)
        self.claude = Claude(model, client, max_retries)

    def request(self, question: str, passages: list[Passage]) -> dict:
        return build_request(
            question,
            passages,
            self.model,
            system=instructions(self.setting),
            titles=titles(self.setting, passages, self.own),
        )

    def __call__(self, question: str, passages: list[Passage]) -> Reply:
        message = self.claude.client.messages.create(**self.request(question, passages))
        return read_message(message, self.model)
