"""Every `[text](address)` link from the README and the docs to a file or a heading of this repo has
to lead somewhere."""

import re
import unicodedata
from pathlib import Path
from urllib.parse import unquote

import pytest

ROOT = Path(__file__).parent.parent
PAGES = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]


def without_code(text):
    return re.sub(r"^```.*?^```", "", text, flags=re.M | re.S)


def is_mark(character):
    return unicodedata.category(character).startswith("M")


def anchors(page):
    """The names GitHub gives a page's headings: lower case, only letters, digits, hyphens and
    underscores, a hyphen for each space, and a number after a name used before. It drops an emoji
    but keeps the invisible mark that some carry (U+FE0F), so an address has to carry it too."""
    seen, names = {}, set()
    for heading in re.findall(r"^#{1,6} (.+)$", without_code(page.read_text("utf-8")), re.M):
        kept = [c for c in heading.strip().lower() if re.match(r"[\w\- ]", c) or is_mark(c)]
        name = "".join(kept).replace(" ", "-")
        names.add(f"{name}-{seen[name]}" if seen.get(name) else name)
        seen[name] = seen.get(name, 0) + 1
    return names


def leads_nowhere(page, link):
    """Why this link is broken, or nothing."""
    file, _, anchor = link.partition("#")
    target = (page.parent / unquote(file)).resolve() if file else page
    if not target.exists() or not target.is_relative_to(ROOT):
        return "no such file"
    if anchor and target.suffix == ".md" and unquote(anchor) not in anchors(target):
        return "no such heading"
    return ""


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_every_link_inside_the_repo_leads_somewhere(page):
    links = re.findall(r"\]\(([^)\s]+)\)", without_code(page.read_text("utf-8")))
    inside = [link for link in links if not re.match(r"[a-z]+:", link)]
    broken = {link: why for link in inside if (why := leads_nowhere(page, link))}
    assert not broken


def test_a_link_to_a_missing_file_or_heading_is_caught():
    page = ROOT / "README.md"
    assert leads_nowhere(page, "docs/BLUEPRINT.md#how-the-opus-slice-is-counted") == ""
    assert leads_nowhere(page, "docs/BLUEPRINT.md#how-the-opus-slice-was-counted") != ""
    assert leads_nowhere(page, "#the-same-exam-on-a-more-expensive-modem") != ""
    assert leads_nowhere(page, "results/no-such-report.md") != ""
    assert leads_nowhere(page, "..") != ""
    # The heading's emoji carries the invisible mark, which this address leaves out.
    assert leads_nowhere(page, "#%EF%B8%8F-the-quarantine") == ""
    assert leads_nowhere(page, "#-the-quarantine") != ""
