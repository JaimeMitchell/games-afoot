import unittest
from app.services.historical_records import (
    evidence_record, merge_records, property_passages
)

class HistoricalRecordTests(unittest.TestCase):

    def setUp(self):
        self.place = {
            "public_id": "property-one",
            "site_location": "100 Main Street"
        }
        self.url = "https://example.org/history"

    def test_stable_identity(self):
        a = evidence_record(
            self.place, "Historical fact.",
            self.url, "property"
        )
        b = evidence_record(
            self.place, "Historical fact.",
            self.url, "property"
        )
        self.assertEqual(a, b)
        self.assertEqual(len(merge_records([a], [b])), 1)

    def test_relocated_property_isolation(self):
        other = {
            "public_id": "property-two",
            "site_location": "200 Main Street"
        }
        record = evidence_record(
            other, "History of the second location.",
            self.url, "property"
        )
        self.place["historical_evidence"] = [record]
        self.assertFalse(property_passages(self.place))

    def test_organization_history_preserved(self):
        record = evidence_record(
            self.place, "Organization history.",
            self.url, "organization"
        )
        self.place["historical_evidence"] = [record]
        self.assertFalse(property_passages(self.place))
        self.assertEqual(len(merge_records([record])), 1)

    def test_inclusive_documentation(self):
        for subject in (
            "Leather and BDSM culture",
            "Black liberation",
            "Lesbian sexuality",
            "Reproductive rights",
            "Transgender healthcare",
            "Sexual liberation"
        ):
            record = evidence_record(
                self.place, subject,
                self.url, "property"
            )
            self.place["historical_evidence"] = [record]
            self.assertEqual(
                property_passages(self.place), [subject]
            )
