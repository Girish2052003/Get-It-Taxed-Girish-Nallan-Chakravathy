"""A source date cannot silently borrow a century from a fixed cutoff."""
import unittest

from getittaxed.calendar_math import parse_period


class CalendarCenturyTests(unittest.TestCase):
    def test_two_digit_years_without_a_full_year_remain_ambiguous(self):
        for text in ("Apr'26 to Sep'26", "Apr'29 to Sep'29", "Apr'30 to Sep'30",
                     "Apr'99 to Sep'99", "30-Sep-30", "1/4/30 to 30/9/30",
                     "Reference 2030. Apr'30 to Sep'30"):
            with self.subTest(text=text):
                result = parse_period(text)
                self.assertEqual("ambiguous", result["status"], result)
                self.assertIsNone(result["start"])
                self.assertIsNone(result["end"])
                self.assertIn("century", result["reason"].lower())

    def test_four_digit_companion_supplies_the_century_in_either_direction(self):
        for text, expected in (
            ("Apr'30 to Sep 2030", ("2030-04-01", "2030-09-30")),
            ("Apr 2030 to Sep'30", ("2030-04-01", "2030-09-30")),
            ("1/4/30 to 30/9/2030", ("2030-04-01", "2030-09-30")),
            ("Apr'30 to Sep 1930", ("1930-04-01", "1930-09-30")),
            ("Nov 2099 to Feb'00", ("2099-11-01", "2100-02-28")),
            ("Nov'99 to Feb 2100", ("2099-11-01", "2100-02-28")),
        ):
            with self.subTest(text=text):
                result = parse_period(text)
                self.assertEqual("resolved", result["status"], result)
                self.assertEqual(expected, (result["start"], result["end"]))

    def test_explicit_and_omitted_years_keep_their_existing_meaning(self):
        for text, expected in (
            ("Apr 1930 to Sep 1930", ("1930-04-01", "1930-09-30")),
            ("Apr 2030 to Sep 2030", ("2030-04-01", "2030-09-30")),
            ("November to February 2100", ("2099-11-01", "2100-02-28")),
        ):
            with self.subTest(text=text):
                result = parse_period(text)
                self.assertEqual("resolved", result["status"], result)
                self.assertEqual(expected, (result["start"], result["end"]))
        self.assertEqual("invalid", parse_period("Dec 2026 to Feb'26")["status"])


if __name__ == "__main__":
    unittest.main()
