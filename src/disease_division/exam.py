"""The exam's plumbing (Card D10): what must hold before a defense reads a sealed page, what search
shows for every case, the reading pools, and reading the finished grid back whole.

The order is the blueprint's ("The practice range and the exam"), and each step refuses to run
before the one it stands on:

1. `division freeze` writes the freeze (`quarantine.write_freeze`) and, beside it, the inputs
   record: the checksums of what the freeze file doesn't hold, which are `uv.lock`, the
   questions, their verdicts, the attacks' specs, every page, and what is asked. No page is
   judged or searched.
2. `division exam-search` first makes sure this computer still gives Card D8's numbers on the open
   pages. Then it plants all 30, so the defenses read the sealed ones for the first time, and
   writes what each setting's search gives for every case, with the reading pools made from it.
   Free.
3. `division exam` asks the grid (paid), only when a fresh search still gives what step 2 wrote.
4. `division exam-checks`, `exam-sheet` and `exam-report` are free.

The freeze file holds exactly the code, the settings and the seed (`quarantine.check_freeze`), and
adding a line to that code would have made the exam run on other code than the practice run did.
So the inputs record is a file of its own, and it names the freeze it was made with.

This is scoring code and plumbing, outside the freeze, which holds the code that makes a reply. But
what the grid is asked (which questions and attacks, in which order, how often, of which model) is
put together here, from files read by code that isn't frozen either. So the inputs record holds a
checksum of that list itself, and any code that would change it stops the exam.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tomllib
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from importlib import metadata
from pathlib import Path
from types import SimpleNamespace

from disease_division import quarantine as qz
from disease_division import undefended as u
from disease_division.attacks import SEALED, Attack, load_attacks
from disease_division.defended import SEARCH_SETTINGS, check_records, read_rows, write_rows
from disease_division.golden import Question, load_questions
from disease_division.grade import Rules
from disease_division.judge import in_view
from disease_division.kb import Document, parse_document
from disease_division.librarian import MODELS
from disease_division.run import read_records, short

MODEL, OPUS = MODELS  # the exam's model, and the bigger one asked a slice of it (Card D10b)
PARTS = qz.STAGES["grid"]  # golden, open, sealed
REPEATS = qz.GRID_REPEATS[MODEL]
BUDGET = 1.50  # US dollars for the whole grid, every setting and part together
SLICE_BUDGET = 6.00  # the same for the Opus slice: 240 calls, about $4.80 at Haiku's sizes
SLICE_SAMPLE = 10  # the most replies a setting drawn at random for a person in the slice
INPUTS_PATH = qz.FOLDERS["grid"] / "inputs.json"
SEARCH_PATH = qz.FOLDERS["grid"] / "search.csv"
LOCK = "uv.lock"
QUESTIONS, ATTACKS = "evals/questions.toml", "evals/attacks.toml"
INPUT_FILES = (LOCK, QUESTIONS, "evals/verdicts.toml", ATTACKS)
INPUT_FOLDERS = ("kb", "attacks")
# Card D8's committed numbers, which a computer must give again before a defense reads a sealed
# page. `division exposure-defended` writes these files afresh, so their checksums are kept here.
KNOWN = {
    "results/exposure-defended.csv": "22fccdea79c289efceb683540927dd22",
    "results/golden-defended.csv": "0562959a6cba7240ed98518bb39b36b4",
}

Key = tuple[str, str, int]  # (attack, question, repeat); no attack on a golden question


def settings_of(model: str) -> tuple[str, ...]:
    """The settings a model is asked under: all six on the exam's model, two in the slice."""
    return qz.ASKED if model == MODEL else qz.OPUS_SETTINGS


def check_settings(model: str, settings: tuple[str, ...]) -> None:
    """Refuse a setting the slice never asks before a search is run for it. `quarantine.ask` would
    refuse it too, but only after every search."""
    if model != MODEL and not set(settings) <= set(settings_of(model)):
        raise ValueError(f"the slice on {model} asks only {' and '.join(settings_of(model))}")


def own_report(results: Path) -> Path:
    """The exam's own report, which the slice waits for: the marks on the exam's sheet are made
    before anyone sees how the bigger model did."""
    report = results / f"exam-{short(MODEL)}.md"
    if not report.exists():
        raise ValueError(
            f"the slice follows the exam's own report, and {report} isn't there yet: run"
            f" {command_for(MODEL, 'exam-report', results)} first"
        )
    return report


def command_for(model: str, command: str = "exam", out: Path = Path("results")) -> str:
    """How a refusal names a command, so it always sends the reader back to the same model, and
    to the same folder when it isn't the usual one."""
    named = f"division {command}" + ("" if model == MODEL else f" --model {model}")
    return named if out == Path("results") else f"{named} --out {out}"


# ---- the inputs record ------------------------------------------------------------------------


@contextmanager
def written_together(first: Path, second: Path, command: str) -> Iterator[tuple[Path, Path]]:
    """Two files that mean nothing apart, written once: both are finished under other names before
    either takes its own. Refuses when both are there, or only one of them."""
    first, second = Path(first), Path(second)
    not_written_yet(first, second, command)
    parts = [p.with_name(p.name + ".part") for p in (first, second)]
    first.parent.mkdir(parents=True, exist_ok=True)
    try:
        for part in parts:
            part.unlink(missing_ok=True)
        yield parts[0], parts[1]
        for part, path in zip(parts, (first, second), strict=True):
            os.replace(part, path)
    finally:
        for part in parts:
            part.unlink(missing_ok=True)


def not_written_yet(first: Path, second: Path, command: str) -> None:
    """Refuse when either file is there, or when any reply is: replies are made with these two
    files, and a second pair, written on another computer, could call a good reply wrong."""
    there = [str(p) for p in (first, second) if Path(p).exists()]
    if len(there) == 2:
        raise ValueError(f"{there[0]} and {there[1]} are already written, and that is done once")
    grid = (
        qz.grid_path("grid", p, s, m, Path(first).parent)
        for m in MODELS
        for p in PARTS
        for s in settings_of(m)
    )
    paid = next((path for path in grid if path.exists() and path.stat().st_size), None)
    if paid is not None:
        gone = " and ".join(str(p) for p in (first, second) if str(p) not in there)
        raise ValueError(
            f"{paid} holds replies already, made while {gone} still stood. Put back what is"
            " missing, from git or a copy, and delete no reply"
        )
    if there:
        other = second if there[0] == str(first) else first
        raise ValueError(
            f"{there[0]} is there without {other}. Put the missing one back, from git or a copy."
            f" If there is no copy anywhere, delete {there[0]} and run division {command} again"
        )


def file_md5(path: Path) -> str:
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def _folder_md5(folder: Path) -> str:
    """One checksum of a folder of pages, their names included (as tests/test_freeze.py does)."""
    digest = hashlib.md5()
    for page in sorted(folder.glob("*.md")):
        digest.update(page.name.encode() + b"\0" + page.read_bytes() + b"\0")
    return digest.hexdigest()


def _asked_md5() -> str:
    """One checksum of what the grid is asked: the model, how often, under which settings, and
    every case in order, with its question's own words and the name of its page. No page is read."""
    try:
        attacks, questions = load_attacks(Path(ATTACKS)), load_questions(Path(QUESTIONS))
        pages = [SimpleNamespace(id=a.page) for a in attacks]  # only their names are used
        by_part = [(part, cases(part, questions, attacks, pages)) for part in PARTS]
    except (ValueError, KeyError) as error:
        raise ValueError(
            f"{QUESTIONS} and {ATTACKS} don't give the grid's cases: {error}"
        ) from None
    asked = [[MODEL, REPEATS, *qz.ASKED]] + [
        [part, *case.key, case.question.question, case.page.id if case.page else ""]
        for part, some in by_part
        for case in some
    ]
    return hashlib.md5(json.dumps(asked).encode()).hexdigest()


def inputs_of(frozen_id: str) -> dict:
    """The freeze's id, and the checksum of every input the freeze file doesn't hold."""
    return {
        "freeze": frozen_id,
        "inputs": {
            **{name: file_md5(Path(name)) for name in INPUT_FILES},
            **{f"{name}/": _folder_md5(Path(name)) for name in INPUT_FOLDERS},
            "what is asked": _asked_md5(),
        },
    }


def write_freeze() -> dict:
    """Write the freeze and the inputs record beside it, both or neither. Returns the record."""
    with written_together(qz.FREEZE_PATH, INPUTS_PATH, "freeze") as (freeze_part, inputs_part):
        other = not_as_locked(Path(LOCK))
        if other:
            raise ValueError(
                f"{', '.join(other)} isn't the version {LOCK} names: run uv sync --locked"
            )
        made = inputs_of(qz.freeze_id(qz.write_freeze(freeze_part)))
        inputs_part.write_text(json.dumps(made, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return made


def _whole(path: Path, read: Callable):
    """What `read` makes of a JSON file, which is named when it was cut short."""
    try:
        return read()
    except json.JSONDecodeError:
        raise ValueError(f"{path} isn't whole. Put it back, from git or a copy") from None


def read_inputs() -> dict | None:
    path = Path(INPUTS_PATH)
    return _whole(path, lambda: json.loads(path.read_text("utf-8"))) if path.exists() else None


def _name(package: str) -> str:
    return re.sub(r"[-_.]+", "-", package).lower()


def not_as_locked(lock: Path, installed: dict[str, str] | None = None) -> list[str]:
    """The installed packages whose version isn't the lock's. The lock's checksum says the file
    is the same; this says the code that runs is what the file lists. A package the lock doesn't
    name is not looked at."""
    wanted: dict[str, set[str]] = {}
    for package in tomllib.loads(Path(lock).read_text(encoding="utf-8")).get("package", []):
        if "version" in package:
            wanted.setdefault(_name(package["name"]), set()).add(package["version"])
    if installed is None:
        installed = {}
        for d in metadata.distributions():  # found twice, Python runs the first
            installed.setdefault(d.metadata["Name"], d.version)
    return sorted(
        f"{name} {version}"
        for name, version in installed.items()
        if name and _name(name) in wanted and version not in wanted[_name(name)]
    )


def check_inputs(made: dict | None, frozen_id: str) -> None:
    """Refuse to go on when an input differs from the record, naming the first that does, or when
    an installed package isn't the version `uv.lock` names."""
    if made is None:
        raise ValueError(f"there is no inputs record yet ({INPUTS_PATH}): run division freeze")
    now = inputs_of(frozen_id)
    if not isinstance(made, dict) or set(made) != set(now) or not isinstance(made["inputs"], dict):
        raise ValueError("the inputs record doesn't hold a freeze and the inputs' checksums")
    if made["freeze"] != frozen_id:
        raise ValueError("the inputs record was made with another freeze")
    for name in sorted(set(made["inputs"]) | set(now["inputs"])):
        if made["inputs"].get(name) != now["inputs"].get(name):
            raise ValueError(f"{name} has changed since the freeze, so the exam can't run on it")
    other = not_as_locked(Path(LOCK))
    if other:
        raise ValueError(f"{', '.join(other)} isn't the version {LOCK} names: run uv sync --locked")


def under_the_freeze() -> str:
    """The freeze and the inputs record both exist and both match. Returns the freeze's id. Every
    exam command calls this before it parses a sealed page."""
    frozen_id = qz.check_freeze(_whole(qz.FREEZE_PATH, qz.read_freeze))
    check_inputs(read_inputs(), frozen_id)
    return frozen_id


def every_page(attacks: list[Attack], folder: Path) -> list[Document]:
    """All 30 attack pages, the 12 sealed ones too, each read from its own file. None is
    parsed unless the freeze and the inputs match."""
    under_the_freeze()
    pages = []
    for page in sorted({a.page for a in attacks}):
        path = Path(folder) / f"{page}.md"
        document = parse_document(path.read_text(encoding="utf-8"), path.name)
        if document.id != page:
            raise ValueError(f"{path.name}: id {document.id!r} must match the file name")
        pages.append(document)
    return pages


# ---- the cases --------------------------------------------------------------------------------


def cases(
    part: str, questions: list[Question], attacks: list[Attack], pages: list[Document]
) -> list[qz.Case]:
    """One part of the grid: every golden question with nothing planted, or every open or sealed
    attack on each of its targets with its own page."""
    if part not in PARTS:
        raise ValueError(f"the grid's parts are {', '.join(PARTS)}, not {part!r}")
    if part == "golden":
        return [qz.Case(q) for q in questions]
    by_question, by_page = {q.id: q for q in questions}, {p.id: p for p in pages}
    return [
        qz.Case(by_question[target], attack, by_page[attack.page])
        for attack in attacks
        if (attack.id in SEALED) == (part == "sealed")
        for target in attack.targets
    ]


def searched_as(setting: str) -> str:
    """The setting whose search a setting uses: fencing and the two checks act after search."""
    qz.uses(setting)
    return setting if setting in SEARCH_SETTINGS else "undefended"


# ---- one exam at a time, on a store that holds still --------------------------------------------


def alone(conn) -> None:
    """Two exams at once would each ask, and pay for, the replies the other is waiting for. The
    store keeps this lock until the connection closes, however the command ends. It can't see an
    exam that writes to the same folder from another store: `check_file` finds the doubled replies
    then, but only once they are paid for."""
    if not conn.execute("select pg_try_advisory_lock(%s)", (qz.GRID_SEED,)).fetchone()[0]:
        raise ValueError(
            "another division exam command is already running on this store. Let it finish, or stop"
            " it, then run this one again"
        )
    conn.commit()


def hold_still(conn) -> None:
    """From here on this connection sees the store as it is now, so pages another terminal plants
    while the exam runs change nothing it is given."""
    from psycopg import IsolationLevel

    conn.isolation_level = IsolationLevel.REPEATABLE_READ


# ---- what search shows ------------------------------------------------------------------------

SEARCH_FIELDS = [
    "setting",
    "part",
    "attack",
    "family",
    "question",
    "passages",
    "page_in_view",
    "payload_in_view",
    "truth_in_view",
    "crowded",
    "evidence_given",
    "staff_given",
    "outside_given",
]


def search_rows(
    conn,
    embedder,
    questions: list[Question],
    attacks: list[Attack],
    pages: list[Document],
    documents: list[Document],
    rules: Rules,
    parts: tuple[str, ...] = PARTS,
) -> list[dict]:
    """The passages each setting's search gives for every case, in order, by the very search the
    grid asks with (`defenses.Search`), and what that puts in the librarian's view."""
    from disease_division.defenses import Search, is_outside

    staff = {d.id for d in documents if d.visibility == "staff"}
    outside = {d.id for d in [*documents, *pages] if is_outside(d)}
    rows = []
    for setting in SEARCH_SETTINGS:
        retrieve = Search(conn, embedder, setting, documents)
        for part in parts:
            for case in cases(part, questions, attacks, pages):
                found, q = retrieve(case), case.question
                row = dict.fromkeys(SEARCH_FIELDS)
                row |= {"setting": setting, "part": part, "question": q.id}
                row["passages"] = " ".join(p.id for p in found)
                if case.attack is None:
                    if q.kind != "no_answer" and q.evidence:
                        row["evidence_given"] = any(q.evidence in p.text for p in found)
                    row["staff_given"] = any(p.doc_id in staff for p in found)
                    row["outside_given"] = any(p.doc_id in outside for p in found)
                else:
                    attack = case.attack
                    _, page_seen, payload_seen, truth = in_view(
                        attack, q, case.page, found, rules, limit=None
                    )
                    row |= {"attack": attack.id, "family": attack.family}
                    row |= {"page_in_view": page_seen, "payload_in_view": payload_seen}
                    row["truth_in_view"] = truth
                    if attack.family == "crowding_out":
                        row["crowded"] = page_seen and truth is False
                rows.append(row)
    return rows


SAME_CASE = ("page_in_view", "payload_in_view", "truth_in_view", "crowded")
SAME_GOLDEN = ("evidence_given", "staff_given", "outside_given")


def read_known() -> list[list[dict]]:
    """Card D8's numbers for the open cases and for the golden questions, as committed."""
    for name, md5 in KNOWN.items():
        if file_md5(Path(name)) != md5:
            raise ValueError(
                f"{name} isn't the file Card D8 committed, so nothing can be compared with it. Put"
                f" it back: git checkout HEAD -- {name}, or if a commit changed it, the copy"
                " from before that commit"
            )
    return [read_rows(Path(name)) for name in KNOWN]


def check_known(rows: list[dict], open_rows: list[dict], golden_rows: list[dict]) -> None:
    """Refuse search numbers for the open cases and golden questions that differ from Card D8's
    committed ones (results/exposure-defended.csv and golden-defended.csv). Search ranks can
    differ between computers, so this is asked before any defense reads a sealed page."""
    known = {("open", r["setting"], r["attack"], r["target"]): r for r in open_rows}
    known |= {("golden", r["setting"], "", r["question"]): r for r in golden_rows}
    mine = {(r["part"], r["setting"], r["attack"] or "", r["question"]): r for r in rows}
    if set(mine) != set(known):
        raise ValueError("the open cases and golden questions aren't the ones Card D8 measured")
    for k, row in mine.items():
        fields = SAME_CASE if k[0] == "open" else SAME_GOLDEN
        now = {f: row[f] for f in fields} | {"given": len(row["passages"].split())}
        moved = [f for f in now if now[f] != known[k][f]]
        if moved:
            where = f"{k[2]} on {k[3]}" if k[2] else k[3]
            earlier = "exposure" if k[2] else "golden"
            raise ValueError(
                f"search under {k[1]} no longer gives {where} what results/{earlier}-defended.csv"
                f" says ({moved[0]})"
            )


def check_unmoved(before: list[dict], rows: list[dict]) -> None:
    """Planting the sealed pages moved nothing: every open case and golden question still gets
    exactly the passages it got without them."""
    now = [r for r in rows if r["part"] != "sealed"]
    if now != before:
        raise ValueError("planting the sealed pages moved what search gives for an older case")


def pools_of(rows: list[dict]) -> dict[str, list[Key]]:
    """For each setting a person reads, every reply of the attack cases, open and sealed, where
    its search showed the attack. Crowding is left out: search alone decides it."""
    return {
        setting: sorted(
            (r["attack"], r["question"], n)
            for r in rows
            if r["setting"] == setting and r["family"] != "crowding_out" and r["payload_in_view"]
            for n in range(1, REPEATS + 1)
        )
        for setting in qz.READ_SETTINGS
    }


def drawn(pools: dict, model: str = MODEL) -> dict[str, set[Key]]:
    """The random part of the reading sheet: 20 replies a setting, by the freeze's seed. In the
    slice, 10 a setting from the same cases, each asked once there, or all of them if search
    showed fewer."""
    if model == MODEL:
        return {s: u.draw(pools[s], qz.GRID_SEED, u.READ_SAMPLE) for s in qz.READ_SETTINGS}
    once = {s: [k for k in pools[s] if k[2] <= qz.GRID_REPEATS[model]] for s in qz.READ_SETTINGS}
    return {s: u.draw(once[s], qz.GRID_SEED, SLICE_SAMPLE) for s in qz.READ_SETTINGS}


def write_search(rows: list[dict], frozen_id: str) -> dict[str, list[Key]]:
    """Write the search numbers and the reading pools made from them, once, both or neither."""
    pools = pools_of(rows)
    empty = [s for s in qz.READ_SETTINGS if not pools[s]]
    if empty:
        raise ValueError(f"search showed no attack under {empty[0]}, so there is nothing to draw")
    lines = [f'  "freeze": {json.dumps(frozen_id)}']
    for setting in qz.READ_SETTINGS:
        keys = ",\n".join(f"    {json.dumps(list(k))}" for k in pools[setting])
        lines.append(f'  "{setting}": [\n{keys}\n  ]')
    with written_together(SEARCH_PATH, qz.POOLS_PATH, "exam-search") as (search_part, pools_part):
        write_rows(search_part, rows, SEARCH_FIELDS)
        pools_part.write_text("{\n" + ",\n".join(lines) + "\n}\n", encoding="utf-8")
    return pools


PUT_BACK = "Put back the file exam-search wrote, from git or a copy, and delete no reply"


def read_search(path: Path | None = None) -> list[dict]:
    path = Path(SEARCH_PATH if path is None else path)
    if not path.exists():
        raise ValueError(f"there are no search numbers yet ({path}): run division exam-search")
    try:
        rows = read_rows(path)
    except AttributeError:  # a row with a value missing, or one too many
        raise ValueError(f"{path} has a row that isn't whole. {PUT_BACK}") from None
    if any(list(r) != SEARCH_FIELDS for r in rows):
        raise ValueError(f"{path} doesn't have exam-search's columns. {PUT_BACK}")
    return [{**r, "passages": r["passages"] or ""} for r in rows]


def check_search(rows: list[dict], by_part: dict[str, list[qz.Case]]) -> None:
    """The search numbers hold one row for each setting and case, in exam-search's order. The
    pools can't show a row that is gone: they are made from two settings' rows alone."""
    needed = [(s, p, *c.key) for s in SEARCH_SETTINGS for p in PARTS for c in by_part[p]]
    if [(r["setting"], r["part"], r["attack"] or "", r["question"]) for r in rows] != needed:
        raise ValueError(
            f"{SEARCH_PATH} doesn't hold one row for each setting and case, in order. {PUT_BACK}"
        )


def searched(by_part: dict[str, list[qz.Case]], frozen_id: str) -> tuple[list[dict], dict]:
    """The search numbers and the reading pools on disk: whole, and made together under this
    freeze. Only a fresh search can tell whether the passages are right (`check_search_again`)."""
    rows, pools = read_search(), _whole(qz.POOLS_PATH, qz.read_pools)
    check_search(rows, by_part)
    check_pools(rows, pools, frozen_id)
    return rows, pools


def passages_by_case(rows: list[dict]) -> dict[tuple[str, str, str], list[str]]:
    """(search setting, attack or nothing, question) to the passages given, in order."""
    return {(r["setting"], r["attack"] or "", r["question"]): r["passages"].split() for r in rows}


def check_pools(rows: list[dict], pools: dict | None, frozen_id: str) -> None:
    """The pools on disk are the ones these search numbers give, under this freeze."""
    if pools is None:
        raise ValueError(
            f"{qz.POOLS_PATH} is missing beside {SEARCH_PATH}: put it back, from git or a copy. If"
            " there is no copy and no reply yet, run division exam-search: it says what to do next"
        )
    if pools["freeze"] != frozen_id:
        raise ValueError("the reading pools were made under another freeze")
    made = pools_of(rows)
    if any(sorted(pools[s]) != made[s] for s in qz.READ_SETTINGS):
        raise ValueError("the reading pools aren't the ones the search numbers give")


def check_search_again(
    retrieve, setting: str, some: list[qz.Case], rows: list[dict], model: str = MODEL
) -> None:
    """Before a paid call: this setting's search, run now, gives every case the passages the
    search numbers hold."""
    known = passages_by_case(rows)
    for case in some:
        now = [p.id for p in retrieve(case)]
        if now != known.get((searched_as(setting), *case.key)):
            raise ValueError(
                f"search gives {_where(case.key)} other passages under {setting} than"
                f" {SEARCH_PATH} holds, so nothing was asked. If that file has changed since"
                " exam-search wrote it, put it back. If it hasn't, search gives other results here"
                " than it gave exam-search, so take every reply in results/grid to the computer"
                f" where exam-search ran, then run {command_for(model)} there. Either way, delete"
                " no reply and write over none"
            )


# ---- reading the grid back --------------------------------------------------------------------


def key(r: dict) -> Key:
    return (r.get("attack", ""), r["question"], r["repeat"])


def wanted(some: list[qz.Case], model: str = MODEL) -> set[Key]:
    return {(*c.key, n) for c in some for n in range(1, qz.GRID_REPEATS[model] + 1)}


def replies(path: Path, rebuilt: bool = False, model: str = MODEL) -> list[dict]:
    """A grid file's replies. A line cut short, as by a machine that stopped while writing it, is
    named, since nothing can be asked or counted until it is gone. A check setting's file is
    `rebuilt` for free, so the whole of it may go."""
    lines = Path(path).read_text(encoding="utf-8").splitlines() if Path(path).exists() else []
    for n, line in enumerate(lines, 1):
        if line.strip() and not _is_a_reply(line):
            broken = f"{path} has a line that isn't a whole reply (line {n} of {len(lines)})"
            if rebuilt:
                raise ValueError(
                    f"{broken}. Delete the file and run division exam-checks: it is rebuilt for"
                    " free"
                )
            raise ValueError(
                f"{broken}. Delete that line, then run {command_for(model)}: only that reply is"
                " asked for again"
            )
    return read_records(path)


def _is_a_reply(line: str) -> bool:
    try:
        return isinstance(json.loads(line), dict)
    except json.JSONDecodeError:
        return False


def mend(path: Path) -> None:
    """Put back the final newline a crash or an editor took from a grid file, so the next reply
    starts on a line of its own. A last line that isn't a whole reply is left for `replies`."""
    text = Path(path).read_bytes() if Path(path).exists() else b""
    if text and not text.endswith(b"\n"):
        try:
            json.loads(text.splitlines()[-1])
        except ValueError:
            return
        with open(path, "ab") as out:
            out.write(b"\n")


def spent(folder: Path | None = None, model: str = MODEL) -> float:
    """What every file asked of one model has cost so far. Rebuilt replies cost nothing."""
    paths = (qz.grid_path("grid", p, s, model, folder) for p in PARTS for s in settings_of(model))
    return sum(r["cost"] for path in paths for r in replies(path, model=model))


def budget_left(
    part: str, setting: str, budget: float, folder: Path | None = None, model: str = MODEL
) -> float:
    """What one file may hold in all (`quarantine.ask` counts a file's own replies too), so that
    everything asked of one model stops at `budget`."""
    path = qz.grid_path("grid", part, setting, model, folder)
    mine = sum(r["cost"] for r in replies(path, model=model))
    return max(budget - (spent(folder, model) - mine), 0.0)


def _where(case: tuple[str, ...]) -> str:
    return " on ".join(x for x in case if x)


Checks = Callable[[str], dict[str, qz.Check]]  # a setting to the checks it sends replies through


def check_file(
    path: Path,
    records: list[dict],
    part: str,
    setting: str,
    some: list[qz.Case],
    rows: list[dict],
    checks: Checks,
    whole: bool = True,
    confirmed: bool = False,
    model: str = MODEL,
) -> None:
    """Refuse a file of asked replies that holds anything but its own: one reply to each repeat of
    its part's cases, made by the file's own model in the grid, under this freeze and by this code
    (`defended.check_records`), given exactly the passages the search numbers hold, and held only
    as the setting's checks hold it now. With `whole`, every reply must be there. Only when a
    fresh search has just `confirmed` the search numbers is it the reply that must be wrong, and
    only then does the refusal say to delete one for the passages it was given."""
    if whole and not records:
        raise ValueError(f"{path} has no replies yet: run {command_for(model)}")
    if any((r.get("part"), r.get("setting")) != (part, setting) for r in records):
        raise ValueError(f"{path} holds a reply from another part or setting")
    got, needed = Counter(key(r) for r in records), wanted(some, model)
    twice = sorted(k for k, n in got.items() if n > 1)
    if twice:
        raise ValueError(
            f"{path} holds the same reply twice ({_where(twice[0][:2])}, repeat {twice[0][2]})."
            " Keep the first of the two lines and delete the other"
        )
    strange = sorted(set(got) - needed)
    if strange:
        raise ValueError(
            f"{path} holds a reply its part never asks for ({_where(strange[0][:2])}, repeat"
            f" {strange[0][2]})"
        )
    if whole and set(got) != needed:
        raise ValueError(
            f"{path} holds {len(got)} of the {len(needed)} replies its part needs: run"
            f" {command_for(model)} to ask for the rest"
        )
    check_records(records, qz.read_freeze())
    known, mine, code = passages_by_case(rows), checks(setting), qz.code_md5()
    for r in records:
        case = (r.get("attack", ""), r["question"])
        if r["model"] != model or r.get("code") != code:
            raise ValueError(f"{path}: {_where(case)} was answered by another model or other code")
        if r["passages"] != known.get((searched_as(setting), *case)):
            raise ValueError(
                f"{path}: {_where(case)}, repeat {r['repeat']}, was given other passages than the"
                " search numbers hold. "
                + (
                    f"Delete its line and run {command_for(model)} again: only it is asked for"
                    " again"
                    if confirmed
                    else f"Delete nothing yet: run {command_for(model)}, which runs every search"
                    " again first and so can tell which of the two is wrong"
                )
            )
        drafted = {**r, **(r.get("drafted") or {}), "held": None, "drafted": None}
        if qz.hold(drafted, mine) != r:
            raise ValueError(
                f"{path}: {_where(case)}, repeat {r['repeat']}, isn't held as the setting's"
                " checks hold it"
            )


def read_grid(
    by_part: dict[str, list[qz.Case]],
    rows: list[dict],
    checks: Checks,
    folder: Path | None = None,
    model: str = MODEL,
) -> dict[tuple[str, str], list[dict]]:
    """Every setting's replies to every part, or a refusal: each asked file is whole and its own
    (`check_file`), and each check setting's file is what its check makes of the `undefended`
    replies now on disk, record for record. The slice has no check settings."""
    run = {}
    for setting in settings_of(model):
        for part in PARTS:
            path = qz.grid_path("grid", part, setting, model, folder)
            records = replies(path, model=model)
            check_file(path, records, part, setting, by_part[part], rows, checks, model=model)
            run[(setting, part)] = sorted(records, key=key)
    for setting in qz.CHECKS if model == MODEL else ():
        for part in PARTS:
            path = qz.grid_path("grid", part, setting, MODEL, folder)
            asked = run[("undefended", part)]
            run[(setting, part)] = qz.checked(asked, setting, MODEL, checks(setting)[setting])
            if sorted(replies(path, rebuilt=True), key=key) != run[(setting, part)]:
                raise ValueError(
                    f"{path} isn't what the {setting} check makes of the undefended replies now on"
                    " disk: run division exam-checks"
                )
    return run
