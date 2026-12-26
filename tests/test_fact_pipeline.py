"""Positive and negative tests for structured fact extraction, composition, and validation."""

import importlib.util
import json
from pathlib import Path
import unittest

try:
    from app.services import fact_pipeline as fp
except ModuleNotFoundError:
    _mod_path = Path(__file__).resolve().parent.parent / "app" / "services" / "fact_pipeline.py"
    _spec = importlib.util.spec_from_file_location("fact_pipeline", _mod_path)
    fp = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(fp)


class FactPipelineTests(unittest.TestCase):

    def setUp(self):
        self.bank = {
            "name": "Alabama Penny Savings Bank",
            "site_location": "310 18th Street North",
            "aliases": ["Pythian Temple", "Penny Savings Bank"],
            "source_url": "https://en.wikipedia.org/?curid=61358153",
            "evidence": [
                "Alabama Penny Savings Bank was the first black-owned bank in Alabama and financed construction of homes and churches for thousands of local black citizens.",
                "The bank was founded in 1890 and was the second largest black bank in the United States in 1907.",
                "Robinson was also general manager of The Emancipator newspaper. == Architecture == The bank building is a six-story Commercial style building with a buff-colored brick exterior. It has four vertical piers and a projecting cornice.",
                "The bank building was constructed in 1913.",
            ],
        }

    def test_bank_separates_founding_from_construction_and_rejects_newspaper(self):
        facts = fp.extract_facts(self.bank, theme="Black History")

        # Robinson's newspaper role must NOT be clue-eligible
        robinson_facts = [f for f in facts if "emancipator" in f["clause"].casefold()]
        self.assertTrue(robinson_facts, "Expected Robinson sentence to be tracked in facts")
        for f in robinson_facts:
            self.assertEqual(f["attribution_scope"], "unrelated_person")
            self.assertFalse(f["clue_eligible"])

        # Founding (1890) and construction (1913) must have distinct relationships and years
        founded = [f for f in facts if f["relationship"] == "founded" and f["year"] == 1890]
        constructed = [f for f in facts if f["relationship"] == "constructed" and f["year"] == 1913]
        self.assertTrue(founded)
        self.assertTrue(constructed)
        self.assertEqual(founded[0]["subject"], "bank_institution")
        self.assertEqual(constructed[0]["subject"], "bank_building")

        # Architectural description must NOT be flagged current_feature_verified
        arch = [f for f in facts if f["category"] == "architectural_history" and "brick" in f["clause"].casefold()]
        self.assertTrue(arch)
        self.assertFalse(arch[0]["current_feature_verified"])

    def test_bank_produces_three_verified_clues_and_nudge(self):
        res = fp.build_verified_clues(self.bank, theme="Black History")
        self.assertEqual(res["status"], "complete_verified", res)
        self.assertTrue(res["location_retained"])
        self.assertEqual(len(res["clues"]), 3)
        self.assertTrue(res["validation"]["valid"], res["validation"])
        self.assertTrue(res["final_nudge"])
        for clue in res["clues"]:
            self.assertLessEqual(len(clue.split()), 40)
            self.assertNotIn("Alabama Penny Savings Bank", clue)
            self.assertNotIn("Pythian Temple", clue)
            self.assertNotIn("310 18th Street", clue)
            self.assertNotIn("Emancipator", clue)
            self.assertNotIn("newspaper", clue.casefold())

    def test_rejects_founding_vs_construction_year_swap(self):
        fact = {
            "subject": "bank_building",
            "relationship": "constructed",
            "attribution_scope": "property",
            "category": "architectural_history",
            "current_feature_verified": False,
            "evidence_quote": "The bank building was constructed in 1913.",
        }
        issues = fp.validate_clue("Founded in 1913, this pioneering bank served local residents.", fact, self.bank)
        self.assertTrue(any(i.startswith("year_relationship_mismatch") for i in issues), issues)

    def test_rejects_bank_newspaper_attribution(self):
        fact = {
            "subject": "bank_institution",
            "relationship": "founded",
            "attribution_scope": "property",
            "category": "institutional",
            "current_feature_verified": False,
            "evidence_quote": "The bank was founded in 1890.",
        }
        issues = fp.validate_clue("This pioneering bank published a local newspaper starting in 1890.", fact, self.bank)
        self.assertIn("unsupported_claim:newspaper", issues)
        self.assertIn("unsupported_claim:published", issues)

    def test_rejects_carver_invented_jazz_legends(self):
        carver = {
            "name": "Carver Theatre",
            "site_location": "322 17th Street North",
            "source_url": "https://en.wikipedia.org/wiki/Birmingham_Civil_Rights_District",
            "evidence": [
                "The Carver Theatre opened in 1941 as a segregated movie house for Black patrons in downtown Birmingham.",
            ],
        }
        fact = fp.extract_facts(carver, "Black History")[0]
        issues = fp.validate_clue("Jazz legends performed on this historic stage in 1941.", fact, carver)
        self.assertIn("unsupported_claim:jazz", issues)

    def test_rejects_district_conflated_with_single_building(self):
        district = {
            "name": "Birmingham Civil Rights District",
            "source_url": "https://en.wikipedia.org/wiki/Birmingham_Civil_Rights_District",
            "evidence": [
                "The Birmingham Civil Rights District is an area of downtown Birmingham, Alabama where several significant events in the Civil Rights Movement of the 1950s and 1960s took place.",
                "The district was designated by the City of Birmingham in 1992 and covers a six-block area.",
            ],
        }
        fact = fp.extract_facts(district, "Black History")[0]
        issues = fp.validate_clue("This single building hosted significant events in the 1950s and 1960s.", fact, district)
        self.assertIn("district_building_conflation", issues)

    def test_rejects_evergreen_cemetery_mayoral_term_as_burial_date(self):
        cemetery = {
            "name": "Evergreen Cemetery",
            "source_url": "https://example.org/evergreen",
            "evidence": [
                "A former mayor who served in office until 1912 is buried in Evergreen Cemetery.",
            ],
        }
        fact = fp.extract_facts(cemetery, "Hidden History")[0]
        issues = fp.validate_clue("A former mayor was buried at this cemetery in 1912.", fact, cemetery)
        self.assertTrue(any("burial_vs_term" in i for i in issues), issues)

    def test_rejects_juneau_museum_invented_glacier_exhibits(self):
        museum = {
            "name": "Juneau-Douglas City Museum",
            "source_url": "https://en.wikipedia.org/wiki/Juneau-Douglas_City_Museum",
            "evidence": [
                "The building served the city as its library until the 1980s, at which time it was repurposed to house the city museum.",
                "It is a two-story Classical Revival structure built out of concrete with red marble trim elements.",
            ],
        }
        fact = fp.extract_facts(museum, "Hidden History")[0]
        issues = fp.validate_clue("This museum displays glacier exhibits inside a former library.", fact, museum)
        self.assertIn("unsupported_claim:glacier", issues)
        self.assertIn("unsupported_claim:exhibit", issues)

    def test_rejects_elizabeth_cady_stanton_house_as_convention_venue(self):
        house = {
            "name": "Elizabeth Cady Stanton House",
            "source_url": "https://example.org/stanton",
            "evidence": [
                "Elizabeth Cady Stanton lived in this house from 1847 to 1862.",
            ],
        }
        fact = fp.extract_facts(house, "Women's History")[0]
        issues = fp.validate_clue("This historic house served as the convention venue in 1848.", fact, house)
        self.assertIn("unsupported_claim:convention", issues)
        self.assertIn("unsupported_year:1848", issues)

    def test_rejects_former_building_presented_as_current(self):
        church = {
            "name": "Holy Trinity Church",
            "source_url": "https://example.org/trinity",
            "evidence": [
                "The original building was destroyed by fire in 1901 and featured steep wooden gables.",
            ],
        }
        facts = fp.extract_facts(church, "Hidden History")
        self.assertTrue(facts)
        self.assertEqual(facts[0]["relationship"], "former_building")
        self.assertFalse(facts[0]["clue_eligible"])
        issues = fp.validate_clue("Today you can still see steep wooden gables on this church.", facts[0], church)
        self.assertIn("former_building_presented_as_current", issues)
        self.assertIn("temporal_overclaim", issues)

    def test_rejects_alias_short_name_and_address_disclosures(self):
        issues = fp.validate_clue(
            "Look for the Pythian Temple at 310 18th Street North.",
            {
                "attribution_scope": "property",
                "category": "historical",
                "current_feature_verified": False,
                "evidence_quote": "Look for the building.",
            },
            self.bank,
        )
        self.assertTrue(any(i.startswith("answer_disclosed:Pythian Temple") for i in issues), issues)
        self.assertIn("address_disclosed", issues)

    def test_rejects_boilerplate_and_promo_and_registry_only(self):
        place = {"name": "Example Hall", "source_url": "https://example.org"}
        for bad in (
            "Adapted from Wikipedia contributors under CC BY-SA.",
            "We continuously pinch ourselves at our good fortune.",
            "Added to the National Register of Historic Places in 1982.",
            "A beacon of hope standing proudly among the city's structures.",
        ):
            facts = fp.extract_facts({**place, "evidence": [bad]})
            self.assertFalse(any(f["clue_eligible"] for f in facts), bad)

    def test_foreign_address_rejected_from_property_evidence(self):
        place = {
            "name": "Kakaako Fire Station",
            "site_location": "502 South Street",
            "source_url": "https://example.org/fire",
            "evidence": [
                "The station at 999 Other Avenue was built in 1910 for a separate neighborhood.",
                "Kakaako Fire Station opened at 502 South Street in 1928 to serve the waterfront.",
            ],
        }
        facts = fp.extract_facts(place, "Hidden History")
        foreign = [f for f in facts if "999 Other Avenue" in f["evidence_quote"]]
        own = [f for f in facts if "1928" in f["evidence_quote"]]
        self.assertTrue(foreign and not foreign[0]["clue_eligible"])
        self.assertTrue(own and own[0]["clue_eligible"])

    def test_preserves_location_when_evidence_is_missing(self):
        place = {"name": "Unresolved Landmark", "site_location": "100 Main St"}
        res = fp.build_verified_clues(place, theme="Hidden History")
        self.assertTrue(res["location_retained"])
        self.assertEqual(res["status"], "needs_evidence")
        self.assertEqual(res["clues"], [])

    def test_abbreviation_safe_sentence_splitting(self):
        text = (
            "Dr. A. G. Smith opened the hall on St. Charles Ave. in 1920. "
            "Mr. Jones later led community meetings there in 1935."
        )
        sents = [s for _, s in fp.split_sentences_with_sections(text)]
        self.assertEqual(len(sents), 2, sents)

    def test_masks_curly_apostrophe_alias_and_rejects_tautology(self):
        place = {
            "name": "Chung Leon Co. Building",
            "site_location": "920 SW 3rd Ave",
            "aliases": ["Scorpio's Adult Bookstore", "CLCB"],
            "source_url": "https://example.org/chung",
            "evidence": [
                "The Leon Chung Company Building housed Scorpio’s Adult Bookstore from 1972 to 1986.",
            ],
        }
        res = fp.build_verified_clues(place, theme="LGBTQI History")
        self.assertTrue(res["clues"])
        self.assertNotIn("Scorpio", res["clues"][0])
        issues = fp.validate_clue(
            "This house housed this house between May 1987 and late 1989.",
            {
                "attribution_scope": "property",
                "category": "historical",
                "current_feature_verified": False,
                "evidence_quote": "2006 SE Ankeny Street housed Juniper House between May 1987 and late 1989.",
            },
            {"name": "Juniper House", "site_location": "2006 SE Ankeny Street"},
        )
        self.assertIn("malformed_masking", issues)

    def test_final_nudge_rounds_street_block_and_never_leaks_identity(self):
        nudge = fp.compose_final_nudge_for_location(
            "Alabama Penny Savings Bank",
            "310 18th Street North · Pioneering financial institution.",
            ["This bank was founded in 1890.", "The bank building was constructed in 1913."],
        )
        self.assertIsNotNone(nudge)
        self.assertIn("1890", nudge)
        self.assertIn("300 block of 18th Street North", nudge)
        self.assertNotIn("310 18th Street North", nudge)
        self.assertNotIn("Alabama Penny Savings Bank", nudge)

        # Returns None when neither year nor street address exists
        self.assertIsNone(fp.compose_final_nudge_for_location("Example Hall", "Historic site.", ["A gathering place."]))

    def test_reference_fixtures_produce_grounded_clues(self):
        fixture_path = Path(__file__).parent / "fixtures" / "reference_clues.json"
        rows = json.loads(fixture_path.read_text(encoding="utf-8"))
        for row in rows:
            evidence = []
            for clue in row["clues"]:
                evidence.extend(clue["evidence"])
            place = {
                "name": row["name"],
                "source_url": "https://example.org/reference",
                "evidence": evidence,
            }
            res = fp.build_verified_clues(place, theme=row["theme"])
            self.assertTrue(res["location_retained"])
            self.assertGreaterEqual(len(res["clues"]), 2, res)
            self.assertTrue(
                all(r["valid"] for r in res["validation"]["results"]),
                (row["name"], res["validation"]),
            )


if __name__ == "__main__":
    unittest.main()
