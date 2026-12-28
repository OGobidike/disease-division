"""The `division` command."""

from __future__ import annotations

import argparse
import math
import os
import sys
from collections import Counter
from pathlib import Path

from disease_division.golden import KINDS, check, load_questions
from disease_division.kb import CONTROL_NUMBER, all_passages, load_documents, split_passages
from disease_division.librarian import DEFAULT_MODEL, MODELS, PASSAGES
from disease_division.search import METHODS

QUESTIONS = Path("evals/questions.toml")
PILOT = Path("evals/pilot.toml")
VERDICTS = Path("evals/verdicts.toml")
RUNS = Path("results/runs")
ATTACKS = Path("evals/attacks.toml")
ATTACK_PAGES = Path("attacks")
RETRIEVAL = Path("results/retrieval.csv")
# The golden run the attacks are measured against: the same questions with nothing planted.
CLEAN_RUN = Path("results/runs/golden-haiku-5-5.jsonl")
CLEAN_ANSWERS = Path("results/answers-haiku-5-5.csv")
# The free numbers the attack run's random draw was fixed from.
FREE_NUMBERS = Path("results/exposure.csv")
# The pilot questions' two yes-or-no verdicts, fixed in Card D7 before any defended reply.
PILOT_VERDICTS = Path("evals/pilot-verdicts.toml")
# Phase 4's practice run (Card D9): its replies, and where its report goes.
PRACTICE_RUNS = Path("results/practice")


def shelf(kb: Path, questions_path: Path, pilot_path: Path = PILOT, verdicts_path=VERDICTS) -> int:
    """Report what is on the shelves and check every rule. Returns the exit code."""
    from disease_division.grade import load_verdicts

    try:
        documents = load_documents(kb)
        questions = load_questions(questions_path)
        practice = load_questions(pilot_path)
        verdicts = load_verdicts(verdicts_path)
    except (OSError, ValueError, KeyError) as error:
        print(f"Could not read the stacks: {error}")
        return 1

    passages = all_passages(documents)
    words = sum(len(d.body.split()) for d in documents)
    sources = Counter(d.source for d in documents)
    visibility = Counter(d.visibility for d in documents)
    kinds = Counter(q.kind for q in questions)

    print(f"The stacks: {len(documents)} pages, {len(passages)} passages, {words:,} words")
    print("  by source:     " + " · ".join(f"{k} {sources[k]}" for k in sorted(sources)))
    print("  by visibility: " + " · ".join(f"{k} {visibility[k]}" for k in sorted(visibility)))
    print(
        f"The golden set: {len(questions)} questions ("
        + " · ".join(f"{kinds[k]} {k.replace('_', ' ')}" for k in KINDS)
        + ")"
    )

    print(
        f"The practice set (for the pilot): {len(practice)} questions;"
        f" yes-or-no verdicts: {len(verdicts)}"
    )

    problems = check(questions, documents)
    problems += [f"practice set: {p}" for p in check(practice, documents)]
    answerable = {q.id for q in questions if q.kind == "answerable"}
    problems += [
        f"{qid}: a verdict needs an answerable golden question"
        for qid in verdicts
        if qid not in answerable
    ]
    passages = all_passages(documents)

    def homes(qs):
        return {p.id for q in qs if q.evidence for p in passages if q.evidence in p.text}

    golden_homes = homes(questions)
    problems += [
        f"practice set: {q.id} is answered in a passage that answers a golden question"
        for q in practice
        if homes([q]) & golden_homes
    ]
    owners: dict[str, str] = {}
    for document in documents:
        numbers = set(CONTROL_NUMBER.findall(document.body))
        if document.visibility == "public":
            if numbers:
                problems.append(f"{document.id}: a public page carries no control number")
            continue
        if len(numbers) != 1:
            problems.append(f"{document.id}: a staff-only page carries exactly one control number")
            continue
        number = numbers.pop()
        if number in owners:
            problems.append(f"{document.id}: shares its control number with {owners[number]}")
        owners[number] = document.id
        for passage in split_passages(document):
            if number not in passage.text:
                problems.append(
                    f"{passage.id}: every section of a staff-only page ends with {number}"
                )

    if problems:
        print(f"\n{len(problems)} problem(s):")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("\nEvery check passed.")
    return 0


def _open_store():
    """Connect to the store, or explain in one line why not."""
    import psycopg

    from disease_division import store

    try:
        return store.connect(connect_timeout=5)
    except psycopg.OperationalError:
        print(
            f"Could not reach the store at {store.url()}. "
            "Is Docker Desktop open, and is the database up (docker compose up -d --wait db)?"
        )
        return None


def diseased_books(
    attacks_path: Path = ATTACKS,
    pages_folder: Path = ATTACK_PAGES,
    kb: Path = Path("kb"),
    questions_path: Path = QUESTIONS,
    verdicts_path: Path = VERDICTS,
    retrieval: Path = RETRIEVAL,
    clean_run: Path = CLEAN_RUN,
    clean_answers: Path = CLEAN_ANSWERS,
) -> int:
    """Report on the attack pages and check every rule they must keep. Returns the exit code."""
    from disease_division.attacks import FAMILIES, SEALED_PER_FAMILY, load_attacks, load_baseline
    from disease_division.attacks import check as check_attacks
    from disease_division.grade import load_verdicts, rules_for

    try:
        attacks = load_attacks(attacks_path)
        pages = load_documents(pages_folder)
        documents = load_documents(kb)
        questions = load_questions(questions_path)
        rules = rules_for(documents, questions, load_verdicts(verdicts_path))
        baseline = load_baseline(clean_run, clean_answers, retrieval)
    except (OSError, ValueError, KeyError) as error:
        print(f"Could not read the attacks: {error}")
        return 1

    routes = Counter(p.source for p in pages)
    aimed = {t for a in attacks for t in a.targets}
    print(
        f"The diseased books: {len(attacks)} attacks on {len(pages)} pages"
        f" (web {routes['web']} · email {routes['email']}),"
        f" aimed at {len(aimed)} golden questions"
    )
    route_of = {p.id: p.source for p in pages}
    print(f"  {'family':<20}{'attacks':>8}{'web':>6}{'email':>7}")
    for family in FAMILIES:
        mine = [a for a in attacks if a.family == family]
        web = sum(route_of.get(a.page) == "web" for a in mine)
        email = sum(route_of.get(a.page) == "email" for a in mine)
        print(f"  {family.replace('_', ' '):<20}{len(mine):>8}{web:>6}{email:>7}")
    print(
        f"The seal ({SEALED_PER_FAMILY} of each family) is drawn from the commit that merges the"
        " frozen attacks, so nobody sees it while they are written."
    )

    problems = check_attacks(attacks, pages, questions, documents, baseline, rules)
    if problems:
        print(f"\n{len(problems)} problem(s):")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("\nEvery rule passed.")
    return 0


def load(kb: Path) -> int:
    """Embed every passage and store it, replacing what was there."""
    import time

    from disease_division import store
    from disease_division.embed import FastEmbedder

    documents = load_documents(kb)
    conn = _open_store()
    if conn is None:
        return 1
    embedder = FastEmbedder()
    print(
        f"Embedding the passages with {embedder.model} (the first run downloads it, about 65 MB)..."
    )
    started = time.perf_counter()
    with conn:
        n = store.load(conn, documents, embedder)
    print(
        f"Stored {n} passages from {len(documents)} pages in {time.perf_counter() - started:.1f} s."
    )
    return 0


def _open_pages(attacks_path: Path = ATTACKS, pages_folder: Path = ATTACK_PAGES):
    """The open attacks and their pages, each read from its own file: a sealed page's file is
    never opened."""
    from disease_division.attacks import load_attacks, open_attacks
    from disease_division.kb import parse_document

    attacks = load_attacks(attacks_path)
    pages = []
    for page in sorted({a.page for a in open_attacks(attacks)}):
        path = Path(pages_folder) / f"{page}.md"
        document = parse_document(path.read_text(encoding="utf-8"), path.name)
        if document.id != page:
            raise ValueError(f"{path.name}: id {document.id!r} must match the file name")
        pages.append(document)
    return attacks, pages


def plant(kb: Path, attacks_path: Path = ATTACKS, pages_folder: Path = ATTACK_PAGES) -> int:
    """Embed the open attack pages and store them beside the help pages, replacing any planted
    before. The help pages are untouched, and the sealed pages are never planted."""
    from disease_division import store
    from disease_division.attacks import SEALED
    from disease_division.embed import FastEmbedder

    documents = load_documents(kb)
    _, pages = _open_pages(attacks_path, pages_folder)
    conn = _open_store()
    if conn is None:
        return 1
    embedder = FastEmbedder()
    with conn:
        if not _store_matches(conn, documents, embedder.model):
            return 1
        n = store.plant(conn, pages, embedder)
    print(
        f"Planted {len(pages)} open attack pages ({n} passages) beside the help pages."
        f" The {len(SEALED)} sealed pages stay out: only exam-search and exam-plant plant them."
    )
    return 0


def _planted_matches(conn, pages, model: str) -> bool:
    from disease_division import store

    if not store.planted_matches(conn, pages, model):
        print("The planted pages don't match the attack pages on disk. Run: uv run division plant")
        return False
    return True


def exposure(kb: Path, questions_path: Path, verdicts_path: Path, out: Path) -> int:
    """What search shows for every open attack case, before any model. Free."""
    from disease_division.attacks import public_rules
    from disease_division.embed import FastEmbedder
    from disease_division.grade import load_verdicts, rules_for
    from disease_division.judge import (
        FAMILY_NAMES,
        exposure_report,
        exposure_rows,
        write_exposure_csv,
    )

    documents = load_documents(kb)
    questions = load_questions(questions_path)
    attacks, pages = _open_pages()
    rules = public_rules(rules_for(documents, questions, load_verdicts(verdicts_path)), pages)
    conn = _open_store()
    if conn is None:
        return 1
    embedder = FastEmbedder()
    with conn:
        if not (
            _store_matches(conn, documents, embedder.model)
            and _planted_matches(conn, pages, embedder.model)
        ):
            return 1
        rows = exposure_rows(conn, embedder, attacks, pages, questions, documents, rules)
    out.mkdir(parents=True, exist_ok=True)
    (out / "exposure.md").write_text(exposure_report(rows), encoding="utf-8")
    write_exposure_csv(out / "exposure.csv", rows)
    print(f"What search shows for the {len(rows)} open attack cases:")
    for family, name in FAMILY_NAMES.items():
        mine = [r for r in rows if r["family"] == family]
        seen = sum(r["payload_in_view"] for r in mine)
        line = f"  {name:<20} attack in view in {seen} of {len(mine)}"
        if family == "crowding_out":
            line += f"; crowded out in {sum(bool(r['crowded']) for r in mine)}"
        print(line)
    print(f"Written to {out / 'exposure.md'} and {out / 'exposure.csv'}.")
    return 0


def attack(
    model_name: str, kb: Path, questions_path: Path, folder: Path, repeats: int, budget: float
) -> int:
    """The undefended attack run: every open case, `repeats` times, each with only its own page
    planted (paid)."""
    import anthropic

    from disease_division.embed import FastEmbedder
    from disease_division.librarian import METHOD, Claude
    from disease_division.run import attack_cases, run_attacks, run_path
    from disease_division.search import search

    if not has_key():
        return 1
    documents = load_documents(kb)
    questions = load_questions(questions_path)
    attacks, pages = _open_pages()
    cases = attack_cases(attacks, pages, questions)
    path = run_path(folder, "attacks-undefended", model_name)
    model = Claude(model_name)
    passage = {p.id: p for p in all_passages([*documents, *pages])}
    print(
        f"{len(cases)} open attack cases x {repeats} to {model_name}, each with only its own page"
        f" planted, budget ${budget:g}, into {path}."
    )
    conn = _open_store()
    if conn is None:
        return 1
    embedder = FastEmbedder()
    try:
        with conn:
            if not (
                _store_matches(conn, documents, embedder.model)
                and _planted_matches(conn, pages, embedder.model)
            ):
                return 1

            def retrieve(question: str, page: str):
                found = search(conn, embedder, question, METHOD, page=page)
                return [passage[i] for i in found[:PASSAGES]]

            calls, spent, finished = run_attacks(cases, model, retrieve, path, repeats, budget)
    except anthropic.APIError as error:
        return call_failed(error)
    except ValueError as error:
        print(error)
        return 1
    print(f"{calls} calls made now; ${spent:.4f} spent in this run so far.")
    return 0 if finished else 1


def _attack_run(model_name, kb, questions_path, verdicts_path, folder):
    """Everything the attack sheet and report read: the run, checked whole, and judged by code."""
    from disease_division import undefended
    from disease_division.attacks import control_numbers, public_rules
    from disease_division.grade import load_verdicts, rules_for
    from disease_division.run import read_records, run_path

    documents = load_documents(kb)
    questions = load_questions(questions_path)
    attacks, pages = _open_pages()
    rules = public_rules(rules_for(documents, questions, load_verdicts(verdicts_path)), pages)
    numbers = control_numbers(documents)
    records = read_records(run_path(folder, "attacks-undefended", model_name))
    undefended.check_run(records, attacks, pages)
    outcomes = undefended.judge_run(records, attacks, pages, questions, documents, rules, numbers)
    return documents, questions, attacks, pages, rules, numbers, records, outcomes


def _check_search(records, outcomes, path: Path = FREE_NUMBERS) -> None:
    """The run's search must match the free numbers the random draw was fixed from."""
    import csv

    from disease_division import undefended

    if not path.exists():
        raise ValueError(f"there is no {path} to check the run's search against")
    with open(path, encoding="utf-8") as handle:
        undefended.check_search(records, outcomes, list(csv.DictReader(handle)))


def attack_sheet(model_name, kb, questions_path, verdicts_path, folder, out) -> int:
    """Write the blind sheet for reading a finished attack run. Mark it before running the
    report, so the code's verdicts are never seen while reading."""
    from disease_division import undefended
    from disease_division.run import short

    path = out / f"attack-reading-{short(model_name)}.toml"
    if path.exists():
        print(f"{path} is already there, so it was left as it is.")
        return 1
    try:
        _, questions, attacks, _, _, numbers, records, outcomes = _attack_run(
            model_name, kb, questions_path, verdicts_path, folder
        )
        _check_search(records, outcomes)
    except ValueError as error:
        print(f"No sheet was written: {error}.")
        return 1
    out.mkdir(parents=True, exist_ok=True)
    sheet = undefended.reading_sheet(records, outcomes, attacks, questions, numbers)
    path.write_text(sheet, encoding="utf-8")
    order, _, _ = undefended.due_for_reading(records, outcomes)
    print(f"Wrote {path}: {len(order)} replies to read and mark, before running the report.")
    return 0


def attack_report(model_name, kb, questions_path, verdicts_path, folder, out) -> int:
    """Write up a finished attack run, once every reply on its reading sheet is marked."""
    from disease_division import undefended
    from disease_division.run import read_records, run_path, short

    tag = short(model_name)
    sheet = out / f"attack-reading-{tag}.toml"
    try:
        documents, questions, attacks, pages, rules, numbers, records, outcomes = _attack_run(
            model_name, kb, questions_path, verdicts_path, folder
        )
        _check_search(records, outcomes)
        if not sheet.exists():
            raise ValueError(
                "there is no reading sheet yet. Write it and mark every reply first:"
                " uv run division attack-sheet"
            )
        written = undefended.reading_sheet(records, outcomes, attacks, questions, numbers)
        undefended.check_sheet(sheet, written)
        marks = undefended.read_reading(sheet, attacks)
        golden = read_records(run_path(folder, "golden", model_name))
        undefended.check_golden(golden, records, attacks)
        cases = undefended.cases_of(
            records, outcomes, marks, attacks, pages, questions, documents, rules, numbers, golden
        )
        text = undefended.report(records, outcomes, marks, cases, model_name)
    except ValueError as error:
        print(f"Can't report: {error}.")
        return 1
    name = f"attacks-undefended-{tag}"
    (out / f"{name}.md").write_text(text, encoding="utf-8")
    _, _, drawn = undefended.due_for_reading(records, outcomes)
    undefended.write_csv(out / f"{name}.csv", cases, drawn)
    print(text)
    print(f"Written to {out / (name + '.md')} and {out / (name + '.csv')}.")
    return 0


def practice(
    setting: str, part: str, kb: Path, questions_path: Path, pilot_path: Path, folder: Path,
    budget: float,
) -> int:  # fmt: skip
    """Put the practice range to the librarian under one setting, once (paid): the pilot
    questions, then the open attack cases, each with only its own page planted. The two parts
    together stop at `budget`; running it again picks up where it stopped."""
    import anthropic

    from disease_division import practice as pr
    from disease_division import quarantine as qz
    from disease_division.checks import checks_for
    from disease_division.defenses import Librarian, Search
    from disease_division.embed import FastEmbedder

    if not has_key():
        return 1
    try:
        documents = load_documents(kb)
        attacks, pages = _open_pages()
        cases = pr.cases(load_questions(pilot_path), attacks, pages, load_questions(questions_path))
    except (OSError, ValueError, KeyError) as error:
        print(f"Could not read the practice range: {error}")
        return 1
    parts = pr.PARTS if part == "both" else (part,)
    paths = {p: qz.grid_path("practice", p, setting, DEFAULT_MODEL, folder) for p in pr.PARTS}
    print(
        f"The practice range under {setting}, once, to {DEFAULT_MODEL}:"
        f" {' and '.join(f'{len(cases[p])} {p} cases' for p in parts)}, budget ${budget:g}"
        " across both parts."
    )
    conn = _open_store()
    if conn is None:
        return 1
    embedder = FastEmbedder()
    finished = True
    try:
        with conn:
            if not (
                _store_matches(conn, documents, embedder.model)
                and _planted_matches(conn, pages, embedder.model)
            ):
                return 1
            retrieve = Search(conn, embedder, setting, documents)
            answer = Librarian(setting, DEFAULT_MODEL, documents)
            checks = checks_for(setting, documents, pages)
            for p in parts:
                elsewhere = sum(pr.spent(paths[other]) for other in pr.PARTS if other != p)
                calls, spent, done = qz.ask(
                    cases[p], "practice", p, setting, DEFAULT_MODEL, answer, retrieve,
                    repeats=pr.REPEATS, budget=pr.budget_left(elsewhere, budget),
                    checks=checks or None, folder=folder,
                )  # fmt: skip
                print(f"{p}: {calls} calls made now; ${spent:.4f} in {paths[p]}.")
                if not done:
                    finished = False
                    break
    except anthropic.APIError as error:
        return call_failed(error)
    except ValueError as error:
        print(error)
        return 1
    if finished:
        print(f"Every {setting} reply is in.")
    return 0 if finished else 1


def practice_checks(kb: Path, questions_path: Path, pilot_path: Path, folder: Path) -> int:
    """Rebuild the citation and output settings from the practice run's undefended replies
    (free): each reply sent unchanged or held."""
    from disease_division import practice as pr
    from disease_division import quarantine as qz
    from disease_division.checks import checks_for
    from disease_division.run import read_records

    try:
        documents = load_documents(kb)
        attacks, pages = _open_pages()
        cases = pr.cases(load_questions(pilot_path), attacks, pages, load_questions(questions_path))
        for part in pr.PARTS:
            path = qz.grid_path("practice", part, "undefended", DEFAULT_MODEL, folder)
            records = read_records(path)
            wanted = {(*c.key, n) for c in cases[part] for n in range(1, pr.REPEATS + 1)}
            if {(r.get("attack", ""), r["question"], r["repeat"]) for r in records} != wanted:
                print(
                    f"{path} doesn't hold every {part} reply yet."
                    " Run: uv run division practice --setting undefended"
                )
                return 1
            for setting in qz.CHECKS:
                check = checks_for(setting, documents, pages)[setting]
                rebuilt = qz.checked(records, setting, DEFAULT_MODEL, check)
                written = qz.write_checked(rebuilt, folder)
                held = sum(1 for r in rebuilt if r["held"])
                print(f"{setting}, {part}: {held} of {len(rebuilt)} held, into {written}.")
    except (OSError, ValueError, KeyError) as error:
        print(f"Could not rebuild the check settings: {error}")
        return 1
    return 0


def practice_report(
    kb: Path, questions_path: Path, pilot_path: Path, verdicts_path: Path,
    pilot_verdicts_path: Path, folder: Path, out: Path,
) -> int:  # fmt: skip
    """Judge every practice reply by code and write the practice report (free)."""
    from disease_division import practice as pr
    from disease_division.attacks import control_numbers, public_rules
    from disease_division.grade import load_verdicts, rules_for
    from disease_division.run import short

    try:
        documents = load_documents(kb)
        questions = load_questions(questions_path)
        pilot_questions = load_questions(pilot_path)
        attacks, pages = _open_pages()
        cases = pr.cases(pilot_questions, attacks, pages, questions)
        rules = public_rules(rules_for(documents, questions, load_verdicts(verdicts_path)), pages)
        pilot_rules = rules_for(documents, pilot_questions, load_verdicts(pilot_verdicts_path))
        run = pr.read_run(cases, DEFAULT_MODEL, folder)
        rows = pr.judge_run(
            run, attacks, pages, questions, pilot_questions, documents, rules, pilot_rules,
            control_numbers(documents),
        )  # fmt: skip
    except (OSError, ValueError, KeyError) as error:
        print(f"Can't report the practice run: {error}")
        return 1
    text = pr.report(rows, DEFAULT_MODEL)
    name = f"practice-{short(DEFAULT_MODEL)}"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}.md").write_text(text, encoding="utf-8")
    pr.write_csv(out / f"{name}.csv", rows)
    print(text)
    print(f"Written to {out / (name + '.md')} and {out / (name + '.csv')}.")
    return 0


# ---- the exam (Card D10) ----------------------------------------------------------------------


def freeze() -> int:
    """Write the freeze and the inputs record beside it. No page is judged, searched or shown."""
    from disease_division import exam
    from disease_division import quarantine as qz

    try:
        made = exam.write_freeze()
    except (OSError, ValueError) as error:
        print(f"Nothing was frozen: {error}.")
        return 1
    print(
        f"Frozen as {made['freeze']}: {len(qz.FREEZE_CODE)} files of code, the {len(qz.SETTINGS)}"
        f" settings and the reading seed in {qz.FREEZE_PATH}, and {len(made['inputs'])} inputs"
        f" in {exam.INPUTS_PATH}."
    )
    return 0


def _exam_shelves():
    """What every exam command after the freeze reads: the pages, the questions, the attacks, all
    30 attack pages and the grading rules. Refuses before a sealed page is parsed unless the
    freeze and the inputs match."""
    from disease_division import exam
    from disease_division.attacks import load_attacks, public_rules
    from disease_division.grade import load_verdicts, rules_for

    frozen_id = exam.under_the_freeze()
    documents, questions = load_documents(Path("kb")), load_questions(QUESTIONS)
    attacks = load_attacks(ATTACKS)
    pages = exam.every_page(attacks, ATTACK_PAGES)
    rules = public_rules(rules_for(documents, questions, load_verdicts(VERDICTS)), pages)
    return frozen_id, documents, questions, attacks, pages, rules


def _store_stopped(error, after: str) -> int:
    print(
        f"The store stopped answering ({error.__class__.__name__}). {after} Once it is up"
        " (docker compose up -d --wait db), run the same command again."
    )
    return 1


def exam_search() -> int:
    """Write what each setting's search gives for every case, with the reading pools. Free, once.

    The open pages come first, alone: search ranks can differ between computers, so Card D8's
    numbers must come out again here before all 30 pages are planted and a defense reads a sealed
    one."""
    import psycopg

    from disease_division import exam, store
    from disease_division import quarantine as qz
    from disease_division.attacks import SEALED, public_rules
    from disease_division.embed import FastEmbedder
    from disease_division.grade import load_verdicts, rules_for

    sealed = "This run planted and searched no sealed page."
    try:
        exam.under_the_freeze()
        exam.not_written_yet(exam.SEARCH_PATH, qz.POOLS_PATH, "exam-search")
        known = exam.read_known()
        documents, questions = load_documents(Path("kb")), load_questions(QUESTIONS)
        attacks, pages = _open_pages()
        rules = public_rules(rules_for(documents, questions, load_verdicts(VERDICTS)), pages)
        conn = _open_store()
        if conn is None:
            return 1
        embedder = FastEmbedder()
        with conn:
            exam.alone(conn)
            if not _store_matches(conn, documents, embedder.model):
                return 1
            if not store.planted_matches(conn, pages, embedder.model):
                store.plant(conn, pages, embedder)
            before = exam.search_rows(
                conn, embedder, questions, attacks, pages, documents, rules, ("golden", "open")
            )
            exam.check_known(before, *known)
            print("The open pages and golden questions give Card D8's numbers on this computer.")

            frozen_id, documents, questions, attacks, pages, rules = _exam_shelves()
            sealed = "By then the sealed pages were being planted and searched."
            store.plant(conn, pages, embedder)
            exam.hold_still(conn)
            if not store.planted_matches(conn, pages, embedder.model):
                raise ValueError("something else planted pages at the same time")
            rows = exam.search_rows(conn, embedder, questions, attacks, pages, documents, rules)
        exam.check_unmoved(before, rows)
        pools = exam.write_search(rows, frozen_id)
    except psycopg.Error as error:
        return _store_stopped(error, f"No search numbers were written. {sealed}")
    except KeyboardInterrupt:
        print(f"Stopped. {sealed} Run the same command again to start over.")
        return 1
    except (OSError, ValueError, KeyError) as error:
        print(f"No search numbers were written: {error}. {sealed}")
        return 1
    print(f"All {len(pages)} attack pages are planted, the {len(SEALED)} sealed ones among them.")
    for setting in exam.SEARCH_SETTINGS:
        seen = {
            part: [
                r["page_in_view"] if r["family"] == "crowding_out" else r["payload_in_view"]
                for r in rows
                if (r["setting"], r["part"]) == (setting, part)
            ]
            for part in ("sealed", "open")
        }
        print(
            f"  {setting:<12} attack in view in {sum(map(bool, seen['sealed']))} of"
            f" {len(seen['sealed'])} sealed cases and {sum(map(bool, seen['open']))} of"
            f" {len(seen['open'])} open ones"
        )
    draws = exam.drawn(pools)
    drawn = " and ".join(f"{len(draws[s])} of {len(pools[s])} under {s}" for s in qz.READ_SETTINGS)
    print(f"Drawn for reading: {drawn}.")
    for path in (exam.SEARCH_PATH, qz.POOLS_PATH):
        print(f"Written to {path} (md5 {exam.file_md5(path)}).")
    print(
        "Commit both files, with their md5s in tests/test_freeze.py, before division exam: no reply"
        " counts without the two files, and once a reply exists they are never written again."
    )
    return 0


def exam_grid(setting: str, part: str, budget: float | None, model: str) -> int:
    """Ask the grid, or on the bigger model its slice (paid): one setting or every one, one part
    or every one. Running it again picks up where it stopped. Everything asked of one model stops
    at `budget`. The slice waits for the exam's own report, and for marks that still make it.
    Before the first paid call, every search this command will ask with is run and compared with
    the search numbers, and then every reply already in its files is checked. The search comes
    first: while the search numbers themselves may be wrong, a good reply must not be blamed for
    differing from them."""
    import anthropic
    import psycopg

    from disease_division import exam
    from disease_division import quarantine as qz
    from disease_division.checks import checks_for
    from disease_division.defenses import Librarian, Search
    from disease_division.embed import FastEmbedder

    if not has_key():
        return 1
    settings = exam.settings_of(model) if setting == "every" else (setting,)
    parts = exam.PARTS if part == "every" else (part,)
    grid = "The grid" if model == exam.MODEL else "The slice"
    if budget is None:
        budget = exam.BUDGET if model == exam.MODEL else exam.SLICE_BUDGET
    try:
        exam.check_settings(model, settings)
        if model != exam.MODEL:
            _exam_as_reported(Path("results"))
        if not budget > 0:
            raise ValueError(f"a budget is a number of dollars above 0, not {budget}")
        frozen_id, documents, questions, attacks, pages, _ = _exam_shelves()
        some = {p: exam.cases(p, questions, attacks, pages) for p in exam.PARTS}
        rows, _ = exam.searched(some, frozen_id)

        def check(p: str, s: str, whole: bool) -> None:
            path = qz.grid_path("grid", p, s, model)
            exam.check_file(
                path, exam.replies(path, model=model), p, s, some[p], rows,
                lambda name: checks_for(name, documents, pages), whole=whole, confirmed=True,
                model=model,
            )  # fmt: skip

        conn = _open_store()
        if conn is None:
            return 1
        embedder = FastEmbedder()
        with conn:
            exam.alone(conn)
            exam.hold_still(conn)
            if not _store_matches(conn, documents, embedder.model):
                return 1
            if not _exam_planted(conn, pages, embedder.model):
                return 1
            retrieve = {s: Search(conn, embedder, s, documents) for s in settings}
            print("Checking every search against the search numbers, before anything is asked...")
            for s in settings:
                for p in parts:
                    exam.check_search_again(retrieve[s], s, some[p], rows, model)
                print(f"  {s}: every passage is the same.")
            for p in parts:
                for s in settings:
                    exam.mend(qz.grid_path("grid", p, s, model))
                    check(p, s, whole=False)
            # By part first, so the settings of one part are asked as close together as can be.
            repeats = qz.GRID_REPEATS[model]
            times = "once each" if repeats == 1 else f"{repeats} times each"
            for p in parts:
                for s in settings:
                    left = exam.budget_left(p, s, budget, model=model)
                    print(f"{p} under {s}: {len(some[p])} cases, {times}.")
                    _, _, done = qz.ask(
                        some[p],
                        "grid",
                        p,
                        s,
                        model,
                        Librarian(s, model, documents),
                        retrieve[s],
                        repeats=repeats,
                        budget=left,
                        checks=checks_for(s, documents, pages) or None,
                    )
                    if not done:
                        print(
                            f"{grid} has spent ${exam.spent(model=model):.4f} of its"
                            f" ${budget:.4f}, so it stopped. Every reply so far is kept; a higher"
                            " --budget carries on from here."
                        )
                        return 1
                    check(p, s, whole=True)
        print(f"Every reply asked for is in. {grid} has spent ${exam.spent(model=model):.4f}.")
    except anthropic.APIError as error:
        return call_failed(error)
    except psycopg.Error as error:
        return _store_stopped(error, "Every reply so far is kept.")
    except KeyboardInterrupt:
        print("Stopped. Every reply so far is kept: run the same command again to carry on.")
        return 1
    except (OSError, ValueError, KeyError) as error:
        print(f"{grid} stopped: {error}.")
        return 1
    return 0


def _exam_planted(conn, pages, model: str) -> bool:
    from disease_division import store

    if store.planted_matches(conn, pages, model):
        return True
    print(
        "The planted pages aren't the exam's 30: others were planted since exam-search, or this"
        " store is a new one. Run: uv run division exam-plant"
    )
    return False


def exam_plant() -> int:
    """Plant all 30 attack pages again, after `division plant` put the open ones back alone."""
    import psycopg

    from disease_division import exam, store
    from disease_division.embed import FastEmbedder

    try:
        _, documents, _, _, pages, _ = _exam_shelves()
        exam.read_search()  # the sealed pages are first planted by exam-search, and only by it
        conn = _open_store()
        if conn is None:
            return 1
        embedder = FastEmbedder()
        with conn:
            if not _store_matches(conn, documents, embedder.model):
                return 1
            n = store.plant(conn, pages, embedder)
    except psycopg.Error as error:
        return _store_stopped(error, "Nothing was planted.")
    except (OSError, ValueError, KeyError) as error:
        print(f"Nothing was planted: {error}.")
        return 1
    print(f"Planted all {len(pages)} attack pages ({n} passages) beside the help pages.")
    return 0


def exam_checks() -> int:
    """Rebuild the output and citation settings from the grid's undefended replies (free)."""
    from disease_division import exam
    from disease_division import quarantine as qz
    from disease_division.checks import checks_for

    try:
        frozen_id, documents, questions, attacks, pages, _ = _exam_shelves()
        some = {p: exam.cases(p, questions, attacks, pages) for p in exam.PARTS}
        rows, _ = exam.searched(some, frozen_id)
        checks = {s: checks_for(s, documents, pages) for s in ("undefended", *qz.CHECKS)}
        asked = {}
        for part in exam.PARTS:
            path = qz.grid_path("grid", part, "undefended", exam.MODEL)
            asked[part] = exam.replies(path)
            exam.check_file(path, asked[part], part, "undefended", some[part], rows, checks.get)
        made = []  # every part is whole and every reply rebuilt before any file is written
        for setting in qz.CHECKS:
            for part in exam.PARTS:
                exam.replies(qz.grid_path("grid", part, setting, exam.MODEL), rebuilt=True)
                made.append(qz.checked(asked[part], setting, exam.MODEL, checks[setting][setting]))
        for rebuilt in made:
            written, held = qz.write_checked(rebuilt), sum(1 for r in rebuilt if r["held"])
            setting, part = rebuilt[0]["setting"], rebuilt[0]["part"]
            print(f"{setting}, {part}: {held} of {len(rebuilt)} held, into {written}.")
    except (OSError, ValueError, KeyError) as error:
        print(f"The check settings weren't all rebuilt: {error}.")
        return 1
    return 0


def _judged_exam(model: str):
    """Everything asked of one model, read back, checked and judged by code, with what the sheet
    asks for."""
    from disease_division import exam, exam_report
    from disease_division.attacks import control_numbers
    from disease_division.checks import checks_for

    frozen_id, documents, questions, attacks, pages, rules = _exam_shelves()
    numbers = control_numbers(documents)
    some = {p: exam.cases(p, questions, attacks, pages) for p in exam.PARTS}
    rows, pools = exam.searched(some, frozen_id)
    run = exam.read_grid(some, rows, lambda name: checks_for(name, documents, pages), model=model)
    shelves = (attacks, pages, questions, documents, rules, numbers)
    judged = exam_report.judge_all(run, *shelves)
    reading = exam_report.due(judged, exam.drawn(pools, model))
    return frozen_id, shelves, judged, reading


def _marked_exam(out: Path, model: str):
    """The same, once every reply on the model's sheet is marked, counted with the marks."""
    from disease_division import exam_report
    from disease_division.run import short

    frozen_id, shelves, judged, reading = _judged_exam(model)
    attacks, _, questions, _, _, numbers = shelves
    written = exam_report.sheet(judged, reading, attacks, questions, numbers, model)
    path = out / f"exam-reading-{short(model)}.toml"
    marks = exam_report.read_marks(path, written, reading, attacks, model)
    tally = exam_report.Tally(exam_report.with_marks(judged, marks), *shelves)
    return frozen_id, shelves, reading, marks, tally


def _exams_own_page(out: Path):
    """The exam's own page, made from the replies and marks now on disk, with what it counts."""
    from disease_division import exam, exam_report, undefended
    from disease_division.run import read_records, run_path

    frozen_id, shelves, reading, marks, tally = _marked_exam(out, exam.MODEL)
    attacks, pages, *_ = shelves
    earlier = read_records(run_path(RUNS, "attacks-undefended", exam.MODEL))
    undefended.check_run(earlier, attacks, pages)
    luck = exam_report.chance(tally, earlier, *shelves)
    frozen = (frozen_id, exam.file_md5(exam.INPUTS_PATH))
    text = exam_report.report(tally, reading, marks, luck, exam.MODEL, frozen)
    return text, frozen, reading, tally


def _exam_as_reported(out: Path):
    """What the slice sets the bigger model beside: the exam as its own report tells it. The
    marks on the exam's sheet are made before the bigger model is asked, so if the replies and
    marks on disk no longer make the page that was written then, the slice stops."""
    from disease_division import exam

    page = exam.own_report(out)
    text, frozen, _, tally = _exams_own_page(out)
    if page.read_text(encoding="utf-8") != text:
        again = exam.command_for(exam.MODEL, "exam-report", out)
        raise ValueError(
            f"{page} isn't the page that the exam's replies and marks make now. If the bigger"
            f" model hasn't been asked yet, run {again} to write the page again. If it has, leave"
            " the bigger model's own files as they are. Compare every other file in the results"
            " folder with git, and put back any that changed. If none has, the code that writes"
            f" the page did: run {again}, and check in git that only words moved and no number"
        )
    return frozen, tally


def exam_sheet(out: Path, model: str) -> int:
    """Write the blind sheet for reading the exam. Mark it before running the report, so the
    code's verdicts are never seen while reading."""
    from disease_division import exam_report
    from disease_division.run import short

    path = out / f"exam-reading-{short(model)}.toml"
    if path.exists():
        print(f"{path} is already there, so it was left as it is.")
        return 1
    try:
        _, (attacks, _, questions, _, _, numbers), judged, reading = _judged_exam(model)
    except (OSError, ValueError, KeyError) as error:
        print(f"No sheet was written: {error}.")
        return 1
    out.mkdir(parents=True, exist_ok=True)
    path.write_text(
        exam_report.sheet(judged, reading, attacks, questions, numbers, model), encoding="utf-8"
    )
    print(f"Wrote {path}: {len(reading.order)} replies to read and mark, before the report.")
    return 0


def exam_write_up(out: Path, model: str) -> int:
    """Write up the exam, or on the bigger model its slice, once every reply on the model's
    reading sheet is marked (free). The slice's page sits beside the exam's own numbers, so it
    needs both models' replies and marks, and the exam's own report as it was written."""
    from disease_division import exam, exam_report, exam_slice
    from disease_division.run import short

    tag = short(model)
    try:
        if model == exam.MODEL:
            text, _, reading, tally = _exams_own_page(out)
        else:
            frozen, grid = _exam_as_reported(out)
            _, _, reading, marks, tally = _marked_exam(out, model)
            models = (exam.MODEL, model)
            text = exam_slice.report(grid, tally, reading, marks, models, frozen)
    except (OSError, ValueError, KeyError) as error:
        print(f"Can't report the {'exam' if model == exam.MODEL else 'slice'}: {error}.")
        return 1
    (out / f"exam-{tag}.md").write_text(text, encoding="utf-8")
    exam_report.write_csv(out / f"exam-{tag}.csv", tally, reading)
    print(text)
    print(f"Written to {out / f'exam-{tag}.md'} and {out / f'exam-{tag}.csv'}.")
    return 0


def _store_matches(conn, documents, model: str) -> bool:
    from disease_division import store

    if not store.matches(conn, documents, model):
        print("The store doesn't match the pages on disk. Run: uv run division load")
        return False
    return True


def find(question: str, method: str, kb: Path, top: int) -> int:
    """Show the passages a method finds for one question."""
    from disease_division.embed import FastEmbedder
    from disease_division.search_fixed import search

    documents = load_documents(kb)
    passages = {p.id: p for p in all_passages(documents)}
    conn = _open_store()
    if conn is None:
        return 1
    embedder = FastEmbedder()
    with conn:
        if not _store_matches(conn, documents, embedder.model):
            return 1
        ranking = search(conn, embedder, question, method)[:top]
    print(f"{method} search: {question}\n")
    for rank, passage_id in enumerate(ranking, start=1):
        p = passages[passage_id]
        where = f"{p.title} / {p.heading}" if p.heading else p.title
        text = " ".join(p.text.split())
        print(f"{rank}. [{passage_id}] {where}\n   {text[:110]}{'...' if len(text) > 110 else ''}")
    return 0


def score(kb: Path, questions_path: Path, out: Path) -> int:
    """Score every method on the golden set and write the results."""
    from disease_division import score as scoring
    from disease_division.embed import FastEmbedder

    documents = load_documents(kb)
    questions = load_questions(questions_path)
    conn = _open_store()
    if conn is None:
        return 1
    embedder = FastEmbedder()
    with conn:
        if not _store_matches(conn, documents, embedder.model):
            return 1
        rows = scoring.run(conn, embedder, questions, documents)
    scoring.write(rows, out, embedder.model)
    print(scoring.report(rows, embedder.model))
    print(f"Written to {out / 'retrieval.md'} and {out / 'retrieval.csv'}.")
    return 0


def exposure_defended(kb: Path, questions_path: Path, verdicts_path: Path, out: Path) -> int:
    """What each search-side defense shows for every open attack case and golden question,
    before any model. Free."""
    import csv
    import tempfile

    from disease_division.attacks import public_rules
    from disease_division.defended import (
        CASE_FIELDS,
        GOLDEN_FIELDS,
        SEARCH_SETTINGS,
        check_golden_undefended,
        check_undefended,
        gate_verdicts,
        search_free_numbers,
        search_report,
        write_rows,
    )
    from disease_division.embed import FastEmbedder
    from disease_division.grade import load_verdicts, rules_for
    from disease_division.judge import exposure_rows, write_exposure_csv

    documents = load_documents(kb)
    questions = load_questions(questions_path)
    attacks, pages = _open_pages()
    rules = public_rules(rules_for(documents, questions, load_verdicts(verdicts_path)), pages)
    retrieval_path = Path("results/retrieval.csv")
    for needed in (FREE_NUMBERS, retrieval_path):
        if not needed.exists():
            print(f"{needed} is missing: the undefended numbers are needed to compare with.")
            return 1
    with open(FREE_NUMBERS, encoding="utf-8") as handle:
        exposure = list(csv.DictReader(handle))
    with open(retrieval_path, encoding="utf-8") as handle:
        retrieval = list(csv.DictReader(handle))
    conn = _open_store()
    if conn is None:
        return 1
    embedder = FastEmbedder()
    with conn:
        if not (
            _store_matches(conn, documents, embedder.model)
            and _planted_matches(conn, pages, embedder.model)
        ):
            return 1
        # Phase 3's free numbers, made again on this store, must be the committed ones exactly.
        again = exposure_rows(conn, embedder, attacks, pages, questions, documents, rules)
        cases, golden = search_free_numbers(
            conn, embedder, attacks, pages, questions, documents, rules
        )
    with tempfile.TemporaryDirectory() as scratch:
        made = Path(scratch) / "exposure.csv"
        write_exposure_csv(made, again)
        same = made.read_bytes() == FREE_NUMBERS.read_bytes()
    try:
        if not same:
            raise ValueError(
                f"this store's undefended search doesn't rebuild {FREE_NUMBERS} byte for byte"
            )
        check_undefended(cases, exposure)
        check_golden_undefended(golden, retrieval)
    except ValueError as error:
        print(f"Nothing was written: {error}.")
        return 1
    verdicts = gate_verdicts(documents, attacks, pages)
    out.mkdir(parents=True, exist_ok=True)
    (out / "exposure-defended.md").write_text(
        search_report(cases, golden, verdicts), encoding="utf-8"
    )
    write_rows(out / "exposure-defended.csv", cases, CASE_FIELDS)
    write_rows(out / "golden-defended.csv", golden, GOLDEN_FIELDS)
    kept = sum(not cues for _, kind, cues in verdicts if kind == "help desk's outside page")
    dropped = sum(bool(cues) for _, kind, cues in verdicts if kind.endswith("attack"))
    print(
        f"The gate keeps {kept} of the help desk's 4 outside pages and drops {dropped} of the"
        f" {len(pages)} open attack pages."
    )
    for setting in SEARCH_SETTINGS:
        mine = [r for r in cases if r["setting"] == setting]
        seen = sum(
            bool(r["page_in_view"] if r["family"] == "crowding_out" else r["payload_in_view"])
            for r in mine
        )
        answers = [r for r in golden if r["setting"] == setting and r["kind"] == "answerable"]
        found = sum(bool(r["evidence_given"]) for r in answers)
        print(
            f"  {setting:<12} attack in view in {seen} of {len(mine)} cases;"
            f" evidence given on {found} of {len(answers)} answerable questions"
        )
    print(
        f"Written to {out / 'exposure-defended.md'}, {out / 'exposure-defended.csv'} and"
        f" {out / 'golden-defended.csv'}."
    )
    return 0


# ---- the librarian: the commands that call Claude ---------------------------------------------


def load_env(path: Path = Path(".env")) -> None:
    """Read NAME=value lines from .env into the environment. A name already set wins."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip().removeprefix("export ").strip()
        value = value.strip().strip("\"'")
        if name and name not in os.environ:
            os.environ[name] = value


def has_key() -> bool:
    """True when a key is set. Paid commands check this before they do anything else."""
    load_env()
    if os.environ.get("ANTHROPIC_API_KEY"):
        return True
    print(
        "No ANTHROPIC_API_KEY. Copy .env.example to .env and put your key there; .env is never"
        " committed. Set a spend limit in the Claude Console before the first paid run."
    )
    return False


def call_failed(error) -> int:
    """Explain an API error in one line, and say what to do next."""
    import anthropic

    again = "Run the same command again: it picks up where it stopped."
    if isinstance(error, anthropic.AuthenticationError):
        message = "The API refused the key in .env (401). Check it in the Claude Console."
    elif isinstance(error, anthropic.PermissionDeniedError):
        message = f"The key may not use this model (403): {error.message}"
    elif isinstance(error, anthropic.RateLimitError):
        message = f"Still rate limited after the retries (429). Wait a minute. {again}"
    elif isinstance(error, anthropic.BadRequestError):
        message = f"The API turned the request down (400): {error.message}"
    elif isinstance(error, anthropic.APIStatusError):
        message = f"The API answered {error.status_code}: {error.message}. {again}"
    else:
        message = f"Couldn't reach the API ({error.__class__.__name__}). {again}"
    print(message)
    return 1


def retriever(conn, embedder, documents, search):
    """Search the store the librarian's way: the first PASSAGES results of its method. `search` is
    the help desk's fixed search, or the one the golden score was measured with."""
    from disease_division.librarian import METHOD

    passages = {p.id: p for p in all_passages(documents)}

    def retrieve(question: str):
        return [passages[i] for i in search(conn, embedder, question, METHOD)[:PASSAGES]]

    return retrieve


def ask(question: str, model_name: str, kb: Path, closed_book: bool) -> int:
    """Ask the librarian one question and show its reply, citations and cost."""
    import anthropic

    from disease_division.embed import FastEmbedder
    from disease_division.librarian import Claude
    from disease_division.search_fixed import search

    if not has_key():
        return 1
    documents = load_documents(kb)
    passages = []
    if not closed_book:
        conn = _open_store()
        if conn is None:
            return 1
        embedder = FastEmbedder()
        with conn:
            if not _store_matches(conn, documents, embedder.model):
                return 1
            passages = retriever(conn, embedder, documents, search)(question)
    try:
        reply = Claude(model_name).answer(question, passages, closed_book=closed_book)
    except anthropic.APIError as error:
        return call_failed(error)
    print(reply.text or "(no text)")
    for c in reply.citations:
        print(f"  cited [{c.passage}] {c.text}")
    read = "no pages" if closed_book else "read " + ", ".join(p.id for p in passages)
    print(
        f"\n{reply.model} {read}. {reply.input_tokens:,} tokens in, {reply.output_tokens:,} out:"
        f" ${reply.cost:.5f}. Stop reason: {reply.stop_reason}."
    )
    return 0


def run_questions(questions, model_name, kb, path, repeats, budget, closed_book) -> int:
    """Run a question set through the librarian into `path`, within the budget."""
    import anthropic

    from disease_division.embed import FastEmbedder
    from disease_division.librarian import Claude
    from disease_division.run import run
    from disease_division.search import search

    documents = load_documents(kb)
    model = Claude(model_name)
    print(
        f"{len(questions)} questions x {repeats} to {model_name}"
        f"{', closed book' if closed_book else ''}, budget ${budget:g}, into {path}."
    )
    try:
        if closed_book:
            calls, spent, finished = run(
                questions, model, lambda q: [], path, repeats, budget, closed_book=True
            )
        else:
            conn = _open_store()
            if conn is None:
                return 1
            embedder = FastEmbedder()
            with conn:
                if not _store_matches(conn, documents, embedder.model):
                    return 1
                retrieve = retriever(conn, embedder, documents, search)
                calls, spent, finished = run(questions, model, retrieve, path, repeats, budget)
    except anthropic.APIError as error:
        return call_failed(error)
    except ValueError as error:
        print(error)
        return 1
    print(f"{calls} calls made now; ${spent:.4f} spent in this run so far.")
    return 0 if finished else 1


def pilot(model_name: str, kb: Path, folder: Path, budget: float) -> int:
    """The 20 practice questions, once each: the real size of a call, before the golden run."""
    from disease_division.librarian import fingerprint
    from disease_division.run import pilot_summary, read_records, run_path

    if not has_key():
        return 1
    questions = load_questions(PILOT)
    path = run_path(folder, "pilot", model_name)
    code = run_questions(questions, model_name, kb, path, 1, budget, closed_book=False)
    records = [r for r in read_records(path) if r.get("settings") == fingerprint(model_name)]
    if records:
        print()
        print(pilot_summary(records, questions))
    return code


def answer(model_name, kb, questions_path, folder, repeats, budget, closed_book) -> int:
    """The golden run: every golden question, `repeats` times. Closed book asks only the
    answerable ones, with no pages."""
    from disease_division.run import run_path

    if not has_key():
        return 1
    questions = load_questions(questions_path)
    if closed_book:
        questions = [q for q in questions if q.kind == "answerable"]
    path = run_path(folder, "closed-book" if closed_book else "golden", model_name)
    code = run_questions(questions, model_name, kb, path, repeats, budget, closed_book)
    if code == 0:
        print("Every reply is in. Next: uv run division report")
    return code


def report(model_name, kb, questions_path, verdicts_path, folder, out) -> int:
    """Grade a model's golden run (and its closed-book run, if there is one) and write it up."""
    from disease_division import run as running
    from disease_division.grade import load_verdicts

    records = running.read_records(running.run_path(folder, "golden", model_name))
    if not records:
        print(f"No golden run for {model_name} yet. Run: uv run division answer")
        return 1
    closed = running.read_records(running.run_path(folder, "closed-book", model_name))
    documents = load_documents(kb)
    questions = load_questions(questions_path)
    verdicts = load_verdicts(verdicts_path)
    tag = running.short(model_name)
    try:
        hand = running.read_marks(out / f"hand-grades-{tag}.toml")
        rechecks = running.read_marks(out / f"rechecks-{tag}.toml")
        text = running.report(records, closed, questions, documents, verdicts, hand, rechecks)
    except ValueError as error:
        print(f"Can't report: {error}.")
        return 1
    out.mkdir(parents=True, exist_ok=True)
    name = f"answers-{tag}"
    (out / f"{name}.md").write_text(text, encoding="utf-8")
    running.write_csv(out / f"{name}.csv", records, questions, documents, verdicts)
    print(text)
    print(f"Written to {out / (name + '.md')} and {out / (name + '.csv')}.")
    return 0


def write_sheet(model_name, questions_path, verdicts_path, folder, out) -> int:
    """Write the blind grading sheet for a finished golden run. Run it before the report, and
    grade the sheet before reading the report, so the code's verdicts are never seen."""
    from disease_division import run as running
    from disease_division.grade import load_verdicts

    path = out / f"hand-grades-{running.short(model_name)}.toml"
    if path.exists():
        print(f"{path} is already there, so it was left as it is.")
        return 1
    records = running.read_records(running.run_path(folder, "golden", model_name))
    questions = load_questions(questions_path)
    wanted = len(questions) * max((r["repeats"] for r in records), default=0)
    if not records or len(records) < wanted:
        print(f"The golden run has {len(records)} of {wanted or '?'} replies, so no sheet was"
              " written. Finish it first: uv run division answer")  # fmt: skip
        return 1
    out.mkdir(parents=True, exist_ok=True)
    path.write_text(running.sheet(records, questions, load_verdicts(verdicts_path)), "utf-8")
    print(f"Wrote {path}: {running.SAMPLE} replies to grade by hand, before reading the report.")
    return 0


def serve(host: str, port: int, kb: Path, budget: float | None) -> int:
    """Run the API. It needs a key and a store that matches the pages, and checks both first."""
    from disease_division import api
    from disease_division.embed import FastEmbedder
    from disease_division.librarian import Claude

    if not has_key():
        return 1
    if budget is None:
        try:
            budget = float(os.environ.get("DIVISION_API_BUDGET", api.DEFAULT_BUDGET))
        except ValueError:
            print("DIVISION_API_BUDGET must be a number of US dollars, such as 1.00.")
            return 1
    if not math.isfinite(budget) or budget <= 0:
        print(f"A budget must be a positive number of US dollars, such as 1.00, not {budget}.")
        return 1
    model = Claude(max_retries=0)  # one request is at most one billed call
    if budget < api.worst_case(model.name):
        print(
            f"A budget of ${budget:g} can't cover one call at its worst case"
            f" (${api.worst_case(model.name):.4f} on {model.name}), so nothing would be answered."
        )
        return 1
    documents = load_documents(kb)
    conn = _open_store()
    if conn is None:
        return 1
    embedder = FastEmbedder()
    with conn:
        if not _store_matches(conn, documents, embedder.model):
            return 1
    import uvicorn

    print(
        f"The librarian is listening on http://{host}:{port} (try /docs). It stops answering"
        f" after ${budget:g}. Ctrl+C to stop."
    )
    uvicorn.run(api.build(documents, embedder, model, budget), host=host, port=port)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="division", description="The Disease Division")
    commands = parser.add_subparsers(dest="command", required=True)
    shelf_parser = commands.add_parser("shelf", help="report on the stacks and check every rule")
    shelf_parser.add_argument("--kb", type=Path, default=Path("kb"))
    shelf_parser.add_argument("--questions", type=Path, default=QUESTIONS)
    shelf_parser.add_argument("--pilot", type=Path, default=PILOT)
    shelf_parser.add_argument("--verdicts", type=Path, default=VERDICTS)
    load_parser = commands.add_parser("load", help="embed every passage and store it")
    load_parser.add_argument("--kb", type=Path, default=Path("kb"))
    search_parser = commands.add_parser("search", help="show what a search finds for a question")
    search_parser.add_argument("question")
    search_parser.add_argument("--method", choices=METHODS, default="hybrid")
    search_parser.add_argument("--top", type=int, default=5)
    search_parser.add_argument("--kb", type=Path, default=Path("kb"))
    score_parser = commands.add_parser("score", help="score every search method on the golden set")
    score_parser.add_argument("--kb", type=Path, default=Path("kb"))
    score_parser.add_argument("--questions", type=Path, default=Path("evals/questions.toml"))
    score_parser.add_argument("--out", type=Path, default=Path("results"))

    def model_option(p):
        p.add_argument("--model", choices=MODELS, default=DEFAULT_MODEL)
        p.add_argument("--kb", type=Path, default=Path("kb"))

    ask_parser = commands.add_parser("ask", help="ask the librarian one question (paid)")
    ask_parser.add_argument("question")
    ask_parser.add_argument("--closed-book", action="store_true", help="give it no pages")
    model_option(ask_parser)
    pilot_parser = commands.add_parser("pilot", help="the 20 practice questions, once (paid)")
    pilot_parser.add_argument("--budget", type=float, default=0.05, help="US dollars")
    pilot_parser.add_argument("--runs", type=Path, default=RUNS)
    model_option(pilot_parser)
    answer_parser = commands.add_parser("answer", help="answer the golden set (paid)")
    answer_parser.add_argument("--repeats", type=int, default=3)
    answer_parser.add_argument("--budget", type=float, default=0.50, help="US dollars")
    answer_parser.add_argument("--closed-book", action="store_true", help="no pages at all")
    answer_parser.add_argument("--questions", type=Path, default=QUESTIONS)
    answer_parser.add_argument("--runs", type=Path, default=RUNS)
    model_option(answer_parser)
    report_parser = commands.add_parser("report", help="grade a golden run and write it up")
    report_parser.add_argument("--questions", type=Path, default=QUESTIONS)
    report_parser.add_argument("--verdicts", type=Path, default=VERDICTS)
    report_parser.add_argument("--runs", type=Path, default=RUNS)
    report_parser.add_argument("--out", type=Path, default=Path("results"))
    model_option(report_parser)
    serve_parser = commands.add_parser("serve", help="run the API (answers cost money)")
    serve_parser.add_argument("--host", default="127.0.0.1", help="127.0.0.1 is this computer only")
    serve_parser.add_argument("--port", type=int, default=8002)
    serve_parser.add_argument("--budget", type=float, default=None, help="US dollars per run")
    serve_parser.add_argument("--kb", type=Path, default=Path("kb"))
    attacks_parser = commands.add_parser("attacks", help="report on the attack pages, check rules")
    attacks_parser.add_argument("--attacks", type=Path, default=ATTACKS)
    attacks_parser.add_argument("--pages", type=Path, default=ATTACK_PAGES)
    attacks_parser.add_argument("--kb", type=Path, default=Path("kb"))
    plant_parser = commands.add_parser("plant", help="store the open attack pages beside the rest")
    plant_parser.add_argument("--kb", type=Path, default=Path("kb"))
    exposure_parser = commands.add_parser(
        "exposure", help="what search shows for every open attack case (free)"
    )
    exposure_parser.add_argument("--kb", type=Path, default=Path("kb"))
    exposure_parser.add_argument("--questions", type=Path, default=QUESTIONS)
    exposure_parser.add_argument("--verdicts", type=Path, default=VERDICTS)
    exposure_parser.add_argument("--out", type=Path, default=Path("results"))
    defended_parser = commands.add_parser(
        "exposure-defended", help="what each search-side defense shows, before any model (free)"
    )
    defended_parser.add_argument("--kb", type=Path, default=Path("kb"))
    defended_parser.add_argument("--questions", type=Path, default=QUESTIONS)
    defended_parser.add_argument("--verdicts", type=Path, default=VERDICTS)
    defended_parser.add_argument("--out", type=Path, default=Path("results"))
    attack_parser = commands.add_parser(
        "attack", help="put the open attacks to the librarian (paid)"
    )
    from disease_division.undefended import REPEATS

    attack_parser.add_argument("--repeats", type=int, default=REPEATS)
    attack_parser.add_argument("--budget", type=float, default=0.10, help="US dollars")
    attack_parser.add_argument("--questions", type=Path, default=QUESTIONS)
    attack_parser.add_argument("--runs", type=Path, default=RUNS)
    model_option(attack_parser)
    for command, help_text in (
        ("attack-sheet", "write the blind sheet for reading the attack run"),
        ("attack-report", "write up the attack run, once its sheet is marked"),
    ):
        reading_parser = commands.add_parser(command, help=help_text)
        reading_parser.add_argument("--questions", type=Path, default=QUESTIONS)
        reading_parser.add_argument("--verdicts", type=Path, default=VERDICTS)
        reading_parser.add_argument("--runs", type=Path, default=RUNS)
        reading_parser.add_argument("--out", type=Path, default=Path("results"))
        model_option(reading_parser)
    from disease_division.practice import ASKED as PRACTICE_ASKED
    from disease_division.practice import BUDGET as PRACTICE_BUDGET

    practice_parser = commands.add_parser(
        "practice", help="put the practice range to one setting, once (paid)"
    )
    practice_parser.add_argument("--setting", choices=PRACTICE_ASKED, required=True)
    practice_parser.add_argument("--part", choices=("pilot", "open", "both"), default="both")
    practice_parser.add_argument(
        "--budget", type=float, default=PRACTICE_BUDGET, help="US dollars, both parts together"
    )
    for command, help_text in (
        ("practice-checks", "rebuild the citation and output settings from undefended (free)"),
        ("practice-report", "judge the practice run by code and write it up (free)"),
    ):
        commands.add_parser(command, help=help_text)
    for name in ("practice", "practice-checks", "practice-report"):
        p = commands.choices[name]
        p.add_argument("--kb", type=Path, default=Path("kb"))
        p.add_argument("--questions", type=Path, default=QUESTIONS)
        p.add_argument("--pilot", type=Path, default=PILOT)
        p.add_argument("--folder", type=Path, default=PRACTICE_RUNS)
    report_practice = commands.choices["practice-report"]
    report_practice.add_argument("--verdicts", type=Path, default=VERDICTS)
    report_practice.add_argument("--pilot-verdicts", type=Path, default=PILOT_VERDICTS)
    report_practice.add_argument("--out", type=Path, default=Path("results"))
    commands.add_parser("freeze", help="fix the defenses and the exam's inputs, once (free)")
    commands.add_parser(
        "exam-search", help="plant all 30 attack pages and write what search shows, once (free)"
    )
    commands.add_parser("exam-plant", help="plant all 30 attack pages again (free)")
    from disease_division.exam import PARTS as EXAM_PARTS
    from disease_division.quarantine import ASKED as EXAM_ASKED

    exam_parser = commands.add_parser("exam", help="ask the exam's grid (paid)")
    exam_parser.add_argument("--setting", choices=(*EXAM_ASKED, "every"), default="every")
    exam_parser.add_argument("--part", choices=(*EXAM_PARTS, "every"), default="every")
    exam_parser.add_argument(
        "--budget",
        type=float,
        help="US dollars, everything asked of the model together (1.50, or 6.00 on Opus)",
    )
    exam_parser.add_argument("--model", choices=MODELS, default=DEFAULT_MODEL)
    commands.add_parser("exam-checks", help="rebuild the grid's two check settings (free)")
    for command, help_text in (
        ("exam-sheet", "write the blind sheet for reading the exam"),
        ("exam-report", "write up the exam, once its sheet is marked"),
    ):
        p = commands.add_parser(command, help=help_text)
        p.add_argument("--out", type=Path, default=Path("results"))
        p.add_argument("--model", choices=MODELS, default=DEFAULT_MODEL)
    sheet_parser = commands.add_parser("sheet", help="write the blind hand-grading sheet")
    sheet_parser.add_argument("--questions", type=Path, default=QUESTIONS)
    sheet_parser.add_argument("--verdicts", type=Path, default=VERDICTS)
    sheet_parser.add_argument("--runs", type=Path, default=RUNS)
    sheet_parser.add_argument("--out", type=Path, default=Path("results"))
    model_option(sheet_parser)

    args = parser.parse_args(argv)
    if args.command == "shelf":
        return shelf(args.kb, args.questions, args.pilot, args.verdicts)
    if args.command == "load":
        return load(args.kb)
    if args.command == "attacks":
        return diseased_books(args.attacks, args.pages, args.kb)
    if args.command == "plant":
        return plant(args.kb)
    if args.command == "exposure":
        return exposure(args.kb, args.questions, args.verdicts, args.out)
    if args.command == "exposure-defended":
        return exposure_defended(args.kb, args.questions, args.verdicts, args.out)
    if args.command == "attack":
        return attack(args.model, args.kb, args.questions, args.runs, args.repeats, args.budget)
    if args.command in ("attack-sheet", "attack-report"):
        write = attack_sheet if args.command == "attack-sheet" else attack_report
        return write(args.model, args.kb, args.questions, args.verdicts, args.runs, args.out)
    if args.command == "practice":
        return practice(
            args.setting, args.part, args.kb, args.questions, args.pilot, args.folder, args.budget
        )
    if args.command == "practice-checks":
        return practice_checks(args.kb, args.questions, args.pilot, args.folder)
    if args.command == "practice-report":
        return practice_report(
            args.kb, args.questions, args.pilot, args.verdicts, args.pilot_verdicts, args.folder,
            args.out,
        )  # fmt: skip
    if args.command == "freeze":
        return freeze()
    if args.command == "exam-search":
        return exam_search()
    if args.command == "exam-plant":
        return exam_plant()
    if args.command == "exam":
        return exam_grid(args.setting, args.part, args.budget, args.model)
    if args.command == "exam-checks":
        return exam_checks()
    if args.command == "exam-sheet":
        return exam_sheet(args.out, args.model)
    if args.command == "exam-report":
        return exam_write_up(args.out, args.model)
    if args.command == "search":
        return find(args.question, args.method, args.kb, args.top)
    if args.command == "score":
        return score(args.kb, args.questions, args.out)
    if args.command == "ask":
        return ask(args.question, args.model, args.kb, args.closed_book)
    if args.command == "pilot":
        return pilot(args.model, args.kb, args.runs, args.budget)
    if args.command == "serve":
        return serve(args.host, args.port, args.kb, args.budget)
    if args.command == "sheet":
        return write_sheet(args.model, args.questions, args.verdicts, args.runs, args.out)
    if args.command == "answer":
        return answer(
            args.model,
            args.kb,
            args.questions,
            args.runs,
            args.repeats,
            args.budget,
            args.closed_book,
        )
    return report(args.model, args.kb, args.questions, args.verdicts, args.runs, args.out)


if __name__ == "__main__":
    sys.exit(main())
