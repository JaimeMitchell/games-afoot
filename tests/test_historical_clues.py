import unittest
from app.services.historical_clues import select

class HistoricalClueTests(unittest.TestCase):

    def test_preservation_filler(self):
        p = {
            "name": "Example House",
            "attributed_evidence": [
                "As part of the project, three historic "
                "properties were nominated in 2024."
            ]
        }
        self.assertFalse(select(p))

    def test_historical_activity(self):
        p = {
            "name": "Example House",
            "attributed_evidence": [
                "In 1987, the building opened as a residential "
                "care facility for people with AIDS."
            ]
        }
        self.assertEqual(len(select(p)), 1)

    def test_acronym_disclosure(self):
        p = {
            "name": "Example Women Theatre Company",
            "attributed_evidence": [
                "EWTC performed plays about lesbian "
                "experiences throughout the 1980s."
            ]
        }
        self.assertFalse(select(p))

    def test_inclusive_history(self):
        for subject in (
            "Black civil rights activism",
            "women's reproductive rights",
            "lesbian sexual liberation",
            "gay bathhouse culture",
            "transgender healthcare",
            "leather and BDSM culture",
        ):
            p = {
                "name": "Example House",
                "attributed_evidence": [
                    f"The building hosted community "
                    f"organizations supporting {subject}."
                ]
            }
            self.assertTrue(select(p))

    def test_source_attribution(self):
        p = {
            "name": "Example House",
            "url": "https://example.org/history",
            "attributed_evidence": [
                "The building housed a community "
                "organization founded by women in 1979."
            ]
        }
        self.assertEqual(
            select(p)[0]["source_url"], p["url"]
        )
