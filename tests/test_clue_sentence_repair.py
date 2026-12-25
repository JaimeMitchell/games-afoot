import unittest
from app.services.place_generator import _mask_generated_answer


class TestSentenceRepair(unittest.TestCase):
    def test_actual_kingston_failure(self):
        text = (
            "About | it About it is the third in a string "
            "of three bars that have resided in Midtown "
            "Kingston over the last nearly 90 years."
        )
        result = _mask_generated_answer(
            text, {"name": "Unicorn Bar"}
        )
        self.assertEqual(
            result,
            "it is the third in a string of three bars "
            "that have resided in Midtown Kingston "
            "over the last nearly 90 years."
        )

    def test_preserve_historical_content(self):
        text = "The building was renovated in 1840."
        self.assertEqual(
            _mask_generated_answer(
                text, {"name": "Unicorn Bar"}
            ),
            text
        )
