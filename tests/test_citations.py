"""The citation status of each rule: how far its citation has been checked against the primary source.

Every rule starts at VERIFY, and only the repository owner records a check. A record holds the exact
citation text, the date and the source URL, so a citation that changes later, or the citation of another
transfer basis, falls back to VERIFY. The status changes no finding, review state or exit code."""

import importlib.util
import json
import unittest
from dataclasses import replace
from unittest import mock

from dpa_review.checks import ADEQUACY, DPF_ADEQUACY, run_all_checks
from dpa_review.citations import (
    RULE_CITATIONS,
    VERIFIED,
    VERIFY,
    VERIFY_PINPOINT,
    RuleCitation,
    VerifiedCitation,
    catalogue_rule,
    citation_fields,
    rule_citation,
    status_sentence,
)
from dpa_review.review import build_packet, render_markdown
from tests.helpers import FIXTURES, ROOT, SAMPLE_PATH, load, run_cli

_spec = importlib.util.spec_from_file_location("generate_for_citations", ROOT / "scripts" / "generate.py")
generate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(generate)

MANIFEST = load(ROOT / "sources" / "manifest.json")
URLS = {item["celex"]: item["requested_url"] for item in MANIFEST["sources"]}
URLS.update({item["id"]: item["url"] for item in MANIFEST["texts_consulted"]})
SAMPLE = load(SAMPLE_PATH)
FLOWDOWN = VerifiedCitation("GDPR Art. 28(4)", "2027-01-05", "https://example.org/gdpr")


def all_inputs():
    """Every accepted fixture, the sample, and the inputs of the adequacy cases."""
    yield SAMPLE
    for name, case in load(FIXTURES / "expected.json").items():
        if case["exit_code"] != 3:
            yield load(FIXTURES / name)
    for case in load(ROOT / "tests" / "adequacy_cases.json")["cases"]:
        yield case["input"]


def with_record(rule, record):
    """The registry with this record and nothing else recorded, whatever the owner has recorded by now."""
    registry = {key: RuleCitation(entry.sources) for key, entry in RULE_CITATIONS.items()}
    registry[rule] = replace(registry[rule], verified=(record,))
    return mock.patch.dict(RULE_CITATIONS, registry)


class Registry(unittest.TestCase):
    def test_every_emitted_rule_resolves_to_an_entry(self):
        for dpa in all_inputs():
            for finding in run_all_checks(dpa):
                with self.subTest(rule=finding.rule_id):
                    self.assertIn(catalogue_rule(finding.rule_id), RULE_CITATIONS)

    def test_the_registry_and_the_rule_catalogue_list_the_same_rules(self):
        catalogue = {
            catalogue_rule(finding.rule_id) for finding in run_all_checks(generate._probe(True))
        }
        self.assertEqual(set(RULE_CITATIONS), catalogue)
        self.assertEqual(len(RULE_CITATIONS), 19)

    def test_an_unregistered_rule_is_refused(self):
        with self.assertRaises(KeyError):
            rule_citation("art28.unknown")

    def test_a_sub_processor_cannot_be_named_into_another_entry(self):
        self.assertEqual(catalogue_rule("transfer.subprocessor.impact_assessment"), "transfer.subprocessor.<name>")
        self.assertEqual(catalogue_rule("transfer.impact_assessment"), "transfer.impact_assessment")
        self.assertEqual(catalogue_rule("transfer.epo"), "transfer.<country>")

    def test_every_source_is_in_the_manifest(self):
        for rule, entry in RULE_CITATIONS.items():
            with self.subTest(rule=rule):
                self.assertTrue(entry.sources)
                self.assertEqual([key for key in entry.sources if key not in URLS], [])

    def test_every_text_a_citation_names_is_among_the_sources(self):
        texts = {
            "GDPR Art.": "32016R0679",
            "(EU) 2021/914": "32021D0914",
            "C-311/18": "62018CJ0311",
            "EDPB Guidelines 2/2018": "EDPB-Guidelines-2-2018",
            "EDPB Recommendations 01/2020": "EDPB-Recommendations-01-2020",
            "Cal. Civ. Code": "CCPA",
        }
        decisions = {decision.act: decision.celex for decision in (*ADEQUACY.values(), DPF_ADEQUACY)}
        seen = set()
        for dpa in all_inputs():
            for finding in run_all_checks(dpa):
                sources = rule_citation(finding.rule_id).sources
                for name, key in {**texts, **decisions}.items():
                    if name in finding.citation:
                        seen.add(key)
                        with self.subTest(rule=finding.rule_id, cites=name):
                            self.assertIn(key, sources)
        self.assertLessEqual(set(texts.values()), seen)

    def test_a_recorded_check_names_a_manifest_url_and_a_current_citation(self):
        # Empty until the owner records a check; it then holds every record to a listed source.
        current = {finding.rule_id: finding.citation for finding in run_all_checks(generate._probe(True))}
        for rule, entry in RULE_CITATIONS.items():
            for record in entry.verified:
                with self.subTest(rule=rule, citation=record.citation):
                    self.assertIn(record.source_url, {URLS[key] for key in entry.sources})
                    if rule in current and "<" not in rule:
                        self.assertEqual(record.citation, current[rule])


class Records(unittest.TestCase):
    def test_a_verified_citation_needs_its_text_a_date_and_a_url(self):
        good = {"citation": "GDPR Art. 28(4)", "verified_on": "2027-01-05", "source_url": "https://example.org/gdpr"}
        VerifiedCitation(**good)
        bad = [
            ("citation", ""),
            ("verified_on", ""),
            ("verified_on", None),
            # Python 3.11 and later read these as dates and Python 3.10 does not; all versions refuse them.
            ("verified_on", "20270105"),
            ("verified_on", "2027-W01-2"),
            ("verified_on", "2027-1-5"),
            ("verified_on", "2027-02-30"),
            ("source_url", ""),
            ("source_url", "http://example.org/gdpr"),
        ]
        for name, value in bad:
            with self.subTest(field=name, value=value), self.assertRaises(ValueError):
                VerifiedCitation(**{**good, name: value})

    def test_an_entry_cannot_state_verified_without_a_record(self):
        for status in (VERIFIED, "", "verified"):
            with self.subTest(status=status), self.assertRaises(ValueError):
                RuleCitation(("32016R0679",), status=status)
        self.assertEqual(RuleCitation(("32016R0679",), status=VERIFY_PINPOINT).status, VERIFY_PINPOINT)

    def test_a_record_applies_to_the_exact_citation_only(self):
        with with_record("subprocessor.flowdown", FLOWDOWN):
            self.assertEqual(
                citation_fields("subprocessor.flowdown", "GDPR Art. 28(4)"),
                {
                    "citation_status": VERIFIED,
                    "citation_verified_on": "2027-01-05",
                    "citation_source_url": "https://example.org/gdpr",
                },
            )
            self.assertEqual(
                citation_fields("subprocessor.flowdown", "GDPR Art. 28(4), first sentence"), {"citation_status": VERIFY}
            )

    def test_a_record_for_one_transfer_basis_leaves_the_others_at_verify(self):
        record = replace(FLOWDOWN, citation="GDPR Art. 44, 46(2)(b), 47")
        with with_record("transfer.<country>", record):
            self.assertEqual(citation_fields("transfer.in", record.citation)["citation_status"], VERIFIED)
            self.assertEqual(citation_fields("transfer.us", "GDPR Art. 44-46"), {"citation_status": VERIFY})
            # A sub-processor's finding has an entry of its own.
            self.assertEqual(
                citation_fields("transfer.subprocessor.example", record.citation), {"citation_status": VERIFY}
            )


class Outputs(unittest.TestCase):
    def test_every_finding_in_the_json_packet_has_a_status(self):
        for dpa in (SAMPLE, load(FIXTURES / "15-other-art46-safeguards.json")):
            for finding in build_packet(dpa).to_dict()["findings"]:
                with self.subTest(rule=finding["rule_id"]):
                    entry = RULE_CITATIONS[catalogue_rule(finding["rule_id"])]
                    if not entry.verified:
                        self.assertEqual(finding["citation_status"], entry.status)
                        self.assertNotIn("citation_verified_on", finding)
                        self.assertNotIn("citation_source_url", finding)

    def test_a_verified_citation_shows_its_date_and_url_in_the_packet(self):
        plain = build_packet(SAMPLE)
        with with_record("subprocessor.flowdown", FLOWDOWN):
            packet = build_packet(SAMPLE)
            findings = {item["rule_id"]: item for item in packet.to_dict()["findings"]}
            markdown = render_markdown(packet)
        self.assertEqual(findings["subprocessor.flowdown"]["citation_status"], VERIFIED)
        self.assertEqual(findings["subprocessor.flowdown"]["citation_verified_on"], "2027-01-05")
        self.assertEqual(findings["subprocessor.flowdown"]["citation_source_url"], "https://example.org/gdpr")
        self.assertIn("| GDPR Art. 28(4) (verified 2027-01-05, [source](https://example.org/gdpr)) |", markdown)
        self.assertIn("1 of 21 citations are marked `VERIFIED`", markdown)
        # The status is about the citation: it decides nothing.
        self.assertEqual((packet.review_state, packet.summary), (plain.review_state, plain.summary))

    def test_the_markdown_packet_counts_the_verified_citations(self):
        packet = build_packet(SAMPLE)
        verified = sum(item["citation_status"] == VERIFIED for item in packet.to_dict()["findings"])
        self.assertIn(f"{verified} of 21 citations are marked `VERIFIED`", render_markdown(packet))

    def test_sarif_rules_and_results_carry_the_status(self):
        (run,) = json.loads(run_cli("--input", SAMPLE_PATH, "--format", "sarif")[1])["runs"]
        for rule in run["tool"]["driver"]["rules"]:
            with self.subTest(rule=rule["id"]):
                expected = citation_fields(rule["id"], rule["properties"]["citation"])
                self.assertEqual(rule["properties"], {"citation": rule["properties"]["citation"], **expected})
        with with_record("subprocessor.flowdown", FLOWDOWN):
            (run,) = json.loads(run_cli("--input", SAMPLE_PATH, "--format", "sarif")[1])["runs"]
        rule = next(rule for rule in run["tool"]["driver"]["rules"] if rule["id"] == "subprocessor.flowdown")
        result = next(item for item in run["results"] if item["ruleId"] == "subprocessor.flowdown")
        for properties in (rule["properties"], result["properties"]):
            self.assertEqual(properties["citation_status"], VERIFIED)
            self.assertEqual(properties["citation_verified_on"], "2027-01-05")
            self.assertEqual(properties["citation_source_url"], "https://example.org/gdpr")


class Documentation(unittest.TestCase):
    def catalogue_rows(self, text):
        table = text.split("| Rule | Finding |", 1)[1].split("\n\n", 1)[0]
        return {row.split(" | ")[0].strip("| `"): row.split(" | ")[3] for row in table.splitlines()[2:]}

    def test_the_rule_catalogue_has_a_status_column(self):
        rows = self.catalogue_rows((ROOT / "docs" / "rules.md").read_text(encoding="utf-8"))
        self.assertEqual({key.replace("&lt;", "<").replace("&gt;", ">") for key in rows}, set(RULE_CITATIONS))
        for rule, cell in rows.items():
            with self.subTest(rule=rule):
                self.assertRegex(cell, r"^`(VERIFY|VERIFY_PINPOINT|VERIFIED)`")

    def test_the_catalogue_prints_the_date_and_url_of_a_recorded_check(self):
        with with_record("subprocessor.flowdown", FLOWDOWN):
            text = generate.rules()
        self.assertEqual(
            self.catalogue_rows(text)["subprocessor.flowdown"],
            "`VERIFIED` on 2027-01-05 ([source](https://example.org/gdpr))",
        )
        self.assertIn("1 of 19 rules has a verified citation today.", text)

    def test_the_catalogue_lists_the_verified_citations_of_a_transfer_rule(self):
        record = replace(FLOWDOWN, citation="GDPR Art. 44, 46(2)(b), 47")
        with with_record("transfer.<country>", record):
            text = generate.rules()
        self.assertEqual(
            self.catalogue_rows(text)["transfer.<country>"], "`VERIFY`, except 1 citation (see [Citation status](#citation-status))"
        )
        self.assertIn(
            "| `transfer.<country>` | GDPR Art. 44, 46(2)(b), 47 | 2027-01-05 | [source](https://example.org/gdpr) |", text
        )

    def test_the_readme_and_the_catalogue_state_the_current_status(self):
        for path in ("README.md", "docs/readme-details.md", "docs/rules.md"):
            with self.subTest(path=path):
                text = (ROOT / path).read_text(encoding="utf-8")
                self.assertTrue(status_sentence() in text, f"{path} must say: {status_sentence()}")

    def test_the_status_sentence_follows_the_registry(self):
        with mock.patch.dict(RULE_CITATIONS, {key: RuleCitation(entry.sources) for key, entry in RULE_CITATIONS.items()}):
            self.assertEqual(status_sentence(), "Every rule is at `VERIFY` today.")
            with with_record("subprocessor.flowdown", FLOWDOWN):
                self.assertEqual(status_sentence(), "1 of 19 rules has a verified citation today.")
            pinpoint = {"subprocessor.flowdown": RuleCitation(("32016R0679",), status=VERIFY_PINPOINT)}
            with mock.patch.dict(RULE_CITATIONS, pinpoint):
                self.assertEqual(status_sentence(), "0 of 19 rules have a verified citation today.")


if __name__ == "__main__":
    unittest.main()
