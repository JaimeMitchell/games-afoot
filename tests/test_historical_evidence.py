import unittest
from app.services.historical_evidence import (
    prepare, clue_issues, normalize
)

class HistoricalEvidenceTests(unittest.TestCase):

    def test_address_normalization(self):
        self.assertEqual(
            normalize("1728 NE 40 th Avenue"),
            normalize("1728 NE 40th Ave")
        )

    def test_unrelated_property(self):
        p = {
            "name": "Example House",
            "site_location": "100 Main St",
            "documentary_evidence":
                "Another building hosted a community archive. "
                "Example House opened at 100 Main Street in 1980. "
                "A different venue opened at 200 Main Street in 1990."
        }
        result = prepare(p)
        self.assertEqual(len(result["property_evidence"]), 1)

    def test_original_documentation_preserved(self):
        p = {
            "name": "Example Club",
            "documentary_evidence":
                "Example Club supported leather and BDSM culture."
        }
        result = prepare(p)
        self.assertEqual(
            result["raw_documentary_evidence"],
            p["documentary_evidence"]
        )
        self.assertEqual(len(result["property_evidence"]), 1)

    def test_inclusive_historical_evidence(self):
        for subject in (
            "Black civil rights activism",
            "women's reproductive rights",
            "lesbian sexual liberation",
            "gay bathhouse culture",
            "transgender healthcare",
            "leather and BDSM communities",
        ):
            p = {
                "name": "Example House",
                "documentary_evidence":
                    f"Example House became a center for {subject}."
            }
            self.assertTrue(prepare(p)["property_evidence"])

    def test_address_leak(self):
        p = {"site_location": "100 Main Street"}
        self.assertTrue(
            clue_issues(p, "This venue opened at 100 Main St.")
        )

    def test_page_furniture(self):
        self.assertTrue(
            clue_issues({}, "View full size image of the building")
        )
