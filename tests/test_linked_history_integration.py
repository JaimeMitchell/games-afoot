import time
import unittest
from unittest.mock import Mock, patch
from app.services import website_research as wr


class LinkedHistoryIntegrationTests(unittest.TestCase):

    def test_secondary_research_integrated(self):
        place = {
            "name": "Example Center",
            "website": "https://example.org",
            "summary": "Existing documented information.",
            "tags": {}
        }

        evidence = {
            "documentary_evidence":
                "The organization was founded in 1920.",
            "website_evidence_url":
                "https://example.org/history"
        }

        cache = Mock()
        cache.exchange.return_value = {}

        def settled(jobs, timeout, ttl=0, pool=None):
            return {k: job() for k, job in jobs.items()}

        with patch.object(
            wr, "research", return_value={}
        ), patch.object(
            wr, "research_linked_history",
            return_value=[evidence]
        ) as linked:
            wr.enrich(
                [place], settled, cache,
                time.monotonic()+10
            )

        linked.assert_called_once()
        self.assertEqual(
            place["documentary_evidence"],
            evidence["documentary_evidence"]
        )
        self.assertIn(
            "Existing documented information.",
            place["summary"]
        )

    def test_existing_research_not_repeated(self):
        place = {
            "name": "Example Center",
            "website": "https://example.org",
            "tags": {}
        }

        cache = Mock()
        cache.exchange.return_value = {}

        def settled(jobs, timeout, ttl=0, pool=None):
            return {k: job() for k, job in jobs.items()}

        with patch.object(
            wr, "research",
            return_value={"documentary_evidence": "Founded in 1920."}
        ), patch.object(
            wr, "research_linked_history"
        ) as linked:
            wr.enrich(
                [place], settled, cache,
                time.monotonic()+10
            )

        linked.assert_not_called()

    def test_expired_deadline(self):
        with patch.object(wr, "research") as primary, \
             patch.object(wr, "research_linked_history") as secondary:
            wr.enrich(
                [{
                    "name": "Example",
                    "website": "https://example.org"
                }],
                Mock(), Mock(), time.monotonic()-1
            )

        primary.assert_not_called()
        secondary.assert_not_called()
