import unittest
from app.services import place_generator as g

class ProductionClueQuality(unittest.TestCase):
    def test_navigation_and_promotions(self):
        for text in ('SHOP NOW Join the Club Become a member and don’t miss a thing',
                     'Member login Partnership Calendar Membership Shop About Media',
                     'This store requires javascript to be enabled for some features to work correctly.'):
            self.assertFalse(g._usable_hint(text))
    def test_documentary_facts_preserved(self):
        self.assertTrue(g._usable_hint('Women organized a community meeting here in 1915.'))
        self.assertTrue(g._usable_hint('The club hosted Black musicians and dancers in 1938.'))
    def test_identity_separates_branches(self):
        a = dict(name='Shared name', latitude=40, longitude=-74)
        b = dict(a, latitude=41)
        self.assertNotEqual(g._clue_identity(a), g._clue_identity(b))

    def test_benchmark_promotional_regressions(self):
        for text in (
            "DJ Queer Cub No Cover 21+ | no exceptions",
            "Whether it's the latest in dance music, we have it all",
            "MALE ENTERTAINERS PRIVATE DANCES MODERN SOUND SYSTEM",
            "Every 4th Saturday Hosted by PDX Collar Guard Feat",
        ):
            self.assertFalse(g._usable_hint(text), text)
        self.assertTrue(g._usable_hint("The venue hosted the local BDSM community in 1980."))

    def test_broken_substitutions(self):
        for text in ("Tanner Efinger, the owner of it, fostered this space.",
                     "named after the museum, who served as pastor.",
                     "It occupies a building built to house it.",
                     "29, 2011, the museum reopened."):
            self.assertFalse(g._complete_hint(text), text)

    def test_latest_promotions(self):
        for text in ("Every visit offers something new, bold, and undeniably magnetic",
                     "Together, we’ve made Oregon one of the best places to live and work",
                     "From world-class queer entertainers and captivating bar staff"):
            self.assertFalse(g._usable_hint(text), text)

    def test_merge_retains_alternate_website(self):
        from app.services import selection, website_research
        a = dict(name="Example", latitude=40, longitude=-74)
        b = dict(a, websites=["https://example.org/history"])
        merged = selection.merge([a, b], lambda a,b: 0)
        self.assertEqual(website_research.website_url(merged[0]), "https://example.org/history")
