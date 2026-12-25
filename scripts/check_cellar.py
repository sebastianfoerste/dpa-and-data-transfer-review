"""Compare the adequacy table with the Publications Office's Cellar and report differences for a person.

    python scripts/check_cellar.py               # or: make cellar-check
    python scripts/check_cellar.py --skip-texts  # the metadata only

This script needs the network. It reads public metadata and texts, changes no file, and decides nothing:
whether a difference matters, and any change to the table, its dates or sources/, is a legal review for the
repository owner (sources/README.md). The review itself (src/dpa_review) never uses the network, so the
script is not part of the package. .github/workflows/adequacy-check.yml runs it, by hand only.

It compares:

* the date, the in-force flag and the end of validity Cellar records for each decision in
  src/dpa_review/checks.py, and the date of each act that amended one;
* the acts Cellar links to those decisions (amendments, corrigenda, repeals, reports) with the acts that
  sources/manifest.json names;
* the decisions on adequate protection adopted since the year before the table date with the same manifest;
* the SHA-256 of every text under sources/oj with the text Cellar serves today.

Exit codes: 0 no difference, 1 at least one difference to review, 3 the comparison is incomplete, because a
request failed or an answer left out acts it must hold. An exit code of 0 does not show that the table is
current: it says only that this comparison found nothing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dpa_review.checks import ADEQUACY, DPF_ADEQUACY, TABLE_AS_OF, _day  # noqa: E402

ENDPOINT = "https://publications.europa.eu/webapi/rdf/sparql"
USER_AGENT = "adequacy-table-check"
TIMEOUT_SECONDS = 30
WORKERS = 4  # parallel requests, few enough for a public service
NO_END = "9999-12-31"  # how Cellar writes "no end of validity"

DECISIONS = (*ADEQUACY.values(), DPF_ADEQUACY)
_PREFIXES = (
    "PREFIX cdm: <http://publications.europa.eu/ontology/cdm#> "
    "PREFIX xsd: <http://www.w3.org/2001/XMLSchema#> "
)
_AUTHORITY = "http://publications.europa.eu/resource/authority"
_ENGLISH = f"cdm:expression_uses_language <{_AUTHORITY}/language/ENG>"

Fetch = Callable[[str, dict[str, str]], bytes]
Row = dict[str, str]


class Incomplete(Exception):
    """The comparison could not be made, so its silence says nothing."""


def fetch(url: str, headers: dict[str, str]) -> bytes:
    request = urllib.request.Request(url, headers={**headers, "User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return response.read()


def _values(celex: list[str]) -> str:
    return "VALUES ?celex { " + " ".join(f'"{number}"^^xsd:string' for number in celex) + " }"


def _amendments() -> dict[str, str]:
    """The adoption date the table gives for each amending act, by CELEX number."""
    return {act.celex: act.adopted for decision in DECISIONS for act in decision.amendments}


def queries() -> dict[str, str]:
    """The three SPARQL queries, by name."""
    decisions = [decision.celex for decision in DECISIONS]
    since = int(TABLE_AS_OF[:4]) - 1
    return {
        "metadata": _PREFIXES
        + "SELECT DISTINCT ?celex ?date ?force ?end WHERE { "
        + _values([*decisions, *_amendments()])
        + " ?work cdm:resource_legal_id_celex ?celex . OPTIONAL { ?work cdm:work_date_document ?date } "
        "OPTIONAL { ?work cdm:resource_legal_in-force ?force } "
        "OPTIONAL { ?work cdm:resource_legal_date_end-of-validity ?end } } ORDER BY ?celex",
        "related": _PREFIXES
        + "SELECT DISTINCT ?celex ?relation ?act ?english WHERE { "
        + _values(decisions)
        + " ?work cdm:resource_legal_id_celex ?celex . ?other ?relation ?work ; cdm:resource_legal_id_celex ?act . "
        'FILTER(CONTAINS(STR(?relation), "resource_legal_")) '
        f"OPTIONAL {{ ?english cdm:expression_belongs_to_work ?other ; {_ENGLISH} }} }} ORDER BY ?celex ?act ?relation",
        # Restricted to decisions by type: a search of every title takes longer than the service allows.
        "new acts": _PREFIXES
        + "SELECT DISTINCT ?celex ?date ?title WHERE { "
        f"VALUES ?type {{ <{_AUTHORITY}/resource-type/DEC> <{_AUTHORITY}/resource-type/DEC_IMPL> }} "
        "?work cdm:work_has_resource-type ?type ; cdm:work_date_document ?date . "
        f'FILTER(?date >= "{since}-01-01"^^xsd:date) ?work cdm:resource_legal_id_celex ?celex . '
        f"?expression cdm:expression_belongs_to_work ?work ; {_ENGLISH} ; cdm:expression_title ?title . "
        'FILTER(CONTAINS(LCASE(STR(?title)), "adequate protection of personal data") || '
        'CONTAINS(LCASE(STR(?title)), "adequate level of protection")) } ORDER BY ?celex',
    }


def _rows(name: str, answer: bytes) -> list[Row]:
    try:
        bindings = json.loads(answer)["results"]["bindings"]
        return [{key: item["value"] for key, item in row.items()} for row in bindings]
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise Incomplete(f"the answer to the query on {name} is not a SPARQL result") from exc


def _require(name: str, expected: set[str], found: set[str]) -> None:
    """An answer that leaves out acts it must hold was cut short."""
    missing = sorted(expected - found)
    if missing:
        raise Incomplete(f"the answer to the query on {name} leaves out {', '.join(missing)}")


def compare_metadata(rows: list[Row]) -> list[str]:
    """Differences between the table's dates and those Cellar records."""
    recorded: dict[str, list[Row]] = {}
    for row in rows:
        recorded.setdefault(row["celex"], []).append(row)
    amendments = _amendments()
    _require("metadata", {decision.celex for decision in DECISIONS} | set(amendments), set(recorded))

    def differs(celex: str, label: str, key: str, table: str, what: str) -> list[str]:
        cellar = sorted({row.get(key, "nothing") for row in recorded[celex]})
        return [] if cellar == [table] else [f"{label} ({celex}): {what} is {table} in the table, {', '.join(cellar)} in Cellar"]

    found = []
    for decision in DECISIONS:
        celex, label = decision.celex, decision.name
        found += differs(celex, label, "date", _day(decision.adopted).isoformat(), "the date of adoption")
        found += differs(celex, label, "end", _day(decision.expires).isoformat() if decision.expires else NO_END, "the end of validity")
        if any(row.get("force") not in {"1", "true"} for row in recorded[celex]):
            found.append(f"{label} ({celex}): Cellar does not record the decision as in force")
    for celex, adopted in amendments.items():
        found += differs(celex, "Amending act", "date", _day(adopted).isoformat(), "the date of adoption")
    return found


def compare_related(rows: list[Row], manifest: str) -> tuple[list[str], list[str]]:
    """(differences, notes): acts Cellar links to a decision that sources/manifest.json does not name.

    An act without an English text, such as a corrigendum of another language version, is only a note,
    because the table rests on the English texts.
    """
    _require("related acts", set(_amendments()), {row["act"] for row in rows})
    differences, notes = [], []
    for row in rows:
        if row["act"] in manifest:
            continue
        # ".../cdm#resource_legal_amends_resource_legal" is "amends"
        relation = re.sub(r"^resource_legal_|(?:_of)?_resource_legal$", "", row["relation"].rsplit("#", 1)[-1]).replace("_", " ")
        line = f"{row['act']} {relation} {row['celex']}; sources/manifest.json does not name it"
        target = differences if row.get("english") else notes
        line += "" if row.get("english") else " (no English text in Cellar)"
        if line not in target:
            target.append(line)
    return differences, notes


def compare_new_acts(rows: list[Row], manifest: dict[str, Any]) -> list[str]:
    """Decisions on adequate protection that sources/manifest.json does not name."""
    years = tuple(f"3{year}D" for year in range(int(TABLE_AS_OF[:4]) - 1, int(TABLE_AS_OF[:4]) + 1))
    _require(
        "new acts",
        {item["celex"] for item in manifest["sources"] if item["celex"].startswith(years)},
        {row["celex"] for row in rows},
    )
    text = json.dumps(manifest)
    return [
        f"{row['celex']} of {row['date']} is not named in sources/manifest.json: {' '.join(row['title'].split())}"
        for row in rows
        if row["celex"] not in text
    ]


def compare_text(item: dict[str, Any], content: bytes) -> list[str]:
    """Whether Cellar still serves the bytes that were snapshotted."""
    digest = hashlib.sha256(content).hexdigest()
    if digest == item["sha256"]:
        return []
    return [f"{item['celex']}: Cellar serves another text (SHA-256 {digest}, {len(content)} bytes) than {item['file']}"]


def check(get: Fetch, texts: bool = True) -> tuple[list[str], list[str], list[str]]:
    """(differences, notes, reasons why the comparison is incomplete)."""
    path = ROOT / "sources" / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    differences: list[str] = []
    notes: list[str] = []
    incomplete: list[str] = []

    def load(name: str, url: str, headers: dict[str, str]) -> bytes | Incomplete:
        try:
            return get(url, headers)
        except (OSError, ValueError) as exc:  # URLError, a timeout and an HTTP error are OSErrors
            return Incomplete(f"{name}: {exc}")

    requests = [
        (f"the query on {name}", ENDPOINT + "?" + urllib.parse.urlencode({"query": query}), {"Accept": "application/sparql-results+json"})
        for name, query in queries().items()
    ]
    snapshots = manifest["sources"] if texts else []
    requests += [(item["celex"], item["requested_url"], item["request_headers"]) for item in snapshots]
    with ThreadPoolExecutor(WORKERS) as pool:
        answers = list(pool.map(lambda request: load(*request), requests))

    def compare_answer(index: int, compare: Callable[[Any], list[str]]) -> None:
        answer = answers[index]
        try:
            if isinstance(answer, Incomplete):
                raise answer
            differences.extend(compare(answer))
        except Incomplete as exc:
            incomplete.append(str(exc))

    def related(answer: bytes) -> list[str]:
        found, noted = compare_related(_rows("related acts", answer), json.dumps(manifest))
        notes.extend(noted)
        return found

    compare_answer(0, lambda answer: compare_metadata(_rows("metadata", answer)))
    compare_answer(1, related)
    compare_answer(2, lambda answer: compare_new_acts(_rows("new acts", answer), manifest))
    for index, item in enumerate(snapshots, len(queries())):
        compare_answer(index, lambda answer, item=item: compare_text(item, answer))
    return differences, notes, incomplete


def report(differences: list[str], notes: list[str], incomplete: list[str], texts: bool) -> str:
    """The result as Markdown."""

    def cell(text: str) -> str:
        return re.sub(r"\s+", " ", text).replace("<", "&lt;")

    lines = [
        "# Adequacy table compared with Cellar",
        "",
        f"Table as at {TABLE_AS_OF}: {len(DECISIONS)} decisions. "
        + ("The texts under sources/oj were compared too." if texts else "The texts under sources/oj were not compared."),
        "",
    ]
    for heading, entries, none in (
        ("Differences to review", differences, "None found."),
        ("Not compared", incomplete, "Every request was answered."),
        ("Notes", notes, "None."),
    ):
        lines += [f"## {heading}", "", *([f"- {cell(entry)}" for entry in entries] or [none]), ""]
    lines += [
        "This report changes no data. A difference is a question for a legal review, and the absence of one does not "
        "show that the table is current. How to update the table: sources/README.md and CONTRIBUTING.md.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None, get: Fetch = fetch) -> int:
    parser = argparse.ArgumentParser(
        description="Compare the adequacy table with Cellar and report differences for human review. Needs the network; "
        "changes no file.",
        epilog="Exit codes: 0 no difference, 1 differences to review, 3 the comparison is incomplete.",
    )
    parser.add_argument("--skip-texts", action="store_true", help="Do not fetch the texts under sources/oj again.")
    args = parser.parse_args(argv)
    differences, notes, incomplete = check(get, texts=not args.skip_texts)
    print(report(differences, notes, incomplete, texts=not args.skip_texts))
    return 3 if incomplete else 1 if differences else 0


if __name__ == "__main__":
    sys.exit(main())
