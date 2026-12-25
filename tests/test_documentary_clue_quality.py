import unittest
from unittest.mock import patch
from app.services import place_generator as pg


class DocumentaryClueQualityTests(unittest.TestCase):

    def test_repeated_short_facts(self):
        self.assertFalse(pg._distinct_facts([
            "It is a historic building and former motel in Birmingham, Alabama.",
            "Motel and historical place in Birmingham, Alabama, United States."
        ]))

    def test_distinct_historical_facts(self):
        self.assertTrue(pg._distinct_facts([
            "The venue opened in 1920.",
            "African-American musicians performed here.",
            "A renovation installed 1300 seats."
        ]))

    def test_abbreviated_answer(self):
        place = {
            "name": "Example Theatre",
            "summary": "The Example hosted concerts.",
            "tags": {}
        }

        result = pg._mask_generated_answer(
            "The city purchased the Example in 1990.",
            place
        )

        self.assertNotIn("Example", result)

    def test_shortened_motel_name(self):
        place = {
            "name": "A.G. Example Motel",
            "summary": "The motel opened in 1950.",
            "tags": {}
        }

        result = pg._mask_generated_answer(
            "Example Motel opened in 1950.", place
        )

        self.assertNotIn("Example", result)

    def test_unrelated_person_preserved(self):
        place = {
            "name": "Example Theatre",
            "summary": "The theater opened in 1920.",
            "tags": {}
        }

        result = pg._mask_generated_answer(
            "George Example performed here.", place
        )

        self.assertIn("George Example", result)

    def test_no_unproductive_combinations(self):
        place = {
            "name": "Example Building",
            "summary": (
                "The structure was constructed in 1920. "
                "The exterior was made from local stone. "
                "The roof was replaced several years later."
            ),
            "tags": {}
        }

        with patch.object(pg, "_themed_clues") as validate:
            result = pg._documentary_sentence_clues(
                place, "Black History", set()
            )

        self.assertEqual(result, [])
        validate.assert_not_called()
