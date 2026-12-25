import unittest
from unittest.mock import patch
from app.services import place_generator as pg


class DocumentarySentenceFallbackTests(unittest.TestCase):

    def test_validator_argument_binding(self):
        place = {
            "name": "Example Heritage Center",
            "summary": (
                "The building was founded by African-American "
                "entrepreneurs in 1920. "
                "The organization financed hundreds of homes "
                "for residents of the surrounding community. "
                "The building hosted educational programs "
                "for local children for several decades."
            ),
            "tags": {}
        }

        with patch.object(
            pg, "_themed_clues", wraps=pg._themed_clues
        ) as validator:
            result = pg._documentary_sentence_clues(
                place, "Black History", set()
            )

        self.assertTrue(validator.called)
        self.assertIsInstance(result, list)

        for call in validator.call_args_list:
            self.assertEqual(
                call.kwargs["theme"], "Black History"
            )
            self.assertIsInstance(call.kwargs["used"], set)
            self.assertIsInstance(call.kwargs["place"], dict)

    def test_empty_documentary_record(self):
        self.assertEqual(
            pg._documentary_sentence_clues(
                {"name": "Example", "tags": {}},
                "Black History", set()
            ),
            []
        )
