import unittest
from app.services.historical_rewriting import build_records

class EvidenceIsolationTests(unittest.TestCase):

    def test_disputed_evidence_not_sent(self):
        place = {
            "name": "Example Venue",
            "attributed_evidence": ["Verified property history."],
            "structured_matches": [
                {"text": "History belonging to another property."}
            ]
        }

        record = build_records([place])[0]

        self.assertEqual(
            record["passages"],
            [{"id": 0, "text": "Verified property history."}]
        )

    def test_missing_attribution_not_bypassed(self):
        place = {
            "name": "Former Example Venue",
            "structured_matches": [
                {"text": "History of the current location."}
            ]
        }

        self.assertEqual(
            build_records([place])[0]["passages"], []
        )
