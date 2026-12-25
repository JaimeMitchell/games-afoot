import unittest
from app.services.place_generator import _usable_hint


class TestClueFooterFilter(unittest.TestCase):
    def test_design_credit(self):
        self.assertFalse(_usable_hint(
            "Site designed by Marissa Carroll and built by Kristoff Lalicki."
        ))

    def test_newsletter(self):
        self.assertFalse(_usable_hint(
            "Stay informed. Get updates about shows and special announcements."
        ))

    def test_preserve_historical_clue(self):
        self.assertTrue(_usable_hint(
            "The building was originally used as a roller rink and concert hall."
        ))
