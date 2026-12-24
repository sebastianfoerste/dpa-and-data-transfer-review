"""Every output names the dates of the lists the transfer rules read: the adequacy table and the EEA
list. A reader can then tell which state of the law a finding rests on. The dates record a comparison
with the sources, and no output may present them as a legal sign-off."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from dpa_review.checks import (
    ADEQUACY,
    EEA,
    EEA_AS_OF,
    TABLE_AS_OF,
    reference_data,
    reference_data_line,
)
from dpa_review.review import build_packet
from dpa_review.transfer_graph import build_transfer_evidence_graph
from tests.helpers import FIXTURES, ROOT, SAMPLE_PATH, load, run_cli

MANIFEST = load(ROOT / "sources" / "manifest.json")
SAMPLE = load(SAMPLE_PATH)


class EeaList(unittest.TestCase):
    """The EEA list has a source per code, like the adequacy table."""

    def setUp(self):
        self.sources = [item for item in MANIFEST["texts_consulted"] if "eea_states" in item]

    def test_every_code_rests_on_exactly_one_recorded_text(self):
        codes = [code for item in self.sources for code in item["eea_states"]]
        self.assertEqual(sorted(codes), sorted(EEA))
        self.assertEqual(len(codes), 30)

    def test_the_efta_states_rest_on_the_eea_agreement(self):
        efta = {"IS", "LI", "NO"}
        (agreement,) = [item for item in self.sources if set(item["eea_states"]) & efta]
        self.assertEqual(set(agreement["eea_states"]), efta)
        self.assertEqual(agreement["id"], "01994A0103(01)-20251206")

    def test_the_list_date_is_the_day_the_texts_were_read(self):
        self.assertTrue(self.sources)
        for item in self.sources:
            with self.subTest(source=item["id"]):
                self.assertEqual(item["retrieved_at"][:10], EEA_AS_OF)

    def test_no_adequacy_destination_is_in_the_eea(self):
        self.assertEqual(EEA & set(ADEQUACY), set())


class ReferenceData(unittest.TestCase):
    def test_the_fields(self):
        self.assertEqual(
            reference_data(),
            {
                "adequacy_table_as_of": "2026-11-14",
                "adequacy_decisions": 17,  # 16 on the list and the DPF decision
                "eea_list_as_of": "2026-12-22",
                "eea_states": 30,
            },
        )

    def test_the_line_names_both_dates_and_counts(self):
        line = reference_data_line(reference_data())
        for part in (TABLE_AS_OF, EEA_AS_OF, "17 decisions", "30 states"):
            self.assertIn(part, line)

    def test_the_line_does_not_read_as_a_legal_verification(self):
        line = reference_data_line(reference_data())
        self.assertNotIn("verified", line.lower())
        self.assertIn("imply no legal sign-off", line)

    def test_the_dates_follow_the_two_lists_and_not_the_eur_lex_records(self):
        # DPF findings print ADEQUACY_VERIFIED_ON for the status of that one decision.
        dates = {"TABLE_AS_OF": "2031-01-01", "EEA_AS_OF": "2031-02-02", "ADEQUACY_VERIFIED_ON": "2031-03-03"}
        with mock.patch.multiple("dpa_review.checks", **dates):
            line = reference_data_line(reference_data())
        self.assertIn("adequacy table as at 2031-01-01", line)
        self.assertIn("EEA list as at 2031-02-02", line)
        self.assertNotIn("2031-03-03", line)


class Outputs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.line = reference_data_line(reference_data())

    def test_the_packet(self):
        run_cli("--input", SAMPLE_PATH, "--out", self.root, "--quiet")
        self.assertEqual(load(self.root / "review-packet.json")["reference_data"], reference_data())
        self.assertIn("\n" + self.line + "\n", (self.root / "review-packet.md").read_text(encoding="utf-8"))

    def test_the_evidence_graph(self):
        run_cli("--input", SAMPLE_PATH, "--out", self.root, "--quiet")
        self.assertEqual(load(self.root / "transfer-evidence-graph.json")["reference_data"], reference_data())
        self.assertIn("\n- " + self.line + "\n", (self.root / "transfer-evidence-graph.md").read_text(encoding="utf-8"))

    def test_the_register_summary(self):
        vendors = self.root / "vendors"
        vendors.mkdir()
        # A refused input decides no review state; the summary still names the dates.
        for name in ("01-eea-only.json", "11-misspelt-transfers-key.json"):
            shutil.copy(FIXTURES / name, vendors / name)
        run_cli("--input", vendors, "--out", self.root / "out", "--quiet")
        self.assertEqual(load(self.root / "out" / "register-summary.json")["reference_data"], reference_data())
        self.assertIn("\n" + self.line + "\n", (self.root / "out" / "register-summary.md").read_text(encoding="utf-8"))

    def test_the_sarif_run(self):
        for path in (SAMPLE_PATH, FIXTURES / "01-eea-only.json", FIXTURES / "11-misspelt-transfers-key.json"):
            with self.subTest(input=path.name):
                (run,) = json.loads(run_cli("--input", path, "--format", "sarif")[1])["runs"]
                self.assertEqual(run["properties"], {"reference_data": reference_data()})

    def test_the_rule_catalogue(self):
        catalogue = (ROOT / "docs" / "rules.md").read_text(encoding="utf-8")
        self.assertIn(f"The table is as at {TABLE_AS_OF}", catalogue)
        self.assertIn(f"The EEA list is as at {EEA_AS_OF}", catalogue)
        for item in MANIFEST["texts_consulted"]:
            if "eea_states" in item:
                self.assertIn(item["url"], catalogue)

    def test_the_readme_and_its_details_name_both_dates(self):
        for path in ("README.md", "docs/readme-details.md"):
            with self.subTest(path=path):
                text = (ROOT / path).read_text(encoding="utf-8")
                self.assertIn(f"The EEA list was compared on {EEA_AS_OF}", text)
                self.assertIn(f"as at {TABLE_AS_OF}", text)

    def test_the_graph_hash_binds_to_the_dates(self):
        packet = build_packet(SAMPLE)
        today = build_transfer_evidence_graph(SAMPLE, packet)
        for name in ("TABLE_AS_OF", "EEA_AS_OF"):
            with self.subTest(date=name), mock.patch(f"dpa_review.checks.{name}", "2026-12-31"):
                later = build_transfer_evidence_graph(SAMPLE, packet)
                self.assertNotEqual(later["graph_sha256"], today["graph_sha256"])
                self.assertEqual(later["edges"], today["edges"])


if __name__ == "__main__":
    unittest.main()
