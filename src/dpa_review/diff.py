"""Compare two review packets, for the second review of a DPA after a redline.

    dpa-review-diff --before first/review-packet.json --after second/review-packet.json --out diff

Reads two review-packet.json files that dpa-review wrote, and lists the rules that were opened, closed or
changed in status or severity between them, the two review states, and the SHA-256 of each source. With
--out, writes review-diff.md and review-diff.json.

The diff is never a gate and decides no review state. It exits 0 when the diff was written, whatever the
packets say, and 3 when it was not: a packet that cannot be read or fails the checks below, a usage error,
an output that cannot be written, or an unexpected failure (with its traceback).

A packet is refused when its findings do not support its own review state or summary, when a rule that runs
in every review has no finding, or when it holds a rule, status or severity this version does not know. It
was then edited, or written by a version with other rules. An edit that keeps the packet consistent is not
detected: only a new review of the DPA description shows what the rules decide.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dpa_review import __version__
from dpa_review.checks import SEVERITY_ORDER, Finding, reference_data, run_all_checks
from dpa_review.citations import RULE_CITATIONS, catalogue_rule
from dpa_review.cli import EXIT_INPUT_ERROR, ReviewArgumentParser, parse_object
from dpa_review.review import OPEN_STATUSES, decide_state, summarise

SCHEMA = "dpa-review.review-diff.v1"
STATUSES = ("PRESENT", "MISSING", "NEEDS_REVIEW")
FINDING_FIELDS = ("rule_id", "title", "citation", "severity", "status", "detail", "remediation")
# Compared when the status and the severity are the same.
TEXT_FIELDS = ("title", "citation", "detail", "remediation", "evidence", "citation_status")
SECTIONS = ("opened", "closed", "changed", "text_changed")
ABSENT = "absent"

DISCLAIMER = (
    "This diff is generated from two automated first-pass review packets. It is not legal advice and must be "
    "reviewed by a qualified lawyer before any decision."
)
_NOT_THIS_VERSION = (
    "The packet was edited, or written by a version of dpa-review with other rules. Review the DPA description "
    "again with this version."
)


@dataclass(frozen=True)
class Packet:
    """One review-packet.json that passed the checks."""

    title: str
    review_state: str
    source_dpa_sha256: str | None  # None in a packet from before the hash was recorded
    packet_sha256: str
    reference_data: dict[str, Any] | None  # None in a packet from before the dates were recorded
    findings: dict[str, dict[str, Any]]  # by rule id


def _not_a_packet(name: str, problem: str) -> ValueError:
    return ValueError(f"{name} is not a review packet that dpa-review wrote (review-packet.json): {problem}")


def _findings(name: str, value: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(value, list):
        raise _not_a_packet(name, "it has no list of findings")
    findings: dict[str, dict[str, Any]] = {}
    for number, item in enumerate(value, 1):
        if not isinstance(item, dict):
            raise _not_a_packet(name, f"finding {number} is not an object")
        for field in FINDING_FIELDS:
            if not isinstance(item.get(field), str):
                raise _not_a_packet(name, f"finding {number} has no text for {field!r}")
        rule_id = item["rule_id"]
        if catalogue_rule(rule_id) not in RULE_CITATIONS:
            raise ValueError(f"{name} has a finding for the unknown rule {rule_id!r}. {_NOT_THIS_VERSION}")
        for field, known in (("status", STATUSES), ("severity", SEVERITY_ORDER)):
            if item[field] not in known:
                raise ValueError(f"{name} gives {rule_id} the unknown {field} {item[field]!r}. {_NOT_THIS_VERSION}")
        if rule_id in findings:
            raise ValueError(f"{name} has a finding for {rule_id} more than once. {_NOT_THIS_VERSION}")
        findings[rule_id] = item
    return findings


def _check_consistency(name: str, data: dict[str, Any], findings: dict[str, dict[str, Any]]) -> None:
    """Refuse a packet whose review state could not have come from its findings under this version's rules."""
    # An empty input still gets a finding from each rule that runs in every review.
    for rule_id in (finding.rule_id for finding in run_all_checks({})):
        if rule_id not in findings:
            raise ValueError(f"{name} has no finding for {rule_id}, a rule that runs in every review. {_NOT_THIS_VERSION}")
    summary = summarise([Finding(**{field: item[field] for field in FINDING_FIELDS}) for item in findings.values()])
    state = decide_state(summary)
    if data["review_state"] != state:
        raise ValueError(f"{name} states {data['review_state']}, but its findings give {state}. {_NOT_THIS_VERSION}")
    if data["summary"] != summary:
        raise ValueError(f"{name} is inconsistent: its summary does not match its findings. {_NOT_THIS_VERSION}")


def _is_reference_data(value: Any) -> bool:
    """Whether a packet's reference_data has the fields and types this version writes."""
    return isinstance(value, dict) and all(
        type(value.get(key)) is type(current) for key, current in reference_data().items()
    )


def load_packet(path: str) -> Packet:
    """Read and check one packet. Raises ValueError with a one-line message."""
    try:
        content = Path(path).read_bytes()
    except OSError as exc:
        raise ValueError(f"cannot read {path}: {exc.strerror or exc}") from exc
    try:
        data = parse_object(content.decode("utf-8"), path)
        # JSON can escape half of a surrogate pair. dpa-review writes no such packet, and no diff could hold it.
        json.dumps(data, ensure_ascii=False).encode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{path} is not valid UTF-8 text: {exc.reason}") from exc
    except UnicodeEncodeError as exc:
        raise _not_a_packet(path, f"it holds text that is not valid Unicode ({exc.reason})") from exc
    findings = _findings(path, data.get("findings"))
    for field in ("title", "review_state"):
        if not isinstance(data.get(field), str):
            raise _not_a_packet(path, f"it has no text for {field!r}")
    if not isinstance(data.get("summary"), dict):
        raise _not_a_packet(path, "it has no 'summary'")
    source = data.get("source_dpa_sha256")
    if source is not None and not (isinstance(source, str) and re.fullmatch(r"[0-9a-f]{64}", source)):
        raise _not_a_packet(path, "source_dpa_sha256 is not a SHA-256")
    dates = data.get("reference_data")
    if dates is not None and not _is_reference_data(dates):
        raise _not_a_packet(path, "reference_data does not hold the dates of the adequacy table and the EEA list")
    _check_consistency(path, data, findings)
    return Packet(
        title=data["title"],
        review_state=data["review_state"],
        source_dpa_sha256=source,
        packet_sha256=hashlib.sha256(content).hexdigest(),
        reference_data=dates,
        findings=findings,
    )


def _side(finding: dict[str, Any] | None) -> dict[str, Any]:
    """What one packet says about a rule. `absent` when it has no finding for the rule."""
    fields = [field for field in FINDING_FIELDS if field != "rule_id"]
    if finding is None:
        return {**dict.fromkeys(fields), "status": ABSENT}
    return {field: finding[field] for field in fields}


def _differing_text(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    fields = [field for field in TEXT_FIELDS if before.get(field) != after.get(field)]
    # A packet from before the citation status was recorded says nothing about it.
    if "citation_status" in fields and not ("citation_status" in before and "citation_status" in after):
        fields.remove("citation_status")
    return fields


def _is_open(finding: dict[str, Any] | None) -> bool:
    return finding is not None and finding["status"] in OPEN_STATUSES


def _provenance(packet: Packet) -> dict[str, Any]:
    return {
        "title": packet.title,
        "review_state": packet.review_state,
        "source_dpa_sha256": packet.source_dpa_sha256,
        "packet_sha256": packet.packet_sha256,
        "reference_data": packet.reference_data,
    }


def _notes(before: Packet, after: Packet, sections: dict[str, list[dict[str, Any]]]) -> list[str]:
    notes = [
        "This diff decides no review state and is never a gate. The review state of the later DPA description is "
        "the one its own packet gives."
    ]
    if sections["closed"]:
        notes.append(
            "Closed means that the rule is open in the earlier packet and not in the later one. It does not show that "
            "the DPA was remedied."
        )
    if any(ABSENT in (entry["before"]["status"], entry["after"]["status"]) for name in SECTIONS for entry in sections[name]):
        notes.append(
            f"`{ABSENT}` means that the packet has no finding for the rule, for example because a sub-processor or a "
            "destination was added, removed or renamed in the input."
        )
    if before.source_dpa_sha256 is not None and before.source_dpa_sha256 == after.source_dpa_sha256:
        note = "Both packets were written from the same DPA description."
        if any(sections.values()):
            note += " The differences come from the version of dpa-review, its reference data or an edited packet."
        notes.append(note)
    if None in (before.source_dpa_sha256, after.source_dpa_sha256, before.reference_data, after.reference_data):
        notes.append(
            "A packet without the SHA-256 of its DPA description or the dates of its reference data was written by an "
            "older version of dpa-review."
        )
    elif before.reference_data != after.reference_data:
        notes.append(
            "The reference data differs between the packets, so a transfer finding can differ although the DPA "
            "description did not change."
        )
    if before.title != after.title:
        notes.append("The packets have different titles. Check that both describe the same agreement.")
    return notes


def compare(before: Packet, after: Packet) -> dict[str, Any]:
    """The differences between two packets, in a fixed order: severity, then rule id."""
    sections: dict[str, list[dict[str, Any]]] = {name: [] for name in SECTIONS}
    unchanged = 0

    def order(rule_id: str) -> tuple[int, str]:
        found = [packet.findings[rule_id]["severity"] for packet in (before, after) if rule_id in packet.findings]
        return -max(SEVERITY_ORDER[severity] for severity in found), rule_id

    for rule_id in sorted(before.findings.keys() | after.findings.keys(), key=order):
        old, new = before.findings.get(rule_id), after.findings.get(rule_id)
        entry: dict[str, Any] = {"rule_id": rule_id, "before": _side(old), "after": _side(new)}
        if _is_open(new) and not _is_open(old):
            sections["opened"].append(entry)
        elif _is_open(old) and not _is_open(new):
            sections["closed"].append(entry)
        elif old is None or new is None or (old["status"], old["severity"]) != (new["status"], new["severity"]):
            sections["changed"].append(entry)
        elif fields := _differing_text(old, new):
            # The evidence and the citation status are not part of _side, so add what differs.
            sides = {"before": old, "after": new}
            texts = {side: {**entry[side], **{name: finding.get(name) for name in fields}} for side, finding in sides.items()}
            sections["text_changed"].append({**entry, **texts, "fields": fields})
        else:
            unchanged += 1
    return {
        "schema": SCHEMA,
        "before": _provenance(before),
        "after": _provenance(after),
        "counts": {**{name: len(entries) for name, entries in sections.items()}, "unchanged": unchanged},
        **sections,
        "notes": _notes(before, after, sections),
        "disclaimer": DISCLAIMER,
    }


def _cell(text: Any) -> str:
    """Packet text made safe for one Markdown table cell."""
    return " ".join(str(text).split()).replace("|", "\\|")


def _state(side: dict[str, Any]) -> str:
    return side["status"] if side["severity"] is None else f"{side['status']} ({side['severity']})"


def _provenance_rows(data: dict[str, Any]) -> list[str]:
    def reference(side: dict[str, Any], as_of: str, count: str, unit: str) -> str | None:
        dates = side["reference_data"]
        return None if dates is None else f"{dates[as_of]} ({dates[count]} {unit})"

    values = (
        ("Packet", lambda side: side["title"]),
        ("Review state", lambda side: side["review_state"]),
        ("SHA-256 of the DPA description", lambda side: side["source_dpa_sha256"]),
        ("SHA-256 of the packet file", lambda side: side["packet_sha256"]),
        ("Adequacy table as at", lambda side: reference(side, "adequacy_table_as_of", "adequacy_decisions", "decisions")),
        ("EEA list as at", lambda side: reference(side, "eea_list_as_of", "eea_states", "states")),
    )
    lines = ["| | Before | After |", "| --- | --- | --- |"]
    for label, value in values:
        cells = [_cell("not recorded" if (found := value(data[side])) is None else found) for side in ("before", "after")]
        lines.append(f"| {label} | {cells[0]} | {cells[1]} |")
    return lines


def render_diff(data: dict[str, Any]) -> str:
    """The diff as Markdown."""
    counts = data["counts"]
    states = data["before"]["review_state"], data["after"]["review_state"]
    lines = [
        "# Review packet diff",
        "",
        f"**Review state: {states[0]} in both packets**" if states[0] == states[1]
        else f"**Review state: {states[0]} before, {states[1]} after**",
        "",
        *_provenance_rows(data),
        "",
        f"Rules: opened {counts['opened']}, closed {counts['closed']}, changed {counts['changed']}, "
        f"other text {counts['text_changed']}, unchanged {counts['unchanged']}",
        "",
    ]
    if not any(data[name] for name in ("opened", "closed", "changed")):
        lines += ["No rule was opened, closed or changed in status or severity.", ""]
    for name, heading in (("opened", "Opened"), ("closed", "Closed"), ("changed", "Changed in status or severity")):
        if not data[name]:
            continue
        lines += [
            f"## {heading}",
            "",
            "| Rule | Finding | Before | After | Remediation in the later packet |",
            "| --- | --- | --- | --- | --- |",
        ]
        for entry in data[name]:
            before, after = entry["before"], entry["after"]
            title = before["title"] if after["title"] is None else after["title"]
            lines.append(
                f"| `{_cell(entry['rule_id'])}` | {_cell(title)} | {_state(before)} | {_state(after)} "
                f"| {_cell(after['remediation'] or 'n/a')} |"
            )
        lines.append("")
    if data["text_changed"]:
        lines += [
            "## Same status and severity, other text",
            "",
            "| Rule | Finding | Status | Fields that differ |",
            "| --- | --- | --- | --- |",
        ]
        for entry in data["text_changed"]:
            after = entry["after"]
            fields = ", ".join(f"`{field}`" for field in entry["fields"])
            lines.append(f"| `{_cell(entry['rule_id'])}` | {_cell(after['title'])} | {_state(after)} | {fields} |")
        lines.append("")
    lines += ["---", ""]
    for note in data["notes"]:
        lines += [note, ""]
    lines += [f"_{data['disclaimer']}_", ""]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = ReviewArgumentParser(
        prog="dpa-review-diff",
        description="List the rules opened, closed or changed between two review packets. The diff decides no "
        "review state and is never a gate.",
        epilog="Exit codes: 0 the diff was written, whatever the packets say; 3 it was not (a packet that cannot be "
        "read or is not consistent, or a usage error).",
    )
    parser.add_argument("--before", required=True, help="The review-packet.json of the earlier review.")
    parser.add_argument("--after", required=True, help="The review-packet.json of the later review.")
    parser.add_argument("--out", default=None, help="Output directory for review-diff.md and review-diff.json.")
    parser.add_argument(
        "--format", choices=("md", "json"), default="md", help="What to print: Markdown (default) or JSON."
    )
    parser.add_argument("--quiet", action="store_true", help="Print nothing on standard output; needs --out.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.quiet and not args.out:
        parser.error("--quiet needs --out: without it the diff would be written nowhere")
    try:
        return _run(args)
    except Exception:
        # Python exits 1 on an uncaught exception, which reads as NEEDS_REVIEW for dpa-review.
        traceback.print_exc()
        print("error: dpa-review-diff failed unexpectedly, so no diff was written.", file=sys.stderr)
        return EXIT_INPUT_ERROR


def _run(args: argparse.Namespace) -> int:
    packets = []
    for path in (args.before, args.after):
        try:
            packets.append(load_packet(path))
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
    if len(packets) != 2:
        return EXIT_INPUT_ERROR

    data = compare(*packets)
    markdown = render_diff(data)
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if args.out:
        out_dir = Path(args.out)
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "review-diff.md").write_text(markdown, encoding="utf-8")
            (out_dir / "review-diff.json").write_text(text, encoding="utf-8")
        except OSError as exc:
            print(f"error: cannot write to {args.out}: {exc.strerror or exc}", file=sys.stderr)
            return EXIT_INPUT_ERROR
    if not args.quiet:
        if args.format == "json":
            sys.stdout.write(text)
        else:
            print(markdown)
    return 0


if __name__ == "__main__":
    sys.exit(main())
