import unittest
from copy import deepcopy

from app.services.discovery_fallback import merge_public_evidence
from app.services import themes


class ContextualPersistenceTests(unittest.TestCase):

    def setUp(self):
        self.existing = {
            "name": "Historic community building",
            "latitude": 42.1,
            "longitude": -76.1,
            "summary": "Original catalog description.",
            "source": "wikipedia",
            "public_id": "wikipedia/123"
        }

        self.incoming = {
            **self.existing,
            "evidence_sources": [{
                "kind": "full_article",
                "source": "wikipedia",
                "public_id": "wikipedia/123",
                "url": "https://en.wikipedia.org/?curid=123",
                "summary": (
                    "The building housed an African American "
                    "community organization and a women's "
                    "rights organization."
                ),
                "license": "CC-BY-SA-4.0"
            }]
        }

    def test_new_context_is_retained(self):
        result = merge_public_evidence(
            self.existing, self.incoming
        )
        self.assertIn(
            self.incoming["evidence_sources"][0],
            result["evidence_sources"]
        )

    def test_existing_fields_preserved(self):
        incoming = {
            **self.incoming,
            "latitude": 0,
            "longitude": 0,
            "summary": "Replacement description."
        }

        result = merge_public_evidence(
            self.existing, incoming
        )

        for key, value in self.existing.items():
            self.assertEqual(result[key], value)

    def test_repeated_merge_is_idempotent(self):
        first = merge_public_evidence(
            self.existing, self.incoming
        )
        second = merge_public_evidence(
            first, self.incoming
        )
        self.assertEqual(first, second)

    def test_multiple_themes_survive_merge(self):
        result = merge_public_evidence(
            self.existing, self.incoming
        )
        self.assertTrue(themes.evidence(result, "black history"))
        self.assertTrue(themes.evidence(result, "women's history"))

    def test_private_metadata_not_in_evidence(self):
        incoming = deepcopy(self.incoming)
        incoming["evidence_sources"][0].update({
            "player_id": "private",
            "player_location": [42, -76],
            "route": [1, 2, 3],
            "search": "private"
        })

        result = merge_public_evidence(
            self.existing, incoming
        )

        for entry in result["evidence_sources"]:
            for key in ("player_id", "player_location", "route", "search"):
                self.assertNotIn(key, entry)

    def test_inputs_are_not_mutated(self):
        before = deepcopy(self.incoming)
        merge_public_evidence(self.existing, self.incoming)
        self.assertEqual(before, self.incoming)

    def test_existing_evidence_survives_provider_failure(self):
        first = merge_public_evidence(
            self.existing, self.incoming
        )
        second = merge_public_evidence(first, self.existing)
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
