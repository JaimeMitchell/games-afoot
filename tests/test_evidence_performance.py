import unittest
from unittest.mock import patch

from app.services import place_generator as pg


class EvidencePerformanceTests(unittest.TestCase):

    def test_repeated_evidence_reused(self):
        place = {"name": "Historical Center"}
        token = pg._evidence_context.set({})

        try:
            with patch.object(
                pg, "_grounded_facts_uncached",
                return_value="Documented historical evidence"
            ) as build:
                for _ in range(1000):
                    self.assertEqual(
                        pg._grounded_facts(place),
                        "Documented historical evidence"
                    )

                self.assertEqual(build.call_count, 1)
        finally:
            pg._evidence_context.reset(token)

    def test_distinct_records_remain_distinct(self):
        token = pg._evidence_context.set({})

        try:
            with patch.object(
                pg, "_grounded_facts_uncached",
                side_effect=lambda p: p["summary"]
            ):
                self.assertEqual(
                    pg._grounded_facts({"summary": "First"}),
                    "First"
                )
                self.assertEqual(
                    pg._grounded_facts({"summary": "Second"}),
                    "Second"
                )
        finally:
            pg._evidence_context.reset(token)

    def test_cache_reset_after_generation(self):
        with patch.object(
            pg, "_source_clues_uncached",
            side_effect=RuntimeError("test")
        ):
            with self.assertRaises(RuntimeError):
                pg._source_clues({}, "Hidden History", set())

        self.assertIsNone(pg._evidence_context.get())
