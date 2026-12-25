import unittest
from unittest.mock import patch
from app.services import discovery_fallback as d


class MultipleDiscoveryLeadTests(unittest.TestCase):

    @patch("time.sleep")
    def test_multiple_missing_places(self, sleep):
        def lookup(name, area):
            return [{"name": name, "public_id": name}]

        with patch.object(d, "photon", side_effect=lookup):
            rows = d.verify_names(
                ["Community Hall", "Historic House",
                 "Independent Theatre"],
                "Example City", []
            )

        self.assertEqual(len(rows), 3)

    @patch("time.sleep")
    def test_invalid_response_preserves_discoveries(self, sleep):
        responses = [
            [{"public_id": "first"}],
            ValueError("Invalid response"),
            [{"public_id": "third"}]
        ]

        with patch.object(d, "wiki_search",
                          side_effect=responses):
            rows = d.search_queries(
                d.wiki_search,
                ["first", "second", "third"],
                "Example City"
            )

        self.assertEqual(
            {r["public_id"] for r in rows},
            {"first", "third"}
        )

    @patch("time.sleep")
    def test_unverified_names_are_not_accepted(self, sleep):
        with patch.object(d, "photon", return_value=[
            {"name": "Unrelated Business"}
        ]):
            rows = d.verify_names(
                ["Historic House"], "Example City", []
            )

        self.assertEqual(rows, [])
