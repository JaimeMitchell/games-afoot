import time
import unittest
from unittest.mock import Mock, patch

from app.services import website_research as wr
from app.services.discovery_fallback import merge_public_evidence


class ResearchIntegrityTests(unittest.TestCase):

    def test_invalid_research_payloads(self):
        for value in (
            None, "", "invalid", [], 42,
            {"documentary_evidence": []},
            {"documentary_evidence": ""}
        ):
            with self.subTest(value=value):
                self.assertFalse(
                    wr._valid_research_record(value)
                )

    def test_malformed_secondary_response(self):
        place = {
            "name": "Example Center",
            "website": "https://example.org",
            "summary": "Existing public evidence.",
            "tags": {}
        }

        cache = Mock()
        cache.exchange.return_value = {}

        def settled(jobs, timeout, ttl=0, pool=None):
            return {k: job() for k, job in jobs.items()}

        with patch.object(wr, "research", return_value="bad"), \
             patch.object(
                 wr, "research_linked_history",
                 return_value=["bad", None, 42, {
                     "documentary_evidence":
                         "The center was founded in 1920.",
                     "website_evidence_url":
                         "https://example.org/history"
                 }]
             ):
            wr.enrich(
                [place], settled, cache,
                time.monotonic()+10
            )

        self.assertEqual(
            place["documentary_evidence"],
            "The center was founded in 1920."
        )

    def test_documentary_evidence_retained(self):
        old = {
            "name": "Example Center",
            "summary": "Existing account."
        }

        new = {
            "documentary_evidence":
                "The center was founded by Black women in 1920.",
            "website_evidence_url":
                "https://example.org/history"
        }

        result = merge_public_evidence(old, new)

        self.assertEqual(result["summary"], old["summary"])
        self.assertEqual(
            result["documentary_evidence"],
            new["documentary_evidence"]
        )
        self.assertTrue(any(
            e.get("documentary_evidence") ==
            new["documentary_evidence"]
            for e in result["evidence_sources"]
        ))

    def test_inclusive_documentary_evidence(self):
        for text in (
            "The leather club organized a sexual liberation event.",
            "Black women founded the community center.",
            "The organization advocated for reproductive rights.",
            "The venue hosted the local BDSM community."
        ):
            self.assertTrue(wr._valid_research_record({
                "documentary_evidence": text
            }))
