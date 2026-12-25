import unittest
from unittest.mock import patch
from app.services import website_research as wr


class LinkedHistoryResearchTests(unittest.TestCase):

    def test_discovers_and_fetches_actual_link(self):
        html = '<a href="/document-123">Our History</a>'

        with patch.object(
            wr, "fetch", side_effect=[html, "Historical text"]
        ) as fetch, patch.object(
            wr, "documentary_text",
            return_value="The organization was founded in 1920."
        ):
            result = wr.research_linked_history(
                "https://example.org/", "Example"
            )

        self.assertEqual(len(result), 1)
        self.assertEqual(
            result[0]["website_evidence_url"],
            "https://example.org/document-123"
        )
        self.assertEqual(fetch.call_count, 2)

    def test_no_documentary_links(self):
        with patch.object(
            wr, "fetch",
            return_value='<a href="/shop">Shop</a>'
        ) as fetch:
            self.assertEqual(
                wr.research_linked_history(
                    "https://example.org/", "Example"
                ), []
            )
        self.assertEqual(fetch.call_count, 1)

    def test_provider_failure(self):
        with patch.object(wr, "fetch", side_effect=TimeoutError):
            self.assertEqual(
                wr.research_linked_history(
                    "https://example.org/", "Example"
                ), []
            )
