import unittest
from unittest.mock import patch
from copy import deepcopy

from app.services import discovery_fallback as df


class NestedDocumentaryRecoveryTests(unittest.TestCase):

    def test_nested_article_recovery(self):
        record = {
            "name": "Example historic venue",
            "evidence_sources": [{
                "source": "wikipedia",
                "public_id": "wikipedia/12345",
                "url": "https://en.wikipedia.org/?curid=12345"
            }]
        }

        original = deepcopy(record)

        evidence = {
            "text": "The venue opened in 1920.",
            "url": "https://en.wikipedia.org/?curid=12345",
            "attribution": "Wikipedia contributors",
            "license": "CC-BY-SA-4.0"
        }

        with patch.object(
            df, "article_evidence", return_value=evidence
        ) as fetch:
            result = df.enrich_article_records([record])
            fetch.assert_called_once_with("12345")

        self.assertEqual(
            result[0]["evidence_sources"][0],
            original["evidence_sources"][0]
        )
        self.assertEqual(
            result[0]["evidence_sources"][-1]["kind"],
            "full_article"
        )

    def test_conflicting_nested_identities(self):
        record = {
            "name": "Example venue",
            "evidence_sources": [
                {"public_id": "wikipedia/12345"},
                {"public_id": "wikipedia/67890"}
            ]
        }

        with patch.object(df, "article_evidence") as fetch:
            df.enrich_article_records([record])
            fetch.assert_not_called()

    def test_duplicate_nested_identity(self):
        record = {
            "name": "Example venue",
            "evidence_sources": [
                {"public_id": "wikipedia/12345"},
                {"url": "https://en.wikipedia.org/?curid=12345"}
            ]
        }

        with patch.object(
            df, "article_evidence", return_value=None
        ) as fetch:
            df.enrich_article_records([record])
            fetch.assert_called_once_with("12345")

    def test_existing_full_article_not_refetched(self):
        record = {
            "name": "Example venue",
            "evidence_sources": [{
                "public_id": "wikipedia/12345",
                "kind": "full_article",
                "summary": "Existing historical account."
            }]
        }

        with patch.object(df, "article_evidence") as fetch:
            df.enrich_article_records([record])
            fetch.assert_not_called()
