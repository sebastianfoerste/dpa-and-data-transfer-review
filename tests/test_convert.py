"""The converter: only a finished review becomes a DPA description, and only a valid one."""

import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dpa_review.contract import violations
from dpa_review.convert import ProposalError, convert, main
from dpa_review.extract import SCHEMA, propose
from tests.helpers import ROOT, load, run_cli

TEXT_PATH = ROOT / "data" / "sample_dpa_text.md"
SAMPLE = propose(TEXT_PATH.read_bytes(), TEXT_PATH.name)


def reviewed(proposal=SAMPLE, status="accepted"):
    """The proposal with one decision on every fact and both lists confirmed."""
    result = copy.deepcopy(proposal)
    result["confirm"] = dict.fromkeys(result["confirm"], True)
    for fact in result["facts"]:
        fact["status"] = status
    return result


def accept(*facts):
    """A reviewed proposal that holds only these (path, value) pairs."""
    result = reviewed()
    result["facts"] = [{"status": "accepted", "path": path, "value": value} for path, value in facts]
    return result


def problems(proposal):
    try:
        convert(proposal)
    except ProposalError as exc:
        return [message for _, message in exc.problems]
    return []


def run_convert(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = main([str(arg) for arg in args])
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), err.getvalue()


class UnfinishedReviews(unittest.TestCase):
    def test_a_fresh_proposal_is_refused(self):
        found = problems(SAMPLE)
        self.assertEqual(len(found), len(SAMPLE["facts"]) + 2)
        self.assertIn("fact 1 (agreement) is still 'proposed': accept or reject it", found)

    def test_one_undecided_fact_is_enough(self):
        for index, fact in enumerate(SAMPLE["facts"]):
            proposal = reviewed()
            proposal["facts"][index]["status"] = "proposed"
            with self.subTest(path=fact["path"]):
                self.assertEqual(problems(proposal), [f"fact {index + 1} ({fact['path']}) is still 'proposed': accept or reject it"])

    def test_both_lists_must_be_confirmed(self):
        for key in SAMPLE["confirm"]:
            for value in (False, None, "true", 1):
                proposal = reviewed()
                proposal["confirm"][key] = value
                with self.subTest(key=key, value=value):
                    self.assertEqual(len(problems(proposal)), 1)
                    self.assertIn(f"confirm.{key} is not true", problems(proposal)[0])
        proposal = reviewed()
        del proposal["confirm"]
        self.assertEqual(len(problems(proposal)), 2)

    def test_a_status_must_be_one_of_the_three(self):
        for status in ("Accepted", "ok", "", None, True):
            proposal = reviewed()
            proposal["facts"][0]["status"] = status
            with self.subTest(status=status):
                self.assertIn("status must be one of proposed, accepted, rejected", problems(proposal)[0])

    def test_two_accepted_values_for_one_fact(self):
        path = "breach_notification.timing"
        proposal = accept((path, "within 24 hours"), (path, "within 72 hours"))
        self.assertEqual(problems(proposal), [f"fact 2 ({path}) repeats fact 1: accept one of them and reject the other"])
        proposal["facts"][0]["status"] = "rejected"
        self.assertEqual(convert(proposal)["breach_notification"], {"timing": "within 72 hours"})


class Descriptions(unittest.TestCase):
    def test_the_sample(self):
        dpa = convert(reviewed())
        self.assertEqual(violations(dpa), [])
        self.assertEqual(
            list(dpa),
            ["agreement", "controller", "processor", "roles_defined", "processing", "art28_clauses", "breach_notification", "subprocessors", "transfers", "evidence"],
        )
        self.assertEqual([entry["country"] for entry in dpa["subprocessors"]], ["DE", "US", "IN"])
        self.assertEqual(dpa["transfers"], {"destinations": ["IN"], "mechanisms": {"IN": "sccs"}})
        self.assertEqual(len(dpa["evidence"]), len(SAMPLE["facts"]))
        self.assertEqual(
            dpa["evidence"]["art28_clauses.audit_and_inspection_rights"],
            {
                "clause": "3.1(d), lines 32-33",
                "quote": "The Processor shall: [\u2026] allow for and contribute to audits and inspections conducted by the "
                "Controller or an auditor it mandates.",
            },
        )
        self.assertEqual(dpa["evidence"]["subprocessors[2]"]["clause"], "Annex 2, line 76")

    def test_a_rejected_fact_is_left_out_and_later_entries_move_up(self):
        proposal = reviewed()
        (first, second, third) = [fact for fact in proposal["facts"] if fact["path"] == "subprocessors[]"]
        first["status"] = "rejected"
        dpa = convert(proposal)
        self.assertEqual(dpa["subprocessors"], [second["value"], third["value"]])
        self.assertIn("line 75", dpa["evidence"]["subprocessors[0]"]["clause"])
        self.assertNotIn("subprocessors[2]", dpa["evidence"])

    def test_no_accepted_fact_gives_the_smallest_valid_input(self):
        dpa = convert(reviewed(status="rejected"))
        self.assertEqual(
            dpa,
            {"processing": {}, "art28_clauses": {}, "breach_notification": {}, "subprocessors": [], "transfers": {"destinations": []}},
        )

    def test_facts_added_by_hand(self):
        dpa = convert(
            accept(
                ("transfers.dpf_certified.US", True),
                ("transfers.destinations[]", "US"),
                ("transfers.mechanisms.US", "dpf"),
                ("review_date", "2026-12-25"),
                ("processing.includes_hr_data", False),
                ("ccpa.service_provider_terms", True),
            )
        )
        self.assertEqual(dpa["transfers"], {"destinations": ["US"], "mechanisms": {"US": "dpf"}, "dpf_certified": {"US": True}})
        self.assertEqual((dpa["review_date"], dpa["ccpa"]), ("2026-12-25", {"service_provider_terms": True}))
        self.assertNotIn("evidence", dpa)

    def test_a_source_may_be_partial(self):
        for source, expected in (
            ({"clause": "\u00a7 7"}, {"clause": "\u00a7 7"}),
            ({"quote": "The same obligations apply."}, {"quote": "The same obligations apply."}),
            ({"lines": [4, 4]}, {"clause": "line 4"}),
            ({}, None),
            (None, None),
        ):
            proposal = accept(("art28_clauses.subprocessor_flowdown", True))
            proposal["facts"][0]["source"] = source
            with self.subTest(source=source):
                self.assertEqual(convert(proposal).get("evidence", {}).get("art28_clauses.subprocessor_flowdown"), expected)


class RefusedDescriptions(unittest.TestCase):
    def test_paths_that_name_no_single_fact(self):
        for path, reason in (
            ("art28_clauses.flowdown", "names no fact"),
            ("art28_clauses", "names no fact"),
            ("agreement.name", "names no fact"),
            ("processing.data_types[0]", "names no fact"),
            ("evidence.agreement", "names no fact"),
            ("$schema", "names no fact"),
            ("transfer.destinations[]", "names no fact"),
            ("", "names no fact"),
            (None, "names no fact"),
            (["agreement"], "names no fact"),
            ("subprocessors", 'must be "subprocessors[]"'),
            ("subprocessors[0].name", 'must be "subprocessors[]"'),
            ("transfers.destinations", 'must be "transfers.destinations[]"'),
            ("transfers.mechanisms", 'needs a country code, such as "transfers.mechanisms.US"'),
        ):
            with self.subTest(path=path):
                found = problems(accept((path, True)))
                self.assertEqual(len(found), 1)
                self.assertIn(reason, found[0])

    def test_a_result_that_breaks_the_input_contract(self):
        for facts, message in (
            ([("subprocessors[]", {"name": "Example Support Inc", "country": None})], "subprocessors[0].country is required"),
            ([("subprocessors[]", "Example Support Inc")], "must be a list of objects"),
            ([("transfers.mechanisms.US", "sccs")], "transfers.destinations does not list"),
            ([("transfers.destinations[]", "US"), ("transfers.destinations[]", "US")], "lists US more than once"),
            ([("art28_clauses.subprocessor_flowdown", "true")], "must be true or false"),
            ([("review_date", "25 December 2026")], "calendar date"),
        ):
            with self.subTest(facts=facts):
                found = problems(accept(*facts))
                self.assertEqual(len(found), 1)
                self.assertIn(message, found[0])

    def test_a_file_that_is_not_a_proposal(self):
        for proposal in ({}, {"schema": "dpa-review.review-diff.v1"}, load(ROOT / "data" / "sample_dpa.json")):
            self.assertIn("not a fact proposal", problems(proposal)[0])
        self.assertEqual(problems({**reviewed(), "facts": {}}), ["facts must be a list"])

    def test_malformed_facts(self):
        fact = {"status": "accepted", "path": "agreement", "value": "DPA"}
        for item, message in (
            ("agreement", "must be an object"),
            ({key: value for key, value in fact.items() if key != "value"}, "has no value"),
            ({**fact, "statsu": "rejected"}, "unknown key 'statsu'"),
            ({**fact, "source": "line 4"}, "source must be an object"),
            ({**fact, "source": {"clause": 7}}, "source.clause"),
            ({**fact, "source": {"quote": 7}}, "source.quote"),
            ({**fact, "source": {"lines": "4-5"}}, "source.lines"),
            ({**fact, "source": {"lines": [True, 4]}}, "source.lines"),
            ({**fact, "source": {"lead_in": {"quote": "It shall:"}}}, "source.lead_in"),
        ):
            with self.subTest(item=item):
                found = problems({**reviewed(), "facts": [item]})
                self.assertEqual(len(found), 1)
                self.assertIn(message, found[0])
        self.assertEqual(problems({**reviewed(), "fact": []}), ["unknown key 'fact'"])


class CommandLine(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = self.root / "dpa.json"

    def write(self, proposal):
        path = self.root / "fact-proposal.json"
        path.write_text(json.dumps(proposal, indent=2), encoding="utf-8")
        return path

    def test_from_text_to_a_review(self):
        code, out, err = run_convert("--input", self.write(reviewed()), "--out", self.output)
        self.assertEqual((code, out), (0, ""))
        self.assertIn("Wrote 23 accepted facts", err)
        self.assertIn("No check has run", err)
        code, packet, _ = run_cli("--input", self.output, "--format", "json")
        self.assertEqual(code, 2)
        found = {f["rule_id"]: f["status"] for f in json.loads(packet)["findings"]}
        # The gaps planted in the text: clauses 3.2 and 4.2, and two sub-processors without a settled basis.
        self.assertEqual(
            sorted(rule for rule, status in found.items() if status == "MISSING"),
            [
                "art28.assist_security_breach", "subprocessor.flowdown",
                "transfer.subprocessor.example_analytics_pvt_ltd", "transfer.subprocessor.example_support_inc",
            ],
        )

    def test_it_runs_no_rule(self):
        path = self.write(reviewed())
        with mock.patch("dpa_review.checks.run_all_checks", side_effect=AssertionError), mock.patch(
            "dpa_review.review.run_all_checks", side_effect=AssertionError
        ):
            self.assertEqual(run_convert("--input", path)[0], 0)

    def test_a_refusal_writes_nothing_and_names_the_line(self):
        path = self.write(SAMPLE)
        code, out, err = run_convert("--input", path, "--out", self.output)
        self.assertEqual((code, out), (3, ""))
        self.assertFalse(self.output.exists())
        lines = path.read_text(encoding="utf-8").splitlines()
        number = next(int(line.split()[1].rstrip(":")) for line in err.splitlines() if "fact 1 (agreement)" in line)
        self.assertIn('"status": "proposed"', lines[number - 1])

    def test_a_broken_result_names_the_fact_it_came_from(self):
        proposal = accept(("agreement", "DPA"), ("subprocessors[]", {"name": "Example Support Inc", "country": "UK"}))
        path = self.write(proposal)
        err = run_convert("--input", path)[2]
        number = int(next(line for line in err.splitlines() if "GB" in line).split()[1].rstrip(":"))
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertLess(next(i for i, line in enumerate(lines, 1) if '"DPA"' in line), number)

    def test_an_existing_description_is_kept(self):
        self.output.write_text("edited by hand", encoding="utf-8")
        code, _, err = run_convert("--input", self.write(reviewed()), "--out", self.output)
        self.assertEqual(code, 3)
        self.assertIn("already exists", err)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "edited by hand")

    def test_standard_output(self):
        code, out, _ = run_convert("--input", self.write(reviewed()))
        self.assertEqual((code, json.loads(out)), (0, convert(reviewed())))

    def test_failures_exit_3(self):
        broken = self.root / "broken.json"
        broken.write_text("{", encoding="utf-8")
        self.assertEqual(run_convert("--input", broken)[0], 3)
        self.assertEqual(run_convert("--input", self.root / "missing.json")[0], 3)
        self.assertEqual(run_convert()[0], 3)
        path = self.write(reviewed())
        self.assertIn("cannot write", run_convert("--input", path, "--out", self.root / "missing" / "dpa.json")[2])
        half = self.write(accept(("agreement", "\ud800")))
        self.assertIn("not valid Unicode", run_convert("--input", half, "--out", self.output)[2])
        self.assertFalse(self.output.exists())
        with mock.patch("dpa_review.convert.convert", side_effect=RuntimeError("boom")):
            code, _, err = run_convert("--input", path)
        self.assertEqual(code, 3)
        self.assertIn("nothing was written", err)

    def test_the_schema_name(self):
        self.assertEqual(SAMPLE["schema"], SCHEMA)


if __name__ == "__main__":
    unittest.main()
