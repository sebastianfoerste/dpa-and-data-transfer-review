"""scripts/check_cellar.py: it reports differences, fails when an answer is incomplete, and writes nothing.

Every test uses a stand-in for Cellar, so the suite stays offline.
"""

import contextlib
import hashlib
import importlib.util
import io
import json
import re
import unittest
import urllib.parse

from dpa_review.checks import ADEQUACY, DPF_ADEQUACY, _day
from tests.helpers import ROOT, load

_spec = importlib.util.spec_from_file_location("check_cellar", ROOT / "scripts" / "check_cellar.py")
check_cellar = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_cellar)

MANIFEST = load(ROOT / "sources" / "manifest.json")
WORKFLOW = (ROOT / ".github" / "workflows" / "adequacy-check.yml").read_text(encoding="utf-8")
CDM = "http://publications.europa.eu/ontology/cdm#"


class Cellar:
    """Answers as Cellar does when the table is current; a test edits the answers."""

    def __init__(self):
        decisions = (*ADEQUACY.values(), DPF_ADEQUACY)
        self.metadata = [
            {
                "celex": decision.celex,
                "date": _day(decision.adopted).isoformat(),
                "force": "1",
                "end": _day(decision.expires).isoformat() if decision.expires else "9999-12-31",
            }
            for decision in decisions
        ]
        self.related = []
        for decision in decisions:
            for act in decision.amendments:
                self.metadata.append({"celex": act.celex, "date": _day(act.adopted).isoformat(), "force": "1"})
                self.related.append(self.link(act.celex, decision.celex, "amends"))
        self.new_acts = [
            {"celex": item["celex"], "date": "2025-06-24", "title": item["title"]}
            for item in MANIFEST["sources"]
            if re.match(r"3202[56]D", item["celex"])
        ]
        self.texts = {item["requested_url"]: (ROOT / item["file"]).read_bytes() for item in MANIFEST["sources"]}
        self.requested = []

    @staticmethod
    def link(act, celex, verb, english=True):
        row = {"act": act, "celex": celex, "relation": f"{CDM}resource_legal_{verb}_resource_legal"}
        return {**row, "english": "http://example.org/expression"} if english else row

    def __call__(self, url, headers):
        self.requested.append(url)
        if url in self.texts:
            return self.texts[url]
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["query"][0]
        rows = self.related if "?relation" in query else self.new_acts if "?title" in query else self.metadata
        bindings = [{key: {"type": "literal", "value": value} for key, value in row.items()} for row in rows]
        return json.dumps({"results": {"bindings": bindings}}).encode("utf-8")


def run(cellar, *args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = check_cellar.main(list(args), get=cellar)
    return code, out.getvalue()


class Comparison(unittest.TestCase):
    def setUp(self):
        self.cellar = Cellar()

    def assert_difference(self, text):
        code, out = run(self.cellar, "--skip-texts")
        self.assertEqual(code, 1, out)
        self.assertIn(text, out.split("## Not compared")[0])

    def test_a_current_table_has_no_difference(self):
        code, out = run(self.cellar)
        self.assertEqual(code, 0, out)
        self.assertIn("None found.", out)
        self.assertIn("does not show that the table is current", out)
        self.assertEqual(len(self.cellar.requested), 3 + len(MANIFEST["sources"]))

    def test_a_repealed_decision(self):
        self.cellar.metadata[0]["force"] = "0"
        self.assert_difference("Andorra (32010D0625): Cellar does not record the decision as in force")

    def test_another_end_of_validity(self):
        row = next(row for row in self.cellar.metadata if row["celex"] == "32021D1772")
        row["end"] = "2027-06-27"
        self.assert_difference("United Kingdom (32021D1772): the end of validity is 2031-12-27 in the table, 2027-06-27 in Cellar")

    def test_a_missing_date(self):
        del self.cellar.metadata[1]["date"]
        self.assert_difference("the date of adoption is 2003-06-30 in the table, nothing in Cellar")

    def test_a_new_adequacy_act(self):
        self.cellar.new_acts.append({"celex": "32027D0001", "date": "2027-01-04", "title": "On the adequate\nprotection of X"})
        self.assert_difference("32027D0001 of 2027-01-04 is not named in sources/manifest.json: On the adequate protection of X")

    def test_a_new_act_on_a_decision(self):
        self.cellar.related.append(self.cellar.link("32027D0002", "32019D0419", "repeals"))
        self.assert_difference("32027D0002 repeals 32019D0419; sources/manifest.json does not name it")

    def test_a_corrigendum_without_an_english_text_is_a_note(self):
        self.cellar.related.append(self.cellar.link("32011D0061R(09)", "32011D0061", "corrects", english=False))
        code, out = run(self.cellar, "--skip-texts")
        self.assertEqual(code, 0)
        self.assertIn("32011D0061R(09) corrects 32011D0061", out.split("## Notes")[1])

    def test_a_changed_text(self):
        item = MANIFEST["sources"][0]
        self.cellar.texts[item["requested_url"]] = b"other"
        code, out = run(self.cellar)
        self.assertEqual(code, 1)
        self.assertIn(f"{item['celex']}: Cellar serves another text (SHA-256 {hashlib.sha256(b'other').hexdigest()}", out)


class IncompleteAnswers(unittest.TestCase):
    def test_an_answer_that_was_cut_short_is_not_read_as_no_difference(self):
        for name in ("metadata", "related", "new_acts"):
            cellar = Cellar()
            setattr(cellar, name, [])
            with self.subTest(answer=name):
                code, out = run(cellar, "--skip-texts")
                self.assertEqual(code, 3)
                self.assertIn("leaves out", out)

    def test_a_failed_request_or_another_format(self):
        def offline(url, headers):
            raise OSError("no network")

        code, out = run(offline)
        self.assertEqual(code, 3)
        self.assertEqual(out.count("no network"), 3 + len(MANIFEST["sources"]))
        self.assertEqual(run(lambda url, headers: b"<html></html>", "--skip-texts")[0], 3)

    def test_an_incomplete_comparison_still_reports_the_differences_it_found(self):
        cellar = Cellar()
        cellar.metadata[0]["force"] = "0"
        cellar.new_acts = []
        code, out = run(cellar, "--skip-texts")
        self.assertEqual(code, 3)
        self.assertIn("does not record the decision as in force", out)


class ManualAndReadOnly(unittest.TestCase):
    def test_the_workflow_runs_by_hand_only_and_cannot_write(self):
        triggers = re.search(r"^on:\n((?:  .*\n)+)", WORKFLOW, re.MULTILINE).group(1)
        self.assertEqual(triggers, "  workflow_dispatch:\n")
        permissions = re.search(r"^permissions:\n((?:  .*\n)+)", WORKFLOW, re.MULTILINE).group(1)
        self.assertEqual(permissions, "  contents: read\n")
        self.assertNotIn("secrets.", WORKFLOW)

    def test_the_run_changes_no_file(self):
        paths = [ROOT / "sources" / "manifest.json", ROOT / "src" / "dpa_review" / "checks.py"]
        before = [path.read_bytes() for path in paths]
        cellar = Cellar()
        cellar.new_acts.append({"celex": "32027D0001", "date": "2027-01-04", "title": "New"})
        run(cellar)
        self.assertEqual([path.read_bytes() for path in paths], before)

    def test_the_package_does_not_use_the_network(self):
        for path in sorted((ROOT / "src" / "dpa_review").glob("*.py")):
            with self.subTest(module=path.name):
                self.assertNotRegex(path.read_text(encoding="utf-8"), r"(?m)^\s*(?:import|from) (?:urllib|http|socket|ssl)\b")

    def test_requests_name_no_person_or_project(self):
        self.assertEqual(check_cellar.USER_AGENT, "adequacy-table-check")


if __name__ == "__main__":
    unittest.main()
