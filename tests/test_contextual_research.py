import unittest
from unittest.mock import patch
from copy import deepcopy

from app.services import discovery_fallback as d
from app.services import themes


class ContextualResearchTests(unittest.TestCase):

    def record(self, page_id=123):
        return {
            "name": "Historic community building",
            "public_id": f"wikipedia/{page_id}",
            "source": "wikipedia",
            "latitude": 42.1,
            "longitude": -76.1,
            "summary": "A historic building."
        }

    def article(self, page_id):
        return {
            "text": (
                "The building housed an African American "
                "community organization and a women's "
                "rights organization.\n\n"
                "== References ==\nReference material."
            ),
            "url": f"https://en.wikipedia.org/?curid={page_id}",
            "attribution": "Wikipedia contributors",
            "license": "CC-BY-SA-4.0"
        }

    def test_contextual_evidence_supports_multiple_themes(self):
        row = self.record()
        with patch.object(d, "article_evidence",
                          side_effect=self.article):
            d.enrich_article_records([row])

        self.assertTrue(themes.evidence(row, "black history"))
        self.assertTrue(themes.evidence(row, "women's history"))
        self.assertEqual(row["summary"], "A historic building.")

    def test_source_provenance_retained(self):
        row = self.record()
        with patch.object(d, "article_evidence",
                          side_effect=self.article):
            d.enrich_article_records([row])

        evidence = row["evidence_sources"][0]
        self.assertEqual(evidence["source"], "wikipedia")
        self.assertEqual(evidence["public_id"], "wikipedia/123")
        self.assertEqual(evidence["license"], "CC-BY-SA-4.0")
        self.assertNotIn("Reference material", evidence["summary"])

    def test_research_is_idempotent(self):
        row = self.record()
        with patch.object(d, "article_evidence",
                          side_effect=self.article) as provider:
            d.enrich_article_records([row])
            d.enrich_article_records([row])

        self.assertEqual(provider.call_count, 1)
        self.assertEqual(len(row["evidence_sources"]), 1)

    def test_provider_failure_preserves_location(self):
        row = self.record()
        original = deepcopy(row)

        with patch.object(d, "article_evidence",
                          side_effect=TimeoutError):
            d.enrich_article_records([row])

        self.assertEqual(row, original)

    def test_duplicate_page_researched_once(self):
        rows = [self.record(), self.record()]
        with patch.object(d, "article_evidence",
                          side_effect=self.article) as provider:
            d.enrich_article_records(rows)

        self.assertEqual(provider.call_count, 1)
        self.assertEqual(
            rows[0]["evidence_sources"],
            rows[1]["evidence_sources"]
        )

    def test_research_budget_limits_requests(self):
        rows = [self.record(i) for i in range(1, 11)]
        with patch.object(d, "article_evidence",
                          side_effect=self.article) as provider:
            d.enrich_article_records(rows, max_pages=3)

        self.assertEqual(provider.call_count, 3)
        self.assertEqual(len(rows), 10)

    def test_empty_article_does_not_create_evidence(self):
        row = self.record()
        with patch.object(d, "article_evidence",
                          return_value={"text": ""}):
            d.enrich_article_records([row])

        self.assertFalse(row.get("evidence_sources"))


if __name__ == "__main__":
    unittest.main()
