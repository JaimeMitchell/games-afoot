import unittest
from unittest.mock import patch
from app.services import discovery_fallback as d


class ResearchAllocationTests(unittest.TestCase):

    def test_all_subject_queries_are_processed(self):
        queries = ["one", "two", "three", "four"]
        calls = []

        def provider(query, area):
            calls.append(query)
            return [{"public_id": query}]

        with patch("time.sleep"):
            rows = d.search_queries(provider, queries, "Test city")

        self.assertEqual(calls, queries)
        self.assertEqual(len(rows), 4)

    def test_specific_site_prioritized_over_city(self):
        records = [
            {
                "name": "Example City",
                "description": "City in New York, United States",
                "public_id": "wikipedia/1"
            },
            {
                "name": "Historic Residence",
                "description": "Historic house in New York",
                "public_id": "wikipedia/2"
            }
        ]

        with patch.object(d, "article_evidence", return_value=None) as fetch:
            d.enrich_article_records(records, budget=3, max_pages=1)

        fetch.assert_called_once_with("2")
        self.assertEqual(len(records), 2)

    def test_ai_lead_prioritized_without_asserting_relevance(self):
        records = [
            {"name": "Building", "public_id": "wikipedia/1"},
            {
                "name": "Community Center",
                "public_id": "wikipedia/2",
                "_research_suggested": True
            }
        ]

        with patch.object(d, "article_evidence", return_value=None) as fetch:
            d.enrich_article_records(records, budget=3, max_pages=1)

        fetch.assert_called_once_with("2")
        self.assertNotIn("evidence_sources", records[1])


if __name__ == "__main__":
    unittest.main()
