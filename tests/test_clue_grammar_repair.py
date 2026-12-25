import unittest
from app.services.place_generator import _mask_generated_answer


class TestClueGrammarRepair(unittest.TestCase):
    def setUp(self):
        self.place = {"name": "Unicorn Bar"}

    def test_reopening(self):
        result = _mask_generated_answer(
            "The space reopened as Unicorn Bar in 2024.",
            self.place,
        )
        self.assertEqual(
            result, "The space reopened as a bar in 2024."
        )

    def test_navigation_prefix(self):
        result = _mask_generated_answer(
            "About | About Unicorn Bar opened in 2024.",
            self.place,
        )
        self.assertEqual(result, "It opened in 2024.")

    def test_preserve_previous_venue(self):
        text = "The Beverly Lounge closed in 2020."
        self.assertEqual(
            _mask_generated_answer(text, self.place), text
        )
