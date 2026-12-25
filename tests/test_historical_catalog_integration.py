import unittest
from app.services.discovery_fallback import merge_public_evidence
from app.services.historical_records import evidence_record
from app.services.historical_rewriting import build_records

class HistoricalCatalogIntegrationTests(unittest.TestCase):

    def setUp(self):
        self.place = {
            "public_id": "example-property",
            "name": "Example Building",
            "site_location": "100 Main Street"
        }
        self.url = "https://example.org/history"

    def record(self, passage, scope="property"):
        return evidence_record(
            self.place, passage, self.url, scope
        )

    def test_merge_preserves_both_sources(self):
        a = self.record("Documented women's history.")
        b = self.record("Documented Black history.")

        result = merge_public_evidence(
            {**self.place, "historical_evidence": [a]},
            {**self.place, "historical_evidence": [b]}
        )

        self.assertEqual(
            result["historical_evidence"], [a, b]
        )

    def test_merge_is_idempotent(self):
        p = {
            **self.place,
            "historical_evidence": [
                self.record("Documented leather culture.")
            ]
        }

        result = merge_public_evidence(p, p)
        self.assertEqual(len(result["historical_evidence"]), 1)

    def test_aliases_preserved(self):
        result = merge_public_evidence(
            {**self.place, "aliases": ["Original Name"]},
            {**self.place, "aliases": ["Later Name"]}
        )

        self.assertEqual(
            result["aliases"],
            ["Original Name", "Later Name"]
        )

    def test_structured_evidence_used_for_rewriting(self):
        p = {
            **self.place,
            "historical_evidence": [
                self.record("Documented lesbian theater history."),
                self.record("Unresolved attribution.", "review")
            ],
            "attributed_evidence": ["Unverified fallback."]
        }

        self.assertEqual(
            build_records([p])[0]["passages"],
            [{"id": 0, "text": "Documented lesbian theater history."}]
        )

    def test_review_evidence_cannot_bypass_attribution(self):
        p = {
            **self.place,
            "historical_evidence": [
                self.record("Unresolved attribution.", "review")
            ],
            "attributed_evidence": ["Unverified fallback."]
        }

        self.assertEqual(
            build_records([p])[0]["passages"], []
        )
