import unittest
from app.services.historical_rewriting import (
    build_records, validate, rewrite
)

class HistoricalRewritingTests(unittest.TestCase):

    def setUp(self):
        self.place = {
            "name": "Example House",
            "site_location": "100 Main St",
            "url": "https://example.org/history",
            "attributed_evidence": [
                "In 1987, the building opened as a residential "
                "care facility for people with AIDS."
            ]
        }
        self.record = build_records([self.place])[0]
        self.hint = {
            "text": (
                "This property opened as a residential "
                "AIDS care facility in 1987."
            ),
            "passage_id": 0,
            "quote": self.place["attributed_evidence"][0]
        }

    def test_supported_clue(self):
        self.assertEqual(len(validate(
            self.place, self.record, [self.hint]
        )), 1)

    def test_invented_date(self):
        hint = {
            **self.hint,
            "text": self.hint["text"].replace("1987", "1999")
        }
        self.assertFalse(validate(
            self.place, self.record, [hint]
        ))

    def test_invented_quotation(self):
        hint = {
            **self.hint,
            "quote": "This building hosted a different historical event."
        }
        self.assertFalse(validate(
            self.place, self.record, [hint]
        ))

    def test_wrong_passage(self):
        hint = {**self.hint, "passage_id": 99}
        self.assertFalse(validate(
            self.place, self.record, [hint]
        ))

    def test_duplicate_clues(self):
        self.assertEqual(len(validate(
            self.place, self.record, [self.hint, self.hint]
        )), 1)

    def test_batch_interface(self):
        def complete(prompt, **kwargs):
            return {"clues": [
                {"id": 0, "hints": [self.hint]}
            ]}
        self.assertEqual(len(rewrite(
            [self.place], "LGBTQI History", complete
        )[0]), 1)
