"""The fact extractor: what it proposes, what it leaves to the reviewer, and that no check reads a proposal."""

import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dpa_review.contract import CONTRACT
from dpa_review.extract import NEVER_PROPOSED, NEW_SUBPROCESSOR, _all_paths, main, propose, render_markdown
from tests.helpers import ROOT, load, run_cli

TEXT_PATH = ROOT / "data" / "sample_dpa_text.md"
SAMPLE = propose(TEXT_PATH.read_bytes(), TEXT_PATH.name)

INSTRUCTIONS = "art28_clauses.process_on_documented_instructions"
ASSIST_RIGHTS = "art28_clauses.assist_data_subject_requests"
AUDIT = "art28_clauses.audit_and_inspection_rights"
FLOWDOWN = "art28_clauses.subprocessor_flowdown"
AUTHORISATION = "art28_clauses.subprocessor_authorization"
DELETE = "art28_clauses.delete_or_return_on_termination"
BREACH = "breach_notification.processor_notifies_controller"
TIMING = "breach_notification.timing"
TIA = "transfers.transfer_impact_assessment"
CCPA = "ccpa.service_provider_terms"
DESTINATION = "transfers.destinations[]"


def read(text):
    return propose(text.encode("utf-8"), "dpa.txt")


def facts(text):
    return [(fact["path"], fact["value"]) for fact in read(text)["facts"]]


def about(text):
    return [entry["about"] for entry in read(text)["to_check"]]


def run_extract(*args, stdin=None):
    out, err = io.StringIO(), io.StringIO()
    source = mock.patch("sys.stdin", io.TextIOWrapper(io.BytesIO(stdin or b"")))
    with source, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = main([str(arg) for arg in args])
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), err.getvalue()


class SampleText(unittest.TestCase):
    def test_the_facts_proposed_from_the_sample(self):
        self.assertEqual(
            [(fact["path"], fact["source"]["lines"]) for fact in SAMPLE["facts"]],
            [
                ("agreement", [1, 1]),
                ("controller", [5, 6]),
                ("processor", [5, 6]),
                ("roles_defined", [5, 6]),
                ("processing.subject_matter", [11, 11]),
                ("processing.duration", [13, 13]),
                ("processing.nature_and_purpose", [66, 66]),
                ("processing.data_types", [67, 67]),
                ("processing.data_subjects", [68, 68]),
                (INSTRUCTIONS, [17, 18]),
                ("art28_clauses.confidentiality_commitment", [24, 25]),
                ("art28_clauses.security_measures_art32", [27, 28]),
                (AUTHORISATION, [39, 40]),
                (ASSIST_RIGHTS, [30, 30]),
                (DELETE, [59, 60]),
                (AUDIT, [32, 33]),
                (BREACH, [47, 48]),
                (TIMING, [47, 48]),
                (NEW_SUBPROCESSOR, [74, 74]),
                (NEW_SUBPROCESSOR, [75, 75]),
                (NEW_SUBPROCESSOR, [76, 76]),
                (DESTINATION, [52, 53]),
                ("transfers.mechanisms.IN", [52, 53]),
            ],
        )

    def test_the_planted_gaps_are_left_to_the_reviewer(self):
        # Clause 3.2 refuses assistance, clause 4.2 is weaker than Art. 28(4), clause 6.2 is a location.
        self.assertEqual(
            [(entry["about"], entry["lines"]) for entry in SAMPLE["to_check"]],
            [
                ("art28_clauses.assist_security_breach", [35, 35]),
                (FLOWDOWN, [42, 43]),
                ("transfers.destinations", [55, 55]),
            ],
        )
        for path in (FLOWDOWN, "art28_clauses.assist_security_breach", TIA, CCPA):
            self.assertIn(path, SAMPLE["not_found"])

    def test_every_fact_is_only_proposed(self):
        self.assertEqual({fact["status"] for fact in SAMPLE["facts"]}, {"proposed"})
        self.assertEqual(set(SAMPLE["confirm"].values()), {False})

    def test_every_quote_is_verbatim_on_its_lines(self):
        lines = TEXT_PATH.read_text(encoding="utf-8").split("\n")
        spans = [fact["source"] for fact in SAMPLE["facts"]] + SAMPLE["to_check"]
        spans += [span["lead_in"] for span in spans if "lead_in" in span]
        self.assertGreater(len(spans), 25)
        for span in spans:
            with self.subTest(quote=span["quote"]):
                first, last = span["lines"]
                self.assertIn(span["quote"], " ".join(" ".join(lines[first - 1 : last]).split()))

    def test_the_proposal_names_its_text(self):
        content = TEXT_PATH.read_bytes()
        self.assertEqual(
            SAMPLE["text"],
            {
                "file": "sample_dpa_text.md",
                "sha256": hashlib.sha256(content).hexdigest(),
                "lines": len(content.decode("utf-8").splitlines()),
            },
        )

    def test_the_same_text_gives_the_same_proposal(self):
        self.assertEqual(propose(TEXT_PATH.read_bytes(), TEXT_PATH.name), SAMPLE)

    def test_the_sample_names_only_fictional_organisations(self):
        allowed = set(load(ROOT / "tests" / "fictional_organisations.json")["names"])
        names = {fact["value"] for fact in SAMPLE["facts"] if fact["path"] in {"controller", "processor"}}
        names |= {fact["value"]["name"] for fact in SAMPLE["facts"] if fact["path"] == NEW_SUBPROCESSOR}
        self.assertEqual(len(names), 5)
        self.assertLessEqual(names, allowed)


class NoCheckReadsAProposal(unittest.TestCase):
    def test_dpa_review_refuses_a_proposal_even_when_every_fact_is_accepted(self):
        accepted = json.loads(json.dumps(SAMPLE).replace('"proposed"', '"accepted"').replace("false", "true"))
        with tempfile.TemporaryDirectory() as tmp:
            for name, proposal in (("proposed", SAMPLE), ("accepted", accepted)):
                path = Path(tmp) / f"{name}.json"
                path.write_text(json.dumps(proposal), encoding="utf-8")
                with self.subTest(name=name):
                    code, out, err = run_cli("--input", path)
                    self.assertEqual((code, out), (3, ""))
                    self.assertIn("no review state was decided", err)
            with self.subTest(register=True):
                self.assertEqual(run_cli("--input", tmp, "--quiet")[0], 3)

    def test_the_command_runs_no_rule(self):
        with mock.patch("dpa_review.checks.run_all_checks", side_effect=AssertionError), mock.patch(
            "dpa_review.review.run_all_checks", side_effect=AssertionError
        ):
            self.assertEqual(run_extract("--input", TEXT_PATH)[0], 0)


class ContractCoverage(unittest.TestCase):
    def test_every_fact_of_the_contract_is_proposed_or_listed_as_never_proposed(self):
        # A new key must be given a pattern or added to NEVER_PROPOSED, so the page on extraction stays complete.
        expected = set()
        for key, spec in CONTRACT.items():
            if spec.kind == "section":
                expected |= {f"{key}.{name}" for name in spec.fields}
            elif spec.kind == "entries":
                expected |= {f"{key}[].{name}" for name in spec.fields}
            elif key not in {"$schema", "evidence"}:
                expected.add(key)
        entry = {f"{NEW_SUBPROCESSOR}.{name}" for name in ("name", "country", "purpose", "transfer_mechanism")}
        proposed = {path.removesuffix("[]") for path in _all_paths()} - {"subprocessors"} | entry
        self.assertEqual(proposed | set(NEVER_PROPOSED), expected)
        self.assertEqual(proposed & set(NEVER_PROPOSED), set())


class Wording(unittest.TestCase):
    def test_clauses_that_are_proposed(self):
        for text, expected in (
            ("The Vendor shall process Personal Data solely on the Customer's written instructions.", (INSTRUCTIONS, True)),
            ("The Vendor shall not process Personal Data except on the Customer's documented instructions.", (INSTRUCTIONS, True)),
            ("> The Processor shall process personal data only\n> on documented instructions.", (INSTRUCTIONS, True)),
            ("The Processor shall ensure that its\r\nstaff are bound by confidentiality.", ("art28_clauses.confidentiality_commitment", True)),
            ("The Processor takes the measures required by Article 32 GDPR.", ("art28_clauses.security_measures_art32", True)),
            ("The Processor shall assist the Controller with its obligations under Articles 32 to 36 GDPR.", ("art28_clauses.assist_security_breach", True)),
            ("The Processor shall:\n- assist the Controller with requests from data subjects;", (ASSIST_RIGHTS, True)),
            ("On termination the Processor shall return all personal data.", (DELETE, True)),
            ("The Controller may audit the Processor once a year.", (AUDIT, True)),
            ("The Processor shall impose the same data protection obligations on every Sub-processor.", (FLOWDOWN, True)),
            ("The Processor shall not engage any Sub-processor without imposing on it the same obligations.", (FLOWDOWN, True)),
            ("Where the Processor engages a sub-processor (on behalf of the Controller), it shall impose the same obligations on it.", (FLOWDOWN, True)),
            ("The Processor shall not engage a sub-processor without the prior specific written authorisation of the Controller.", (AUTHORISATION, "specific")),
            ("The Processor has the Controller's general authorization to engage sub processors.", (AUTHORISATION, "general")),
            ("The Processor shall inform the Customer of any security incident.", (BREACH, True)),
            ("Personal data breaches will be notified to the Controller.", (BREACH, True)),
            ("The Controller shall be informed of any personal data breach.", (BREACH, True)),
            ("The Controller shall notify the supervisory authority of a personal data breach.", ("breach_notification.controller_notifies_authority_art33", True)),
            ("A transfer impact assessment has been carried out.", (TIA, True)),
            ("Vendor shall not sell Personal Information, or retain it for another purpose.", (CCPA, True)),
            ("Customer acts as controller and Vendor as processor.", ("roles_defined", True)),
        ):
            with self.subTest(text=text):
                self.assertEqual(facts(text), [expected])

    def test_clauses_that_are_only_listed_to_check(self):
        for text, path in (
            # Negative wording
            ("The Processor shall not be required to assist the Controller with requests from data subjects.", ASSIST_RIGHTS),
            ("The Processor is not obliged to notify the Controller of a personal data breach.", BREACH),
            ("The Processor is not obliged to:\n(a) allow audits by the Controller.", AUDIT),
            ("The Processor shall not delete personal data after termination.", DELETE),
            ("The Processor shall notify the Controller of a breach, but not where it is minor.", BREACH),
            ("The Controller does not grant a general authorisation for sub-processors.", AUTHORISATION),
            # An option, not a duty
            ("The Processor may notify the Controller of a personal data breach.", BREACH),
            ("Vendor may sell and retain Personal Information.", CCPA),
            # Close to the fact, in other words
            ("The Processor shall impose substantially similar obligations on its Sub-processors.", FLOWDOWN),
            ("The Processor shall follow the Controller's instructions when processing data.", INSTRUCTIONS),
            ("The Processor may engage sub-processors with the prior written consent of the Controller.", AUTHORISATION),
            ("The Processor engages others only with specific or general authorisation for sub-processors.", AUTHORISATION),
            ("The Processor shall carry out a transfer impact assessment on request.", TIA),
        ):
            with self.subTest(text=text):
                self.assertEqual(facts(text), [])
                self.assertEqual(about(text), [path])

    def test_a_clause_on_another_party_is_no_fact_about_the_processor(self):
        self.assertEqual(facts("The Controller shall notify the Processor of any personal data breach."), [])
        self.assertEqual(facts("The Controller shall delete the data at the end of the services."), [])

    def test_text_that_is_not_part_of_the_agreement(self):
        clause = "The Processor shall notify the Controller of any personal data breach."
        self.assertEqual(facts(f"<!-- {clause} -->\nNothing."), [])
        self.assertEqual(facts(f"~~{clause}~~ Nothing."), [])
        # Markup inside a clause does not hide it, and an open comment hides nothing.
        self.assertEqual(facts(f"<!-- {clause.replace('notify', '**notify**')}"), [(BREACH, True)])

    def test_a_clause_that_is_also_refused_elsewhere_says_so(self):
        text = "The Processor shall allow audits by the Controller.\n\nThe Processor shall not allow audits on site."
        proposal = read(text)
        self.assertEqual(proposal["facts"][0]["note"], "Compare line 3, listed under to_check.")
        self.assertEqual([entry["lines"] for entry in proposal["to_check"]], [[3, 3]])

    def test_further_matches_are_named(self):
        text = "The Processor shall allow audits.\n\nThe Processor permits inspections.\n\nIt submits to\naudits."
        self.assertEqual(read(text)["facts"][0]["note"], "Also matched: lines 3, 5-6.")

    def test_text_in_another_language_gives_no_fact(self):
        text = "Der Auftragsverarbeiter verarbeitet Daten nur auf dokumentierte Weisung des Verantwortlichen."
        self.assertEqual(facts(text), [])
        self.assertIn("The patterns read English text only.", render_markdown(read(text)))


class BreachTiming(unittest.TestCase):
    def timing(self, text):
        return [value for path, value in facts(text) if path == TIMING]

    def test_the_wording_is_kept(self):
        clause = "The Processor shall notify the Controller of a personal data breach"
        for ending, value in (
            ("without undue delay", "without undue delay"),
            ("with undue delay", "with undue delay"),  # the rule, not the extractor, judges the wording
            ("no later than three (3) business days after discovery", "no later than three (3) business days"),
            ("Without Undue Delay after becoming aware and in any event within 48 hours", "Without Undue Delay after becoming aware and in any event within 48 hours"),
        ):
            with self.subTest(ending=ending):
                self.assertEqual(self.timing(f"{clause} {ending}."), [value])

    def test_a_time_in_the_next_sentence_of_the_section(self):
        text = "5. Breaches\nThe Processor shall notify the Controller of any personal data breach.\nThe notification shall be made within 24 hours."
        self.assertEqual(self.timing(text), ["within 24 hours"])
        self.assertEqual(self.timing(text.replace("shall be", "need not be")), [])

    def test_two_different_times_are_two_proposals(self):
        clause = "The Processor shall notify the Controller of any personal data breach within {} hours."
        self.assertEqual(self.timing(clause.format(24) + "\n\n" + clause.format(72)), ["within 24 hours", "within 72 hours"])


class ProcessingDetails(unittest.TestCase):
    def test_labels_lists_and_plain_headings(self):
        text = (
            "ANNEX 1\n\nSubject matter: hosting of a support platform.\nDuration of the processing: 12 months\n"
            "Nature and purpose - storage of enquiries\n\nTypes of personal data:\n- names (first, last);\n- usage logs; and\n"
            "- billing data.\n\nCategories of data subjects\n\n1. Customers\n2. Staff\n"
        )
        self.assertEqual(
            facts(text),
            [
                ("processing.subject_matter", "hosting of a support platform"),
                ("processing.duration", "12 months"),
                ("processing.nature_and_purpose", "storage of enquiries"),
                ("processing.data_types", ["names (first, last)", "usage logs", "billing data"]),
                ("processing.data_subjects", ["Customers", "Staff"]),
            ],
        )

    def test_a_sentence_below_a_heading(self):
        text = "# DPA\n\n## Duration\n\nTwelve months from signature.\n\n## Data subjects\n\nCustomers and staff."
        self.assertEqual(
            facts(text)[1:],
            [("processing.duration", "Twelve months from signature"), ("processing.data_subjects", ["Customers", "staff"])],
        )

    def test_a_clause_below_a_heading_is_no_entry_of_the_list(self):
        text = "# DPA\n\n## 2. Types of personal data\n\n2.1 The Processor shall protect the data.\n\n2.2 It may keep copies."
        self.assertEqual(facts(text), [("agreement", "DPA")])

    def test_a_value_that_states_nothing(self):
        for value in ("[to be completed]", "____", "TBD", "no", "see Annex 1", "as set out in the order form", ""):
            with self.subTest(value=value):
                text = f"Duration of the processing: {value}"
                self.assertEqual(facts(text), [])
                self.assertEqual(about(text), ["processing.duration"])

    def test_nature_and_purpose_stated_apart(self):
        text = "Nature of the processing: storage\nPurpose of the processing: support"
        self.assertEqual(facts(text), [])
        self.assertEqual(about(text), ["processing.nature_and_purpose"] * 2)

    def test_the_parties(self):
        text = (
            "This agreement is between:\n\n(1) Example Controller GmbH (synthetic), registered in Germany (the \u201cCustomer\u201d); and\n\n"
            "(2) Example Processor SE (synthetic) (\u201cVendor\u201d)."
        )
        parties = [("controller", "Example Controller GmbH (synthetic)"), ("processor", "Example Processor SE (synthetic)")]
        self.assertEqual([fact for fact in facts(text) if fact[0] in {"controller", "processor"}], parties)
        self.assertEqual(facts("Controller: Example Controller GmbH (synthetic)\nProcessor: Example Processor SE (synthetic)"), parties)


class Subprocessors(unittest.TestCase):
    def entries(self, text):
        return [value for path, value in facts(text) if path == NEW_SUBPROCESSOR]

    def test_a_table(self):
        proposal = read(
            "## Sub-processors\n| Name | Country | Transfer mechanism |\n|---|---|---|\n"
            "| Example Support Ltd | UK | Adequacy decision |\n| Example Hosting GmbH | Germany | n/a |\n"
            "| Example Support AG | DE, CH | none |\n| Example Support Inc | EU | SCCs or DPF |\n"
            "| Example Ledger Pvt Ltd | India | to be agreed |\n| [name] | US | none |\n"
        )
        self.assertEqual(
            [(fact["value"], fact.get("note")) for fact in proposal["facts"]],
            [
                ({"name": "Example Support Ltd", "country": "GB", "transfer_mechanism": "adequacy"}, None),
                ({"name": "Example Hosting GmbH", "country": "DE"}, None),
                (
                    {"name": "Example Support AG", "country": None, "transfer_mechanism": "none"},
                    "More than one country is named (DE, CH): add one entry per country.",
                ),
                (
                    {"name": "Example Support Inc", "country": None},
                    "No country the tool knows is named: add the code before accepting. "
                    "The transfer mechanism is not clear (sccs, dpf): add transfer_mechanism.",
                ),
                (
                    {"name": "Example Ledger Pvt Ltd", "country": "IN"},
                    "The transfer mechanism was not recognised: add transfer_mechanism if the DPA names one.",
                ),
            ],
        )
        self.assertEqual([entry["reason"] for entry in proposal["to_check"]], ["a row without a name"])

    def test_a_list(self):
        text = (
            "ANNEX 2 APPROVED SUB-PROCESSORS\n\n- Example Hosting GmbH, Germany: hosting\n"
            "- Example Support Inc (US)\n- Example Ledger Pvt Ltd\n- The list is current.\n"
        )
        self.assertEqual(
            self.entries(text),
            [{"name": "Example Hosting GmbH", "country": "DE", "purpose": "hosting"}, {"name": "Example Support Inc", "country": "US"}],
        )
        self.assertEqual(read(text)["to_check"][0]["quote"], "Example Ledger Pvt Ltd")

    def test_a_country_that_was_not_read_as_an_entry_is_listed(self):
        for text in (
            "The Processor uses Example Hosting GmbH in Germany as a sub-processor.",
            "| Name | Country |\n|---|---|\n| Example Support Ltd | UK |".replace("UK", "United Kingdom"),
            "## Sub-processors\n| Reference | Country |\n|---|---|\n| 17 | Germany |",
        ):
            with self.subTest(text=text):
                self.assertEqual(self.entries(text), [])
                self.assertEqual(about(text), ["subprocessors"])


class Transfers(unittest.TestCase):
    def test_destinations_and_mechanisms(self):
        for text, expected in (
            (
                "The Processor transfers personal data to the United States and Japan under the Standard Contractual Clauses.",
                [(DESTINATION, "US"), (DESTINATION, "JP"), ("transfers.mechanisms.US", "sccs"), ("transfers.mechanisms.JP", "sccs")],
            ),
            (
                "Personal data is transferred to India under binding corporate rules.",
                [(DESTINATION, "IN"), ("transfers.mechanisms.IN", "bcr")],
            ),
            # Two mechanisms for one country are two proposals, of which one can be accepted.
            (
                "Personal data is transferred to the US under the Data Privacy Framework or, failing that, the SCCs.",
                [(DESTINATION, "US"), ("transfers.mechanisms.US", "sccs"), ("transfers.mechanisms.US", "dpf")],
            ),
            (
                "## Transfers\n| Country | Safeguard |\n|---|---|\n| India | SCCs |",
                [(DESTINATION, "IN"), ("transfers.mechanisms.IN", "sccs")],
            ),
        ):
            with self.subTest(text=text):
                self.assertEqual(facts(text), expected)

    def test_which_mechanism_belongs_to_which_country_is_not_guessed(self):
        text = "Personal data is transferred to India on the SCCs and to Japan on the adequacy decision."
        self.assertEqual(facts(text), [(DESTINATION, "IN"), (DESTINATION, "JP")])
        self.assertEqual(about(text), ["transfers.mechanisms"])

    def test_passages_that_need_a_decision(self):
        for text in (
            "The Processor shall not transfer personal data to the United States.",
            "The Processor may transfer personal data to Sub-processors in the United States.",
            "The Controller transfers personal data to its office in India.",
            "Support staff in India can access personal data remotely.",
            "Personal data may be transferred to a third country.",
            "The transfer of personal data is governed by the SCCs under the laws of Ireland.",
        ):
            with self.subTest(text=text):
                self.assertEqual(facts(text), [])
                self.assertEqual(about(text), ["transfers.destinations"])


class Structure(unittest.TestCase):
    def clauses(self, text):
        return [fact["source"].get("clause") for fact in read(text)["facts"] if fact["path"] == AUDIT]

    def test_the_clause_number(self):
        for text, clause in (
            ("## 5. Audits\n\nThe Processor shall allow audits.", "5"),
            ("## 5. Audits\n\n5.2 The Processor shall allow audits.", "5.2"),
            ("## 5. Audits\n\n5.2 The Processor shall:\n(a) keep records;\n(b) allow audits.", "5.2(b)"),
            ("## \u00a7 5 Audits\n\n(2) The Processor shall allow audits.", "\u00a7 5(2)"),
            ("5. Audits\nThe Processor shall allow audits.", "5"),
            ("Article 5 Audits\n\nThe Processor shall allow audits.", "Article 5"),
            ("# Annex 3\n\n## Audits\n\nThe Processor shall allow audits.", "Annex 3"),
            ("The Processor shall allow audits.", None),
        ):
            with self.subTest(text=text):
                self.assertEqual(self.clauses(text), [clause])

    def test_the_line_that_opens_a_list_is_kept_with_the_item(self):
        source = read("2.1 The Processor shall:\n\n(a) keep records;\n\n(b) allow audits.")["facts"][0]["source"]
        self.assertEqual(
            source,
            {
                "clause": "2.1(b)", "lines": [5, 5], "quote": "allow audits.",
                "lead_in": {"lines": [1, 1], "quote": "The Processor shall:"},
            },
        )

    def test_a_new_clause_ends_the_list_of_the_one_before(self):
        text = "2.1 The Processor is not obliged to:\n(a) keep records.\n2.2 The Processor shall allow audits."
        self.assertEqual(self.clauses(text), ["2.2"])

    def test_inline_lists_and_abbreviations(self):
        text = "The Processor shall (a) act under Art. 28 GDPR; (b) allow audits. Nothing else. See No. 5."
        self.assertEqual(read(text)["facts"][0]["source"]["quote"], "(b) allow audits.")


class CommandLine(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_the_files_and_what_is_printed(self):
        code, out, err = run_extract("--input", TEXT_PATH, "--out", self.root / "review")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, (self.root / "review" / "fact-proposal.md").read_text(encoding="utf-8"))
        self.assertEqual(load(self.root / "review" / "fact-proposal.json"), SAMPLE)
        self.assertIn("**Not reviewed: 23 facts proposed. No check has read them.**", out)
        self.assertEqual(json.loads(run_extract("--input", TEXT_PATH, "--format", "json")[1]), SAMPLE)

    def test_a_review_is_never_overwritten(self):
        self.assertEqual(run_extract("--input", TEXT_PATH, "--out", self.root, "--quiet"), (0, "", ""))
        reviewed = self.root / "fact-proposal.json"
        reviewed.write_text("reviewed", encoding="utf-8")
        code, out, err = run_extract("--input", TEXT_PATH, "--out", self.root)
        self.assertEqual((code, out), (3, ""))
        self.assertIn("may record a review", err)
        self.assertEqual(reviewed.read_text(encoding="utf-8"), "reviewed")

    def test_standard_input(self):
        code, out, _ = run_extract("--input", "-", "--format", "json", stdin=b"The Processor shall allow audits.")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["text"]["file"], "standard input")

    def test_what_cannot_be_read_exits_3(self):
        for name, content in (("latin-1", b"\xe4\xff"), ("binary", b"PK\x00\x03"), ("empty", b" \n")):
            path = self.root / name
            path.write_bytes(content)
            with self.subTest(name=name):
                code, out, err = run_extract("--input", path)
                self.assertEqual((code, out), (3, ""))
                self.assertTrue(err.startswith("error: "), err)
        self.assertEqual(run_extract("--input", self.root / "missing.md")[0], 3)

    def test_usage_errors_and_failures_exit_3(self):
        self.assertEqual(run_extract()[0], 3)
        self.assertEqual(run_extract("--input", TEXT_PATH, "--quiet")[0], 3)
        blocked = self.root / "file"
        blocked.write_text("", encoding="utf-8")
        self.assertIn("cannot write", run_extract("--input", TEXT_PATH, "--out", blocked)[2])
        with mock.patch("dpa_review.extract.propose", side_effect=RuntimeError("boom")):
            code, _, err = run_extract("--input", TEXT_PATH)
        self.assertEqual(code, 3)
        self.assertIn("no proposal was written", err)


if __name__ == "__main__":
    unittest.main()
