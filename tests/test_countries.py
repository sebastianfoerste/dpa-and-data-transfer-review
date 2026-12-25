"""The country names the extractor reads, and the codes it proposes for them."""

import unittest

from dpa_review.checks import ADEQUACY, EEA, INTERNATIONAL_ORGANISATIONS
from dpa_review.contract import _country_problem
from dpa_review.countries import ISO_CODES, NAMES, countries_in, countries_in_cell


class CountryNames(unittest.TestCase):
    def test_the_table_covers_iso_3166_1(self):
        self.assertEqual(len(ISO_CODES), 249)
        self.assertLessEqual(set(EEA), ISO_CODES)
        self.assertLessEqual(set(ADEQUACY) - set(INTERNATIONAL_ORGANISATIONS), ISO_CODES)

    def test_the_input_contract_accepts_every_code(self):
        for code in set(NAMES.values()):
            with self.subTest(code=code):
                self.assertEqual(_country_problem(code), "")

    def test_every_name_gives_its_code(self):
        for name, code in NAMES.items():
            with self.subTest(name=name):
                self.assertEqual(countries_in(f"stored in {name}, for example"), [code])
        for decision in ADEQUACY.values():
            with self.subTest(adequacy=decision.name):
                self.assertEqual(countries_in(decision.name), [decision.country])

    def test_words_that_are_not_a_destination(self):
        for text in (
            "the EU-US Data Privacy Framework", "tell us", "a roast turkey", "under the laws of Ireland",
            "the courts of the Netherlands", "Indiana", "the EEA",
        ):
            with self.subTest(text=text):
                self.assertEqual(countries_in(text), [])

    def test_the_longest_name_wins(self):
        for text, codes in (
            ("Papua New Guinea", ["PG"]), ("New Jersey", ["US"]), ("New Mexico and Mexico", ["US", "MX"]),
            ("Northern Ireland and Ireland", ["GB", "IE"]), ("North Korea, South Korea", ["KP", "KR"]),
            ("a US-based team and one in the U.S.", ["US"]), ("UNITED KINGDOM", ["GB"]),
        ):
            with self.subTest(text=text):
                self.assertEqual(countries_in(text), codes)

    def test_a_cell_may_hold_codes(self):
        for text, codes in (
            ("US", ["US"]), ("DE, FR", ["DE", "FR"]), ("UK", ["GB"]), ("EL", ["GR"]), ("Germany (Berlin)", ["DE"]),
            ("EU", []), ("", []), ("n/a", []),
        ):
            with self.subTest(text=text):
                self.assertEqual(countries_in_cell(text), codes)


if __name__ == "__main__":
    unittest.main()
