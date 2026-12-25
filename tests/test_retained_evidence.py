
import unittest
from app.services import themes
from app.services import place_generator as g


class RetainedEvidenceTests(unittest.TestCase):

    def test_historical_representation(self):
        cases = [
            ("black history", "African American civil rights organizers met here."),
            ("women's history", "Women organized a suffrage campaign here."),
            ("lgbt history", "LGBT community organizations held meetings here."),
        ]

        for theme, text in cases:
            with self.subTest(theme=theme):
                place = {
                    "name": "Community Hall",
                    "summary": "A historic meeting hall.",
                    "tags": {},
                    "evidence_sources": [
                        {"summary": text, "source": "test"}
                    ]
                }

                self.assertTrue(themes.evidence(place, theme))
                self.assertIn(text, g._grounded_facts(place))

    def test_duplicate_evidence(self):
        entry = {"summary": "A documented historical account."}
        place = {"evidence_sources": [entry, entry]}
        self.assertEqual(len(themes.retained_text(place)), 1)

    def test_unrelated_evidence(self):
        place = {
            "name": "Community Hall",
            "tags": {},
            "evidence_sources": [
                {"summary": "The building has a brick exterior."}
            ]
        }
        for theme in ("black history", "women's history", "lgbt history"):
            self.assertFalse(themes.evidence(place, theme))
