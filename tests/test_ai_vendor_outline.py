"""docs/ai-vendor-dpa.md cites only rules that exist, and says it adds none."""

import re
import unittest

from dpa_review.citations import RULE_CITATIONS
from tests.helpers import ROOT

OUTLINE = (ROOT / "docs" / "ai-vendor-dpa.md").read_text(encoding="utf-8")
# Rule ids share their first part with the families in the registry; input keys such as `data/...` do not.
FAMILIES = "|".join(sorted({rule.split(".")[0] for rule in RULE_CITATIONS}))


class Outline(unittest.TestCase):
    def test_every_rule_it_cites_is_in_the_registry(self):
        cited = set(re.findall(rf"`((?:{FAMILIES})\.[^`]+)`", OUTLINE))
        self.assertGreaterEqual(len(cited), 9)
        self.assertLessEqual(cited, set(RULE_CITATIONS))

    def test_each_topic_has_a_row_and_a_section(self):
        for topic in ("Training on customer data", "Sub-processor lists", "Retention", "Logging"):
            with self.subTest(topic=topic):
                self.assertIn(f"| {topic} | `", OUTLINE)
                self.assertIn(f"\n## {topic}\n", OUTLINE)

    def test_it_says_that_it_adds_no_rule(self):
        self.assertIn("It adds no rule and states no new legal requirement.", OUTLINE)


if __name__ == "__main__":
    unittest.main()
