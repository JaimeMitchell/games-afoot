import unittest
from itertools import product
from app.services import selection

def original_match(a, b):
    """Require explicit documentary evidence of shared premises."""
    import re

    def normalized(value):
        return " ".join(re.findall(
            r"[^\W_]+", str(value).casefold()
        ))

    def documents(record):
        return normalized(" ".join(
            str(record.get(field) or "")
            for field in ("summary", "description", "overview")
        ))

    for current, former in ((a, b), (b, a)):
        name = normalized(former.get("name", ""))

        if len(name.split()) < 2:
            continue

        pattern = (
            r"\b(?:built to house|to house|formerly housed|"
            r"formerly known as|originally housed|"
            r"originally known as|previously occupied by)"
            r"\s+(?:the\s+)?" + re.escape(name) + r"\b"
        )

        if re.search(pattern, documents(current)):
            return True

    return False

class HistoricalIdentityPerformanceTests(unittest.TestCase):

    def test_original_algorithm_equivalence(self):
        names = [
            "Community Hall",
            "The Community Hall",
            "St. Mary's Church",
            "Women's Center",
            "Black Arts Center",
            "Leather Community Club",
            "Café Theatre",
            "Hall"
        ]

        phrases = [
            "built to house",
            "to house",
            "formerly housed",
            "formerly known as",
            "originally housed",
            "originally known as",
            "previously occupied by",
            "located near",
            "across from",
            "unrelated to"
        ]

        for name, phrase, article, suffix in product(
            names, phrases, ("", "the "),
            ("", " Annex", "s", ".")
        ):
            a = {
                "name": "Another Building",
                "summary":
                    f"It was {phrase} {article}{name}{suffix}"
            }
            b = {"name": name}

            self.assertEqual(
                selection.documented_same_building(a, b),
                original_match(a, b),
                (name, phrase, article, suffix)
            )

    def test_updated_document_not_stale(self):
        a = {"name": "Historic Building", "summary": ""}
        b = {"name": "Community Hall"}

        self.assertFalse(
            selection.documented_same_building(a, b)
        )

        a["summary"] = (
            "This building formerly housed Community Hall."
        )

        self.assertTrue(
            selection.documented_same_building(a, b)
        )
