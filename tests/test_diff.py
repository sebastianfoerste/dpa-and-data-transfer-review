"""dpa-review-diff compares two review packets. It reads only what dpa-review wrote, decides no review
state, and exits 0 when the diff was written and 3 otherwise, whatever the packets say."""

import contextlib
import copy
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dpa_review.diff import SCHEMA, main
from dpa_review.review import build_packet
from tests.helpers import FIXTURES, ROOT, SAMPLE_PATH, load, run_cli

REDLINE_PATH = ROOT / "data" / "sample_dpa_redline.json"
SAMPLE = load(SAMPLE_PATH)


class Diff(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def packet(self, name, dpa):
        """The packet dpa-review writes for an input, as a file."""
        source = self.root / f"{name}.input.json"
        source.write_text(json.dumps(dpa), encoding="utf-8")
        run_cli("--input", source, "--out", self.root / name, "--quiet")
        return self.root / name / "review-packet.json"

    def edited(self, name, change, base=SAMPLE):
        """A packet file changed by hand after dpa-review wrote it."""
        path = self.packet(name, base)
        data = load(path)
        change(data)
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def run_diff(self, before, after, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--before", str(before), "--after", str(after), *map(str, args)])
        return code, out.getvalue(), err.getvalue()

    def diff(self, before, after):
        code, stdout, stderr = self.run_diff(before, after, "--format", "json")
        self.assertEqual((code, stderr), (0, ""))
        return json.loads(stdout)

    def refused(self, path, message):
        """The packet is refused on either side: exit 3, one line on stderr, nothing printed or written."""
        good = self.packet("good", SAMPLE)
        for before, after in ((path, good), (good, path)):
            with self.subTest(before=before.name, after=after.name):
                code, stdout, stderr = self.run_diff(before, after, "--out", self.root / "diff")
                self.assertEqual((code, stdout), (3, ""))
                self.assertIn(message, stderr)
                self.assertNotIn("Traceback", stderr)
                self.assertFalse((self.root / "diff").exists())


def rules(entries):
    return [entry["rule_id"] for entry in entries]


class Comparison(Diff):
    def test_a_redline_opens_closes_and_changes_rules(self):
        data = self.diff(self.packet("before", SAMPLE), self.packet("after", load(REDLINE_PATH)))
        self.assertEqual(data["schema"], SCHEMA)
        self.assertEqual(data["before"]["review_state"], "BLOCKED")
        self.assertEqual(data["after"]["review_state"], "NEEDS_REVIEW")
        self.assertEqual(rules(data["opened"]), ["transfer.subprocessor.example_support_inc"])
        self.assertEqual(rules(data["closed"]), ["subprocessor.flowdown", "transfer.subprocessor.support_tools_llc"])
        self.assertEqual(rules(data["changed"]), ["transfer.us"])
        self.assertEqual(data["text_changed"], [])
        flowdown, support_tools = data["closed"]
        self.assertEqual((flowdown["before"]["status"], flowdown["after"]["status"]), ("MISSING", "PRESENT"))
        self.assertEqual((support_tools["before"]["status"], support_tools["after"]["status"]), ("MISSING", "absent"))
        self.assertIsNone(support_tools["after"]["severity"])
        self.assertEqual(data["opened"][0]["before"]["status"], "absent")
        (us,) = data["changed"]
        self.assertEqual((us["before"]["status"], us["before"]["severity"]), ("MISSING", "HIGH"))
        self.assertEqual((us["after"]["status"], us["after"]["severity"]), ("NEEDS_REVIEW", "LOW"))
        self.assertEqual(data["counts"], {"opened": 1, "closed": 2, "changed": 1, "text_changed": 0, "unchanged": 18})

    def test_the_reverse_order_swaps_opened_and_closed(self):
        before, after = self.packet("before", SAMPLE), self.packet("after", load(REDLINE_PATH))
        forward, back = self.diff(before, after), self.diff(after, before)
        self.assertEqual(rules(forward["opened"]), rules(back["closed"]))
        self.assertEqual(rules(forward["closed"]), rules(back["opened"]))

    def test_identical_packets(self):
        path = self.packet("same", SAMPLE)
        data = self.diff(path, path)
        self.assertEqual(data["counts"], {"opened": 0, "closed": 0, "changed": 0, "text_changed": 0, "unchanged": 21})
        self.assertEqual(data["before"], data["after"])
        markdown = self.run_diff(path, path)[1]
        self.assertIn("No rule was opened, closed or changed in status or severity.", markdown)
        self.assertNotIn("## ", markdown)

    def test_a_severity_change_alone_is_a_change(self):
        data = self.diff(
            self.packet("before", load(FIXTURES / "04-sccs-without-tia.json")),
            self.packet("after", load(FIXTURES / "03-sccs-with-tia.json")),
        )
        self.assertEqual(rules(data["changed"]), ["transfer.us"])
        self.assertEqual((data["changed"][0]["before"]["severity"], data["changed"][0]["after"]["severity"]), ("MEDIUM", "LOW"))

    def test_a_rule_that_was_never_open_is_listed_when_it_appears_or_disappears(self):
        # A new sub-processor on an adequacy decision opens nothing, and the re-review still has to show it.
        after = copy.deepcopy(SAMPLE)
        after["subprocessors"] = [entry for entry in SAMPLE["subprocessors"] if entry["name"] != "Analytics KK"]
        after["subprocessors"].append({"name": "Example Support AG", "country": "CH", "transfer_mechanism": "adequacy"})
        data = self.diff(self.packet("before", SAMPLE), self.packet("after", after))
        self.assertEqual((data["opened"], data["closed"]), ([], []))
        seen = {entry["rule_id"]: (entry["before"]["status"], entry["after"]["status"]) for entry in data["changed"]}
        self.assertEqual(
            seen,
            {
                "transfer.subprocessor.analytics_kk": ("PRESENT", "absent"),
                "transfer.subprocessor.example_support_ag": ("absent", "PRESENT"),
            },
        )

    def test_another_basis_with_the_same_status_and_severity_is_not_reported_as_unchanged(self):
        before = load(FIXTURES / "15-other-art46-safeguards.json")
        after = copy.deepcopy(before)
        before["transfers"]["mechanisms"]["IN"], after["transfers"]["mechanisms"]["IN"] = "sccs", "bcr"
        data = self.diff(self.packet("before", before), self.packet("after", after))
        self.assertEqual((data["opened"], data["closed"], data["changed"]), ([], [], []))
        (entry,) = data["text_changed"]
        self.assertEqual(entry["rule_id"], "transfer.in")
        self.assertEqual(entry["fields"], ["citation", "detail", "remediation"])
        self.assertIn("(EU) 2021/914", entry["before"]["citation"])
        self.assertIn("46(2)(b)", entry["after"]["citation"])
        markdown = self.run_diff(self.root / "before" / "review-packet.json", self.root / "after" / "review-packet.json")[1]
        self.assertIn("## Same status and severity, other text", markdown)

    def test_a_text_change_holds_both_texts_in_the_json(self):
        # Another quote for a clause that stays present changes the evidence only.
        before = load(FIXTURES / "01-eea-only.json")
        after = copy.deepcopy(before)
        quote = "The Processor shall notify the Controller without undue delay, and within 24 hours."
        after["evidence"]["breach_notification.timing"]["quote"] = quote
        (entry,) = self.diff(self.packet("before", before), self.packet("after", after))["text_changed"]
        self.assertEqual((entry["rule_id"], entry["fields"]), ("breach.processor_notifies", ["evidence"]))
        self.assertNotEqual(entry["before"]["evidence"], entry["after"]["evidence"])
        self.assertIn(quote, json.dumps(entry["after"]["evidence"]))

    def test_order_is_severity_then_rule_id_whatever_the_order_in_the_packet(self):
        before, after = self.packet("before", SAMPLE), self.packet("after", load(REDLINE_PATH))
        first = self.run_diff(before, after, "--format", "json")[1]
        self.assertEqual(self.run_diff(before, after, "--format", "json")[1], first)
        reordered = load(before)
        reordered["findings"].reverse()
        before.write_text(json.dumps(reordered), encoding="utf-8")
        again = json.loads(self.run_diff(before, after, "--format", "json")[1])
        for section in ("opened", "closed", "changed", "text_changed"):
            self.assertEqual(again[section], json.loads(first)[section])


class Provenance(Diff):
    def test_the_packet_records_the_hash_of_its_input(self):
        run_cli("--input", SAMPLE_PATH, "--out", self.root, "--quiet")
        graph = load(self.root / "transfer-evidence-graph.json")
        self.assertEqual(load(self.root / "review-packet.json")["source_dpa_sha256"], graph["source_dpa_sha256"])

    def test_both_source_hashes_and_reference_dates_are_shown(self):
        before, after = self.packet("before", SAMPLE), self.packet("after", load(REDLINE_PATH))
        data = self.diff(before, after)
        markdown = self.run_diff(before, after)[1]
        for side, path in (("before", before), ("after", after)):
            packet = load(path)
            self.assertEqual(data[side]["source_dpa_sha256"], packet["source_dpa_sha256"])
            self.assertEqual(data[side]["reference_data"], packet["reference_data"])
            self.assertIn(packet["source_dpa_sha256"], markdown)
            self.assertIn(data[side]["packet_sha256"], markdown)
        self.assertNotEqual(data["before"]["source_dpa_sha256"], data["after"]["source_dpa_sha256"])

    def test_the_packet_hash_is_that_of_the_file(self):
        path = self.packet("before", SAMPLE)
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual(self.diff(path, path)["before"]["packet_sha256"], hashlib.sha256(path.read_bytes()).hexdigest())

    def test_a_difference_from_the_reference_data_is_named(self):
        before = self.packet("before", SAMPLE)
        with mock.patch("dpa_review.checks.TABLE_AS_OF", "2026-12-31"):
            after = self.packet("after", load(REDLINE_PATH))
        notes = " ".join(self.diff(before, after)["notes"])
        self.assertIn("The reference data differs between the packets", notes)
        self.assertNotIn("The reference data differs", " ".join(self.diff(before, before)["notes"]))

    def test_the_same_input_with_other_findings_points_at_the_tool(self):
        before = self.packet("before", SAMPLE)

        def reworded(data):
            data["findings"][0]["detail"] = "Another version's wording."

        after = self.edited("after", reworded)
        data = self.diff(before, after)
        self.assertEqual(len(data["text_changed"]), 1)
        self.assertIn("Both packets were written from the same DPA description", " ".join(data["notes"]))

    def test_a_packet_from_before_the_hash_was_recorded_is_compared_with_a_note(self):
        def older(data):
            del data["source_dpa_sha256"], data["reference_data"]
            for finding in data["findings"]:
                del finding["citation_status"]

        data = self.diff(self.edited("before", older), self.packet("after", SAMPLE))
        self.assertIsNone(data["before"]["source_dpa_sha256"])
        self.assertIsNone(data["before"]["reference_data"])
        self.assertEqual(data["counts"]["unchanged"], 21)
        self.assertIn("written by an older version of dpa-review", " ".join(data["notes"]))
        markdown = self.run_diff(self.root / "before" / "review-packet.json", self.root / "after" / "review-packet.json")[1]
        self.assertIn("| not recorded |", markdown)

    def test_different_titles_are_pointed_out(self):
        other = {**SAMPLE, "agreement": "Another | Agreement"}
        before, after = self.packet("before", SAMPLE), self.packet("after", other)
        self.assertIn("The packets have different titles", " ".join(self.diff(before, after)["notes"]))
        self.assertIn("Another \\| Agreement review packet", self.run_diff(before, after)[1])


class NotAGate(Diff):
    def test_exit_0_says_only_that_the_diff_was_written(self):
        blocked = self.packet("blocked", SAMPLE)
        cleared = self.packet("cleared", load(FIXTURES / "01-eea-only.json"))
        for before, after in ((cleared, blocked), (blocked, cleared), (blocked, blocked)):
            with self.subTest(after=after.parent.name):
                self.assertEqual(self.run_diff(before, after)[0], 0)

    def test_every_output_says_it_is_no_review_decision(self):
        path = self.packet("same", SAMPLE)
        self.assertIn("decides no review state", self.run_diff(path, path)[1])
        self.assertIn("decides no review state", " ".join(self.diff(path, path)["notes"]))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as raised:
            main(["--help"])
        self.assertEqual(raised.exception.code, 0)
        self.assertIn("never a gate", " ".join(out.getvalue().split()))
        for document in ("SECURITY.md", "docs/packet-diff.md", "README.md"):
            with self.subTest(document=document):
                text = " ".join((ROOT / document).read_text(encoding="utf-8").split())
                self.assertIn("never a gate", text)

    def test_closed_is_explained_wherever_a_rule_is_closed(self):
        before, after = self.packet("before", SAMPLE), self.packet("after", load(REDLINE_PATH))
        explanation = "It does not show that the DPA was remedied."
        self.assertIn(explanation, " ".join(self.diff(before, after)["notes"]))
        self.assertIn(explanation, self.run_diff(before, after)[1])


class Guard(Diff):
    def test_a_state_that_does_not_follow_from_the_findings(self):
        def cleared(data):
            data["review_state"] = "CLEARED_FOR_REVIEW"

        self.refused(self.edited("edited", cleared), "states CLEARED_FOR_REVIEW, but its findings give BLOCKED")

    def test_a_removed_open_finding(self):
        def drop(data):
            data["findings"] = [f for f in data["findings"] if f["rule_id"] != "transfer.us"]

        self.refused(self.edited("edited", drop), "its summary does not match its findings")

    def test_an_emptied_findings_list(self):
        def empty(data):
            data["findings"] = []
            data["summary"] = dict.fromkeys(data["summary"], 0)
            data["review_state"] = "CLEARED_FOR_REVIEW"

        self.refused(self.edited("edited", empty), "has no finding for processing.subject_matter")

    def test_a_removed_rule_that_every_review_runs(self):
        def drop(data):
            data["findings"] = [f for f in data["findings"] if f["rule_id"] != "subprocessor.flowdown"]
            data["summary"].update(total=20, missing=2, high_open=2)

        self.refused(self.edited("edited", drop), "has no finding for subprocessor.flowdown")

    def test_findings_this_version_does_not_know(self):
        cases = {
            "unknown status": (lambda f: f.update(status="OK"), "status 'OK'"),
            "unknown severity": (lambda f: f.update(severity="CRITICAL"), "severity 'CRITICAL'"),
            "unknown rule": (lambda f: f.update(rule_id="art28.other"), "unknown rule 'art28.other'"),
            "missing text": (lambda f: f.pop("citation"), "'citation'"),
            "text of another type": (lambda f: f.update(title=7), "'title'"),
        }
        for name, (change, message) in cases.items():
            with self.subTest(case=name):
                self.refused(self.edited("edited", lambda data, change=change: change(data["findings"][-1])), message)

    def test_a_repeated_rule(self):
        def repeat(data):
            data["findings"].append(data["findings"][-1])

        self.refused(self.edited("edited", repeat), "more than once")

    def test_malformed_provenance(self):
        cases = {
            "hash": (lambda data: data.update(source_dpa_sha256="abc"), "source_dpa_sha256"),
            "reference data": (lambda data: data.update(reference_data="2026"), "reference_data"),
            "no dates": (lambda data: data.update(reference_data=dict.fromkeys(data["reference_data"])), "reference_data"),
            "count": (lambda data: data["reference_data"].update(eea_states="30"), "reference_data"),
            "title": (lambda data: data.update(title=None), "title"),
        }
        for name, (change, message) in cases.items():
            with self.subTest(case=name):
                self.refused(self.edited("edited", change), message)

    def test_text_no_output_can_hold_is_refused_before_an_earlier_diff_is_overwritten(self):
        good = self.packet("good", SAMPLE)
        bad = self.edited("bad", lambda data: data.update(title="\ud800"))
        self.refused(bad, "is not a review packet")
        out = self.root / "kept"
        self.run_diff(good, good, "--out", out, "--quiet")
        kept = {path.name: path.read_bytes() for path in out.iterdir()}
        self.assertEqual(self.run_diff(good, bad, "--out", out)[0], 3)
        self.assertEqual({path.name: path.read_bytes() for path in out.iterdir()}, kept)

    def test_files_that_are_not_a_packet(self):
        self.packet("other", SAMPLE)
        not_a_packet = "is not a review packet"
        self.refused(self.root / "other" / "transfer-evidence-graph.json", not_a_packet)
        self.refused(SAMPLE_PATH, not_a_packet)
        broken = self.root / "broken.json"
        for content, message in (
            (b"{", "is not valid JSON"),
            (b"[]", "must contain a JSON object"),
            (b"\xff\xfe", "is not valid UTF-8 text"),
            (b'{"findings": ["x"]}', "is not a review packet"),
        ):
            with self.subTest(content=content):
                broken.write_bytes(content)
                self.refused(broken, message)
        self.refused(self.root / "does-not-exist.json", "cannot read")


class Options(Diff):
    def usage_error(self, *args):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as raised:
            main([str(arg) for arg in args])
        self.assertEqual(raised.exception.code, 3)
        return err.getvalue()

    def test_both_packets_are_required(self):
        path = self.packet("same", SAMPLE)
        self.assertIn("--after", self.usage_error("--before", path))
        self.assertIn("--before", self.usage_error("--after", path))

    def test_quiet_without_out_would_write_nothing_so_it_is_refused(self):
        path = self.packet("same", SAMPLE)
        self.assertIn("--quiet needs --out", self.usage_error("--before", path, "--after", path, "--quiet"))

    def test_out_writes_both_formats(self):
        before, after = self.packet("before", SAMPLE), self.packet("after", load(REDLINE_PATH))
        out = self.root / "diff"
        self.assertEqual(self.run_diff(before, after, "--out", out, "--quiet"), (0, "", ""))
        self.assertEqual(sorted(path.name for path in out.iterdir()), ["review-diff.json", "review-diff.md"])
        self.assertEqual(load(out / "review-diff.json"), self.diff(before, after))
        self.assertEqual((out / "review-diff.md").read_text(encoding="utf-8") + "\n", self.run_diff(before, after)[1])

    def test_an_output_that_cannot_be_written_exits_3(self):
        path = self.packet("same", SAMPLE)
        blocker = self.root / "blocker"
        blocker.write_text("a file, not a directory", encoding="utf-8")
        code, stdout, stderr = self.run_diff(path, path, "--out", blocker)
        self.assertEqual((code, stdout), (3, ""))
        self.assertIn(f"error: cannot write to {blocker}", stderr)

    def test_an_unexpected_failure_exits_3(self):
        path = self.packet("same", SAMPLE)
        with mock.patch("dpa_review.diff.compare", side_effect=RuntimeError("boom")):
            code, stdout, stderr = self.run_diff(path, path)
        self.assertEqual((code, stdout), (3, ""))
        self.assertIn("RuntimeError: boom", stderr)

    def test_the_console_script_is_declared(self):
        self.assertIn('dpa-review-diff = "dpa_review.diff:main"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"))


class DocumentedExample(Diff):
    def test_the_documented_output_is_what_the_command_prints(self):
        run_cli("--input", SAMPLE_PATH, "--out", self.root / "before", "--quiet")
        run_cli("--input", REDLINE_PATH, "--out", self.root / "after", "--quiet")
        before = self.root / "before" / "review-packet.json"
        self.assertEqual(before.read_bytes(), (ROOT / "examples" / "review-packet.json").read_bytes())
        printed = self.run_diff(before, self.root / "after" / "review-packet.json")[1]
        page = (ROOT / "docs" / "packet-diff.md").read_text(encoding="utf-8")
        self.assertIn("```\n" + printed.rstrip("\n") + "\n```", page)

    def test_the_redline_is_the_sample_with_the_documented_changes(self):
        redline = load(REDLINE_PATH)
        self.assertEqual(redline["agreement"], SAMPLE["agreement"])
        self.assertEqual(build_packet(redline).review_state, "NEEDS_REVIEW")


if __name__ == "__main__":
    unittest.main()
