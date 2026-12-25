"""Offline unit tests for multi-source documentary evidence recovery."""

import importlib.util
from pathlib import Path
import unittest

try:
    from app.services import evidence_recovery as er
    from app.services import fact_pipeline as fp
except ModuleNotFoundError:
    def _load(name):
        p = Path(__file__).resolve().parent.parent / "app" / "services" / f"{name}.py"
        spec = importlib.util.spec_from_file_location(name, p)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    er = _load("evidence_recovery")
    fp = _load("fact_pipeline")


class EvidenceRecoveryTests(unittest.TestCase):

    def test_nps_index_match_is_tagged_as_registry_metadata_only(self):
        nps = {
            "88000440": {
                "Property Name": "Camino del Monte Sol Historic District",
                "City": "Santa Fe",
                "State": "NEW MEXICO",
                "Street & Number": "Camino del Monte Sol",
                "Area of Significance": "ART; ARCHITECTURE",
                "Status": "Listed",
            }
        }
        place = {"name": "Camino del Monte Sol Historic District", "city": "Santa Fe", "state": "New Mexico"}
        hit = er.match_nps_record(place, nps)
        self.assertIsNotNone(hit)
        self.assertEqual(hit["ref"], "88000440")
        self.assertEqual(hit["scope"], "registry_metadata")

    def test_html_extraction_keeps_property_passages_and_skips_boilerplate(self):
        html = """
        <html><body>
          <nav>Jump to content Menu Home</nav>
          <h2>Other Fire Station</h2>
          <p>The unrelated fire station on Main Avenue was built in 1902 for another district.</p>
          <h2>Kakaako Fire Station</h2>
          <p>Kakaako Fire Station opened in 1928 to serve the waterfront community of Honolulu.</p>
          <p>The two-story Spanish Mission Revival structure featured stucco walls and a tile roof.</p>
          <footer>Copyright 2026 All rights reserved</footer>
        </body></html>
        """
        passages = er.extract_property_passages_from_html(
            html,
            {"name": "Kakaako Fire Station", "site_location": "502 South Street"},
        )
        joined = " ".join(passages)
        self.assertIn("1928", joined)
        self.assertNotIn("1902", joined)
        self.assertNotIn("Copyright", joined)
        self.assertNotIn("Jump to content", joined)

    def test_wikipedia_recovery_uses_curid_and_strips_references(self):
        def fake_json(url, timeout):
            return {
                "query": {
                    "pages": {
                        "61358153": {
                            "pageid": 61358153,
                            "title": "Alabama Penny Savings Bank",
                            "extract": (
                                "Alabama Penny Savings Bank was founded in 1890 as the first Black-owned bank in Alabama.\n"
                                "== References ==\n1. Some footnote."
                            ),
                        }
                    }
                }
            }

        doc = er.recover_wikipedia_article(
            {"name": "Alabama Penny Savings Bank", "source_url": "https://en.wikipedia.org/?curid=61358153"},
            fetch_json=fake_json,
        )
        self.assertIsNotNone(doc)
        self.assertIn("1890", doc["passage"])
        self.assertNotIn("footnote", doc["passage"])

    def test_wikipedia_search_rejects_far_coordinates(self):
        def fake_json(url, timeout):
            return {
                "query": {
                    "pages": {
                        "999": {
                            "pageid": 999,
                            "title": "Example Hall",
                            "extract": "Example Hall is located far away in another city.",
                            "coordinates": [{"lat": 34.05, "lon": -118.24}],
                        }
                    }
                }
            }

        doc = er.recover_wikipedia_article(
            {"name": "Example Hall", "city": "Detroit", "latitude": 42.33, "longitude": -83.04},
            fetch_json=fake_json,
        )
        self.assertIsNone(doc)

    def test_end_to_end_recovery_feeds_fact_pipeline_without_dropping_location(self):
        def fake_json(url, timeout):
            if "wbsearchentities" in url:
                return {"search": [{"id": "Q123", "label": "Juneau-Douglas City Museum", "description": "museum in Juneau"}]}
            if "wbgetentities" in url:
                return {
                    "entities": {
                        "Q123": {
                            "aliases": {"en": [{"value": "City Museum"}]},
                            "descriptions": {"en": {"value": "museum in Juneau, Alaska"}},
                            "claims": {"P856": [{"mainsnak": {"datavalue": {"value": "https://example.org/museum"}}}]},
                            "sitelinks": {"enwiki": {"title": "Juneau-Douglas City Museum"}},
                        }
                    }
                }
            if "en.wikipedia.org" in url:
                return {
                    "query": {
                        "pages": {
                            "42": {
                                "pageid": 42,
                                "title": "Juneau-Douglas City Museum",
                                "extract": (
                                    "The building served the city as its library until the 1980s, when it was repurposed to house the city museum. "
                                    "It is a two-story Classical Revival structure built out of concrete with red marble trim elements. "
                                    "This projecting section is flanked by banks of five metal-framed awning windows."
                                ),
                            }
                        }
                    }
                }
            if "loc.gov" in url:
                return {"results": []}
            return {}

        def fake_text(url, timeout):
            return "<html><body><p>Juneau-Douglas City Museum opened as a museum after serving as the community library.</p></body></html>"

        place = {"name": "Juneau-Douglas City Museum", "city": "Juneau", "state": "Alaska"}
        recovered = er.recover_evidence_for_place(place, fetch_json=fake_json, fetch_text=fake_text)
        self.assertTrue(recovered["has_narrative_evidence"])
        self.assertIn("City Museum", recovered["aliases"])

        res = fp.build_verified_clues(recovered, theme="Hidden History")
        self.assertTrue(res["location_retained"])
        self.assertEqual(res["status"], "complete_verified", res)
        self.assertTrue(res["validation"]["valid"])


if __name__ == "__main__":
    unittest.main()
