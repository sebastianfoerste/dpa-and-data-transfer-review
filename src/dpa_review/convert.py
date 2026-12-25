"""Turn a reviewed fact proposal into the structured input dpa-review reads.

    dpa-review-convert --input review/fact-proposal.json --out dpa.json
    python -m dpa_review.convert ...

Reads the fact-proposal.json that dpa-review-extract wrote and a person has reviewed, and writes the
accepted facts as a DPA description, each with its clause, lines and quote under `evidence`. It runs no
check: the description is reviewed only when someone runs dpa-review on it.

Nothing is written, and the command exits 3, while the review is incomplete or the result would not be a
valid input:

* a fact still has the status "proposed": leaving it out would lose, say, a sub-processor without a word;
* the reviewer has not confirmed that every sub-processor and every destination is listed, because a
  missing one is never checked;
* two accepted facts give the same key, or an accepted fact names no key of the input contract;
* the description breaks the input contract (contract.py).
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path
from typing import Any

from dpa_review import __version__
from dpa_review.cli import EXIT_INPUT_ERROR, STDIN, ReviewArgumentParser, parse_object, read_text
from dpa_review.contract import CONTRACT, KeyPath, format_path, parse_fact_path, violations
from dpa_review.extract import (
    ACCEPTED,
    CONFIRMATIONS,
    NEW_DESTINATION,
    NEW_SUBPROCESSOR,
    PROPOSED,
    SCHEMA,
    STATUSES,
    quoted,
)
from dpa_review.facts import key_lines, line_of

_TOP_LEVEL = {"schema", "text", "how_to_review", "confirm", "facts", "to_check", "not_found", "disclaimer"}
_FACT_KEYS = {"status", "path", "value", "source", "note"}


class ProposalError(ValueError):
    """The proposal cannot be converted. `problems` pairs each reason with the place it concerns."""

    def __init__(self, problems: list[tuple[KeyPath, str]]):
        self.problems = problems
        super().__init__("; ".join(message for _, message in problems))


def _target(path: Any) -> tuple[KeyPath | None, str]:
    """Where an accepted fact goes in the input, or why its path names no single fact."""
    if path in (NEW_SUBPROCESSOR, NEW_DESTINATION):
        return tuple(path[:-2].split(".")), ""
    parsed = parse_fact_path(path) if isinstance(path, str) else None
    if parsed is None or parsed[0] in {"evidence", "$schema"} or parsed[0] not in CONTRACT:
        return None, "names no fact of the input contract"
    if parsed[0] == "subprocessors":
        return None, f'must be "{NEW_SUBPROCESSOR}", with the whole entry as its value'
    if parsed[:2] == ("transfers", "destinations"):
        return None, f'must be "{NEW_DESTINATION}", with one country code as its value'
    spec = CONTRACT[parsed[0]]
    depth = 1
    if spec.kind == "section":
        field = spec.fields.get(parsed[1]) if len(parsed) > 1 else None
        if field is None:
            return None, "names no fact of the input contract"
        depth = 3 if field.kind == "by_country" else 2
        if depth == 3 and len(parsed) == 2:
            return None, f'needs a country code, such as "{path}.US"'
    if len(parsed) != depth or not all(isinstance(part, str) for part in parsed):
        return None, "names no fact of the input contract"
    return parsed, ""


def _evidence(source: Any) -> dict[str, str] | None:
    """The evidence entry for a source, None without one. Raises ValueError when it is malformed."""
    if source is None:
        return None
    if not isinstance(source, dict):
        raise ValueError("source must be an object")
    lines, quote, clause = source.get("lines"), source.get("quote"), source.get("clause")
    lead = source.get("lead_in")
    if clause is not None and not isinstance(clause, str):
        raise ValueError("source.clause must be a string")
    if quote is not None and not isinstance(quote, str):
        raise ValueError("source.quote must be a string")
    if lead is not None and not (isinstance(lead, dict) and isinstance(lead.get("quote"), str) and quote):
        raise ValueError("source.lead_in must be an object with a quote, beside source.quote")
    where = [clause.strip()] if clause and clause.strip() else []
    if lines is not None:
        if not isinstance(lines, list) or len(lines) != 2 or any(type(line) is not int for line in lines):
            raise ValueError("source.lines must hold the first and the last line, such as [12, 14]")
        where.append(f"line {lines[0]}" if lines[0] == lines[1] else f"lines {lines[0]}-{lines[1]}")
    entry = {}
    if where:
        entry["clause"] = ", ".join(where)
    if quote and quote.strip():
        entry["quote"] = quoted(source)
    return entry or None


def convert(proposal: dict[str, Any]) -> dict[str, Any]:
    """The DPA description the accepted facts give. Raises ProposalError when the review is incomplete."""
    problems: list[tuple[KeyPath, str]] = []
    if proposal.get("schema") != SCHEMA:
        raise ProposalError([((), f"it is not a fact proposal ({SCHEMA}) that dpa-review-extract wrote")])
    for key in proposal:
        if key not in _TOP_LEVEL:
            problems.append(((key,), f"unknown key {key!r}"))
    confirm = proposal.get("confirm")
    for key, meaning in CONFIRMATIONS.items():
        if not isinstance(confirm, dict) or confirm.get(key) is not True:
            problems.append((("confirm", key), f"confirm.{key} is not true: set it once {meaning}"))
    facts = proposal.get("facts")
    if not isinstance(facts, list):
        raise ProposalError([*problems, (("facts",), "facts must be a list")])

    dpa: dict[str, Any] = {key: [] if spec.kind == "entries" else {} for key, spec in CONTRACT.items() if spec.required}
    dpa["transfers"]["destinations"] = []
    evidence: dict[str, dict[str, str]] = {}
    origin: dict[KeyPath, int] = {}  # where each part of the description comes from
    for index, fact in enumerate(facts):
        place: KeyPath = ("facts", index)
        if not isinstance(fact, dict):
            problems.append((place, "a fact must be an object"))
            continue
        path, status = fact.get("path"), fact.get("status")
        name = f"fact {index + 1} ({path})"
        for key in fact:
            if key not in _FACT_KEYS:
                problems.append((place + (key,), f"{name}: unknown key {key!r}"))
        if status == PROPOSED:
            problems.append((place + ("status",), f"{name} is still {PROPOSED!r}: accept or reject it"))
            continue
        if status not in STATUSES:
            problems.append((place + ("status",), f"{name}: status must be one of {', '.join(STATUSES)}; got {status!r}"))
            continue
        if status != ACCEPTED:
            continue
        if "value" not in fact:
            problems.append((place, f"{name} has no value"))
            continue
        target, reason = _target(path)
        if target is None:
            problems.append((place + ("path",), f"{name}: the path {reason}"))
            continue
        try:
            entry = _evidence(fact.get("source"))
        except ValueError as exc:
            problems.append((place + ("source",), f"{name}: {exc}"))
            continue
        parent: Any = dpa
        for part in target[:-1]:
            parent = parent.setdefault(part, {})
        if path in (NEW_SUBPROCESSOR, NEW_DESTINATION):
            parent[target[-1]].append(fact["value"])
            target += (len(parent[target[-1]]) - 1,)
        elif target in origin:
            problems.append((place + ("path",), f"{name} repeats fact {origin[target] + 1}: accept one of them and reject the other"))
            continue
        else:
            parent[target[-1]] = fact["value"]
        origin[target] = index
        if entry:
            evidence[format_path(target)] = entry
    if problems:
        raise ProposalError(problems)

    ordered = {key: dpa[key] for key in CONTRACT if key in dpa}
    for key, spec in CONTRACT.items():
        if spec.kind == "section" and key in ordered:
            ordered[key] = {name: ordered[key][name] for name in spec.fields if name in ordered[key]}
    if evidence:
        ordered["evidence"] = evidence
    broken = violations(ordered)
    if broken:
        # Point at the accepted fact the offending part came from.
        def fact_of(path: KeyPath) -> KeyPath:
            while path and path not in origin:
                path = path[:-1]
            return ("facts", origin[path]) if path else ("facts",)

        raise ProposalError([(fact_of(violation.path), violation.message) for violation in broken])
    return ordered


def build_parser() -> argparse.ArgumentParser:
    parser = ReviewArgumentParser(
        prog="dpa-review-convert",
        description="Write the accepted facts of a reviewed proposal as the input dpa-review reads. Runs no check.",
        epilog="Exit codes: 0 the description was written; 3 it was not (a fact without a decision, an unconfirmed "
        "list, a result that breaks the input contract, an output file that already exists, or a usage error).",
    )
    parser.add_argument("--input", required=True, help="The reviewed fact-proposal.json, or '-' for standard input.")
    parser.add_argument(
        "--out",
        default=None,
        help="The JSON file to write; standard output when omitted. An existing file is never overwritten, because "
        "it may hold facts added by hand.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return _run(args)
    except Exception:
        # Python exits 1 on an uncaught exception, which reads as NEEDS_REVIEW for dpa-review.
        traceback.print_exc()
        print("error: dpa-review-convert failed unexpectedly, so nothing was written.", file=sys.stderr)
        return EXIT_INPUT_ERROR


def _run(args: argparse.Namespace) -> int:
    name = "standard input" if args.input == STDIN else args.input
    try:
        text = read_text(args.input)
        proposal = parse_object(text, name)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR
    try:
        dpa = convert(proposal)
    except ProposalError as exc:
        count = len(exc.problems)
        print(f"error: {name} was not converted ({count} problem{'s' if count != 1 else ''}):", file=sys.stderr)
        lines = key_lines(text)
        for path, message in exc.problems:
            print(f"  line {line_of(lines, path)}: {message}", file=sys.stderr)
        print("See docs/free-text-extraction.md.", file=sys.stderr)
        return EXIT_INPUT_ERROR

    output = json.dumps(dpa, indent=2, ensure_ascii=False) + "\n"
    try:
        output.encode("utf-8")  # JSON can escape half of a surrogate pair, which no file can hold
    except UnicodeEncodeError as exc:
        print(f"error: {name} holds text that is not valid Unicode ({exc.reason})", file=sys.stderr)
        return EXIT_INPUT_ERROR
    rejected = sum(fact["status"] != ACCEPTED for fact in proposal["facts"])
    if args.out:
        try:
            with Path(args.out).open("x", encoding="utf-8") as file:
                file.write(output)
        except FileExistsError:
            print(f"error: {args.out} already exists and may hold facts added by hand. Choose another --out file.", file=sys.stderr)
            return EXIT_INPUT_ERROR
        except OSError as exc:
            print(f"error: cannot write to {args.out}: {exc.strerror or exc}", file=sys.stderr)
            return EXIT_INPUT_ERROR
    else:
        sys.stdout.write(output)
    print(
        f"Wrote {len(proposal['facts']) - rejected} accepted facts to {args.out or 'standard output'} ({rejected} rejected). "
        "No check has run: review the description with dpa-review.",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
