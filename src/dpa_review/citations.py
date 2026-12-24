"""How far each rule's citation has been checked against the primary source.

One entry per rule id, with one of three statuses:

- VERIFIED: the repository owner checked this exact citation against the primary source. The record
  holds the citation text, the date and the source URL.
- VERIFY: no such check is recorded.
- VERIFY_PINPOINT: the source is right, but the article, paragraph or section it names still has to be
  checked.

Every rule starts at VERIFY, and only the repository owner adds a VerifiedCitation or sets VERIFY_PINPOINT.
A record applies to the
exact text a finding prints: a transfer rule cites other provisions for each transfer basis, so its
citations are recorded one by one, and a citation that changes later falls back to the status of its rule.

The status is output only. No rule, review state or exit code reads it. `sources` names the texts to check
a rule's citations against by their id in sources/manifest.json (the CELEX number, or the `id` of a text
consulted). It does not say that they were checked.
"""

from __future__ import annotations

from dataclasses import dataclass

from dpa_review.checks import ADEQUACY, DPF_ADEQUACY, SUBPROCESSOR_TRANSFER_PREFIX, parse_review_date

VERIFIED = "VERIFIED"
VERIFY = "VERIFY"
VERIFY_PINPOINT = "VERIFY_PINPOINT"


@dataclass(frozen=True)
class VerifiedCitation:
    """One citation the repository owner checked against the primary source."""

    citation: str  # the exact text a finding prints
    verified_on: str  # YYYY-MM-DD
    source_url: str

    def __post_init__(self) -> None:
        if not self.citation:
            raise ValueError("a verified citation needs the citation text that was checked")
        # The same strict form as review_date, because date.fromisoformat accepts more on Python 3.11 and later.
        if parse_review_date(self.verified_on, "verified_on") is None:
            raise ValueError(f"the verified citation {self.citation!r} needs the date it was checked on")
        if not self.source_url.startswith("https://"):
            raise ValueError(f"the verified citation {self.citation!r} needs the https:// URL of its source")


@dataclass(frozen=True)
class RuleCitation:
    """The registry entry of one rule id. `status` is that of every citation without a record in `verified`."""

    sources: tuple[str, ...]
    status: str = VERIFY
    verified: tuple[VerifiedCitation, ...] = ()

    def __post_init__(self) -> None:
        if self.status not in {VERIFY, VERIFY_PINPOINT}:
            raise ValueError(
                f"status must be {VERIFY} or {VERIFY_PINPOINT}, got {self.status!r}; record a checked citation "
                "in `verified` with its date and source URL"
            )


TRANSFER_RULE = "transfer.<country>"
SUBPROCESSOR_TRANSFER_RULE = SUBPROCESSOR_TRANSFER_PREFIX + "<name>"

_GDPR = "32016R0679"
_SUPPLEMENTARY_MEASURES = "EDPB-Recommendations-01-2020"
# The decision a transfer finding cites depends on the destination, so every adequacy decision is a source.
ADEQUACY_SOURCES = tuple(sorted(decision.celex for decision in (*ADEQUACY.values(), DPF_ADEQUACY)))
_TRANSFER_SOURCES = (
    _GDPR, "32021D0914", "EDPB-Guidelines-2-2018", _SUPPLEMENTARY_MEASURES, *ADEQUACY_SOURCES,
)

RULE_CITATIONS: dict[str, RuleCitation] = {
    "processing.subject_matter": RuleCitation((_GDPR,)),
    "processing.duration": RuleCitation((_GDPR,)),
    "processing.nature_and_purpose": RuleCitation((_GDPR,)),
    "processing.data_types": RuleCitation((_GDPR,)),
    "processing.data_subjects": RuleCitation((_GDPR,)),
    "art28.process_on_documented_instructions": RuleCitation((_GDPR,)),
    "art28.confidentiality_commitment": RuleCitation((_GDPR,)),
    "art28.security_measures_art32": RuleCitation((_GDPR,)),
    "art28.assist_data_subject_requests": RuleCitation((_GDPR,)),
    "art28.assist_security_breach": RuleCitation((_GDPR,)),
    "art28.delete_or_return_on_termination": RuleCitation((_GDPR,)),
    "art28.audit_and_inspection_rights": RuleCitation((_GDPR,)),
    "subprocessor.authorization": RuleCitation((_GDPR,)),
    "subprocessor.flowdown": RuleCitation((_GDPR,)),
    "breach.processor_notifies": RuleCitation((_GDPR,)),
    TRANSFER_RULE: RuleCitation(_TRANSFER_SOURCES),
    SUBPROCESSOR_TRANSFER_RULE: RuleCitation(_TRANSFER_SOURCES),
    "transfer.impact_assessment": RuleCitation((_GDPR, "62018CJ0311", _SUPPLEMENTARY_MEASURES)),
    "ccpa.service_provider_terms": RuleCitation(("CCPA",)),
}


def catalogue_rule(rule_id: str) -> str:
    """The registry key of an emitted rule id: transfer.us and transfer.epo are transfer.<country>."""
    if rule_id.startswith(SUBPROCESSOR_TRANSFER_PREFIX):
        return SUBPROCESSOR_TRANSFER_RULE
    if rule_id.startswith("transfer.") and rule_id != "transfer.impact_assessment":
        return TRANSFER_RULE
    return rule_id


def rule_citation(rule_id: str) -> RuleCitation:
    """The entry of an emitted rule id. A rule without one raises KeyError: add it to RULE_CITATIONS."""
    return RULE_CITATIONS[catalogue_rule(rule_id)]


def verified_citation(rule_id: str, citation: str) -> VerifiedCitation | None:
    """The recorded check of this exact citation for this rule, or None."""
    return next((record for record in rule_citation(rule_id).verified if record.citation == citation), None)


def citation_fields(rule_id: str, citation: str) -> dict[str, str]:
    """The status of a finding's citation, as the JSON packet and SARIF print it."""
    record = verified_citation(rule_id, citation)
    if record is None:
        return {"citation_status": rule_citation(rule_id).status}
    return {
        "citation_status": VERIFIED,
        "citation_verified_on": record.verified_on,
        "citation_source_url": record.source_url,
    }


def status_sentence() -> str:
    """Where the registry stands today, for the README, docs/readme-details.md and docs/rules.md (tests/test_citations.py)."""
    entries = RULE_CITATIONS.values()
    if all(entry.status == VERIFY and not entry.verified for entry in entries):
        return f"Every rule is at `{VERIFY}` today."
    verified = sum(bool(entry.verified) for entry in entries)
    return f"{verified} of {len(entries)} rules {'has' if verified == 1 else 'have'} a verified citation today."
