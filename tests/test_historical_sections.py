import unittest
from app.services.historical_sections import (
    extract, sections, property_matches
)

class HistoricalSectionTests(unittest.TestCase):

    def test_caption_separation(self):
        html = """
        <figure><figcaption>Unrelated caption</figcaption></figure>
        <h2>Example House</h2>
        <p>Historical account.</p>
        """
        blocks = extract(html)
        self.assertEqual(len(blocks), 2)
        self.assertEqual(blocks[1]["text"], "Historical account.")

    def test_property_boundaries(self):
        html = """
        <h1>Local history</h1>
        <h2>Example House</h2>
        <p>Opened in 1902.</p>
        <h2>Another House</h2>
        <p>Opened in 1950.</p>
        """
        matches = property_matches(
            sections(extract(html)),
            {"name": "Example House"}
        )
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["text"], "Opened in 1902.")

    def test_inline_markup(self):
        self.assertEqual(
            extract("<p>Founded by <a>local women</a> in 1979.</p>")[0]["text"],
            "Founded by local women in 1979."
        )

    def test_inclusive_content(self):
        for subject in (
            "Leather and BDSM culture",
            "Black liberation",
            "Women's reproductive rights",
            "Lesbian sexual liberation",
            "Gay bathhouse history",
            "Transgender healthcare",
        ):
            html = f"<h2>Example Club</h2><p>{subject}</p>"
            matches = property_matches(
                sections(extract(html)),
                {"name": "Example Club"}
            )
            self.assertEqual(matches[0]["text"], subject)

    def test_address_matching(self):
        html = "<p>The venue occupied 1728 NE 40 th Avenue.</p>"
        matches = property_matches(
            sections(extract(html)),
            {"site_location": "1728 NE 40th Ave"}
        )
        self.assertTrue(matches[0]["address_match"])
