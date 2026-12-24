"""Where each finding comes from in the input: the facts a rule reads, the evidence the input
records for them, and the line each fact is on.

The rules in checks.py read facts by key. This module maps a finding back to those keys, so
the packet can print the clause and quote recorded under `evidence` next to the finding, and
SARIF output can point at the line of the JSON file that decided it. tests/test_facts.py
checks that every rule maps to at least one fact the input contract defines.
"""

from __future__ import annotations

import bisect
import json
import re
from typing import Any

from dpa_review.checks import (
    ADEQUACY,
    DPF_COUNTRY,
    EEA,
    RECIPIENT_FACTS,
    SUBPROCESSOR_TRANSFER_PREFIX,
    destination_facts,
    reads_dpf_certification,
    recorded_review_date,
    scope_question_reads_impact_assessment,
    subprocessor_facts,
    subprocessor_rule_id,
)
from dpa_review.contract import KeyPath, format_path, parse_fact_path

_ART28_FLAGS = "art28."
# Facts a transfer rule reads per destination, keyed by country under `transfers`: the mechanism, the
# importer's DPF certification (_reads_dpf_flags) and the fact that only the derogation reads.
_PER_COUNTRY = (
    ("mechanisms", None),
    ("dpf_certified", "dpf"),
    ("dpf_covers_hr_data", "dpf"),
    ("dpf_covers_non_hr_data", "dpf"),
    ("occasional_and_not_repetitive", "derogation_art49"),
)
# Whether each type of data is transferred: read with a DPF certification, which must cover it.
_DATA_TRANSFERRED = (("processing", "includes_hr_data"), ("processing", "includes_non_hr_data"))


def _subprocessor_rule_id(entry: dict, index: int) -> str:
    # The name checks.check_transfers uses (checks.subprocessor_name: the position when none is
    # recorded), passed to the one shared derivation, checks.subprocessor_rule_id.
    name = entry.get("name")
    return subprocessor_rule_id(name if isinstance(name, str) and name else f"Sub-processor {index + 1}")


def _reads_dpf_flags(dpa: dict, country: Any, mechanism: Any) -> bool:
    """Whether the transfer rule reads the importer's DPF certification (checks.reads_dpf_certification)."""
    if not isinstance(country, str):
        return False
    recorded = mechanism if isinstance(mechanism, str) else None
    return reads_dpf_certification(country, recorded, recorded_review_date(dpa))


def _data_transferred(dpa: dict, country: Any, mechanism: Any, certified: Any) -> list[KeyPath]:
    """The recorded types of data transferred, which a dpf transfer reads, and any other transfer to the
    United States once a DPF certification is recorded for the importer."""
    is_dpf = isinstance(mechanism, str) and mechanism.lower() == "dpf"
    if not is_dpf and not (certified is True and _reads_dpf_flags(dpa, country, mechanism)):
        return []
    processing = dpa.get("processing")
    if not isinstance(processing, dict):
        return []
    return [path for path in _DATA_TRANSFERRED if path[1] in processing]


_IMPACT_ASSESSMENT = ("transfers", "transfer_impact_assessment")


def _impact_assessment(dpa: dict, country: Any, mechanism: Any, facts: dict[str, Any]) -> list[KeyPath]:
    """The recorded transfer impact assessment, which the transfer rule reads for an Art. 46
    safeguard recorded for a destination whose adequacy decision may not cover the importer or did not yet
    apply to the United Kingdom."""
    if not isinstance(country, str) or not isinstance(mechanism, str):
        return []
    if not scope_question_reads_impact_assessment(country, mechanism, facts, recorded_review_date(dpa)):
        return []
    transfers = dpa.get("transfers")
    if not isinstance(transfers, dict) or _IMPACT_ASSESSMENT[1] not in transfers:
        return []
    return [_IMPACT_ASSESSMENT]


def _review_date(dpa: dict, country: Any, mechanism: Any) -> list[KeyPath]:
    """The recorded review date, which a transfer rule reads for a destination with an adequacy decision
    and, outside the EEA, for the SCCs."""
    if dpa.get("review_date") is None or not isinstance(country, str):
        return []
    code = country.upper()
    sccs = isinstance(mechanism, str) and mechanism.lower() == "sccs" and code not in EEA
    return [("review_date",)] if code in ADEQUACY or code == DPF_COUNTRY or sccs else []


def _recipient_facts(transfers: dict, code: str) -> list[KeyPath]:
    """The facts about the importer at a destination that its adequacy decision's conditions read."""
    decision = ADEQUACY.get(code.upper())
    read = {condition.fact for condition in decision.conditions} if decision else set()
    found: list[KeyPath] = []
    for name in RECIPIENT_FACTS:
        recorded = transfers.get(name)
        if name in read and isinstance(recorded, dict):
            found += [("transfers", name, key) for key in recorded if key.lower() == code]
    return found


def _recorded_for(transfers: dict, name: str, code: str) -> Any:
    """What `transfers.<name>` records for a destination, or None."""
    recorded = transfers.get(name)
    if not isinstance(recorded, dict):
        return None
    return next((value for key, value in recorded.items() if key.lower() == code), None)


def rule_facts(dpa: dict, rule_id: str) -> list[KeyPath]:
    """The input paths the rule with this id reads, in the order the rule reads them."""
    if rule_id.startswith(_ART28_FLAGS):
        return [("art28_clauses", rule_id[len(_ART28_FLAGS):])]
    if rule_id.startswith("processing."):
        return [("processing", rule_id.split(".", 1)[1])]
    if rule_id == "subprocessor.authorization":
        return [("art28_clauses", "subprocessor_authorization")]
    if rule_id == "subprocessor.flowdown":
        return [("art28_clauses", "subprocessor_flowdown")]
    if rule_id == "breach.processor_notifies":
        return [
            ("breach_notification", "processor_notifies_controller"),
            ("breach_notification", "timing"),
        ]
    if rule_id == "transfer.impact_assessment":
        return [("transfers", "transfer_impact_assessment")]
    if rule_id.startswith("ccpa."):
        return [("ccpa", rule_id.split(".", 1)[1])]
    if rule_id.startswith(SUBPROCESSOR_TRANSFER_PREFIX):
        entries = dpa.get("subprocessors") or []
        matched: list[KeyPath] = []
        for index, entry in enumerate(entries):
            if isinstance(entry, dict) and _subprocessor_rule_id(entry, index) == rule_id:
                matched.append(("subprocessors", index))
                matched += _data_transferred(
                    dpa, entry.get("country"), entry.get("transfer_mechanism"), entry.get("dpf_certified")
                )
                matched += _impact_assessment(
                    dpa, entry.get("country"), entry.get("transfer_mechanism"), subprocessor_facts(entry, index)
                )
                matched += _review_date(dpa, entry.get("country"), entry.get("transfer_mechanism"))
        return matched
    if rule_id.startswith("transfer."):
        code = rule_id.split(".", 1)[1]
        transfers = dpa.get("transfers") or {}
        destinations = transfers.get("destinations") or []
        facts: list[KeyPath] = [
            ("transfers", "destinations", index)
            for index, country in enumerate(destinations)
            if str(country).lower() == code
        ]
        mechanism = _recorded_for(transfers, "mechanisms", code)
        for name, read_for in _PER_COUNTRY:
            recorded = transfers.get(name)
            if not isinstance(recorded, dict):
                continue
            # A dpf_* fact of an importer outside the United States or a derogation fact recorded beside
            # another mechanism is not read by the rule, so it is not this finding's evidence.
            if read_for == "dpf":
                if not _reads_dpf_flags(dpa, code, mechanism):
                    continue
            elif read_for and (not isinstance(mechanism, str) or mechanism.lower() != read_for):
                continue
            facts += [("transfers", name, key) for key in recorded if key.lower() == code]
        return (
            facts
            + _recipient_facts(transfers, code)
            + _data_transferred(dpa, code, mechanism, _recorded_for(transfers, "dpf_certified", code))
            + _impact_assessment(dpa, code, mechanism, destination_facts(dpa, code))
            + _review_date(dpa, code, mechanism)
        )
    return []


def _related(evidence_path: KeyPath, fact: KeyPath) -> bool:
    """Evidence applies to a fact it names, to a part of that fact, or to a section holding it."""
    shorter = min(len(evidence_path), len(fact))
    return evidence_path[:shorter] == fact[:shorter]


def evidence_for(dpa: dict, rule_id: str) -> list[dict[str, str]]:
    """The evidence entries the input records for the facts this rule reads, in input order."""
    evidence = dpa.get("evidence")
    if not isinstance(evidence, dict):
        return []
    facts = rule_facts(dpa, rule_id)
    found = []
    for key, item in evidence.items():
        path = parse_fact_path(key)
        if path is None or not isinstance(item, dict):
            continue
        if any(_related(path, fact) for fact in facts):
            entry = {"fact": format_path(path)}
            entry.update({name: item[name] for name in ("clause", "quote") if isinstance(item.get(name), str)})
            found.append(entry)
    return found


# --- Line numbers ------------------------------------------------------------

_WHITESPACE = re.compile(r"[ \t\n\r]*")


def key_lines(text: str) -> dict[KeyPath, int]:
    """The 1-based line of every key and list item in a JSON document that json.loads accepts.

    The path () is the document itself. A repeated key keeps the line of its first occurrence.
    """
    newlines = [match.start() for match in re.finditer("\n", text)]
    decoder = json.JSONDecoder()
    lines: dict[KeyPath, int] = {}

    def line(offset: int) -> int:
        return bisect.bisect_left(newlines, offset) + 1

    def skip(index: int) -> int:
        return _WHITESPACE.match(text, index).end()

    def value(index: int, path: KeyPath) -> int:
        index = skip(index)
        lines.setdefault(path, line(index))
        char = text[index]
        if char == "{":
            index = skip(index + 1)
            if text[index] == "}":
                return index + 1
            while True:
                key_start = skip(index)
                key, index = json.decoder.scanstring(text, key_start + 1)
                lines.setdefault(path + (key,), line(key_start))
                index = skip(index) + 1  # the colon
                index = value(index, path + (key,))
                index = skip(index)
                if text[index] == "}":
                    return index + 1
                index += 1  # the comma
        if char == "[":
            index = skip(index + 1)
            if text[index] == "]":
                return index + 1
            position = 0
            while True:
                index = skip(value(index, path + (position,)))
                if text[index] == "]":
                    return index + 1
                index += 1
                position += 1
        return decoder.raw_decode(text, index)[1]

    value(0, ())
    return lines


def line_of(lines: dict[KeyPath, int], path: KeyPath) -> int:
    """The line of `path`, or of its nearest ancestor the input records."""
    while path and path not in lines:
        path = path[:-1]
    return lines.get(path, 1)
