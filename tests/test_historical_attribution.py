import unittest
from app.services.historical_attribution import (
    attributed_blocks, mask_address, audit_clue
)

class AttributionTests(unittest.TestCase):

    def test_relocated_venue(self):
        old = {
            "public_id": "old",
            "site_location": "100 Main St",
            "structured_matches": [{
                "text": (
                    "The organization moved to 200 Main Street "
                    "where it continued operating as a community "
                    "center for many years."
                ),
                "address_match": False,
                "name_match": True,
                "heading_match": False,
            }]
        }
        new = {
            "public_id": "new",
            "site_location": "200 Main St"
        }

        accepted, review = attributed_blocks(old, [old, new])
        self.assertFalse(accepted)
        self.assertTrue(review)

    def test_mask_address(self):
        p = {"site_location": "100 Main Street"}
        self.assertEqual(
            mask_address("Founded at 100 Main St in 1979.", p),
            "Founded at this property in 1979."
        )

    def test_answer_disclosure(self):
        self.assertTrue(audit_clue(
            {"name": "Example Club"},
            "Example Club opened in 1979."
        ))

    def test_historical_content_retained(self):
        p = {
            "public_id": "test",
            "site_location": "100 Main St",
            "structured_matches": [{
                "text": (
                    "The venue at 100 Main Street became a "
                    "community gathering place celebrating gay "
                    "leather culture and BDSM history."
                ),
                "address_match": True,
                "name_match": True,
                "heading_match": False,
            }]
        }
        accepted, review = attributed_blocks(p, [p])
        self.assertEqual(len(accepted), 1)
        self.assertFalse(review)
