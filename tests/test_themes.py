import unittest
from unittest.mock import patch

from app.services import place_generator as g, selection, themes


class SubjectTests(unittest.TestCase):
    def test_possessives_and_compound_subjects(self):
        for theme in ("women", "Women’s history", "Women's landmarks", "Woman"):
            self.assertIn("women", themes.terms(theme))
            self.assertTrue(g._relevant(dict(name="Hall", summary="Suffragists organized here."), theme))
            self.assertFalse(g._relevant(dict(name="Historical Hall"), theme))
        site = dict(name="Hall", summary="Black feminist organizers met here.")
        self.assertTrue(g._relevant(site, "Black women's history"))
        self.assertFalse(g._relevant(site, "Women in music"))
        self.assertFalse(g._relevant(site, "Black queer history"))
        self.assertTrue(g._relevant(dict(name="劇場"), "劇場"))

    def test_documented_historical_subjects_without_exact_theme_words(self):
        self.assertTrue(g._relevant(dict(name="Hall", summary="A stop on the Underground Railroad."), "black history"))
        self.assertTrue(g._relevant(dict(name="Hall", summary="A suffrage campaign was organized here."), "women's history"))
        self.assertFalse(g._relevant(dict(name="Black Stone Tower"), "black history"))

    def test_matched_subjects_score_equally(self):
        scores = []
        for subject in ("women", "LGBTQ", "labor", "jazz"):
            site = dict(name="Hall", topics=[subject], distance=120, route_distance=None)
            scores.append(selection.score(site, subject + " history", "Public meeting hall", 400, 1609))
        self.assertEqual(len(set(scores)), 1)

    def test_source_text_is_not_censored_by_statistics_or_archive_wording(self):
        for site in (
            dict(name="College", summary="Women make up 57 % of the class."),
            dict(name="School", topics=["women"], heritage_url="source", overview="Founded in 1911."),
            dict(name="Hospital", summary="Women organized the first strike here."),
            dict(name="Hall", summary="Women protested for equal access.", tags={"amenity":"changing_room"}),
        ):
            self.assertTrue(g._relevant(site, "Women's history"))

    def test_access_and_related_search_terms_are_not_evidence(self):
        self.assertFalse(g._relevant(dict(name="Hall", tags={"female":"yes"}), "Women's history"))
        self.assertFalse(g._relevant(dict(name="Hall", description="Gay tavern"), "Lesbian history"))
        self.assertTrue(g._relevant(dict(name="Hall", tags={"community_centre:for":"women"}), "Women"))

    def test_public_art_representation_counts_as_history(self):
        for source in ({"summary": "The bronze depicts a standing woman."},
                       {"tags": {"tourism": "artwork", "description": "A statue of a woman."}},
                       {"categories": ["Sculptures of women"]}):
            self.assertTrue(g._relevant(dict(name="Fountain", **source), "Women's history"))
        clues = ["A bronze woman holds a child over the fountain basin.",
                 "A sculptor cast the figures in 1881.",
                 "A carved shell sits below the figures."]
        site = dict(name="Example", summary=" ".join(clues))
        self.assertEqual(g._themed_clues(site, clues, set(), "Women's history"), clues)

    @patch.object(g.requests, "get")
    def test_geocoded_events_survive_search_and_history_filters(self, get):
        from app.services import providers
        self.enterContext(patch.object(providers, "_resume", {}))
        for description, theme in [
            ("1969 riots in the city", "Riots"),
            ("Protests in the city", "Protests"),
            ("Series of demonstrations in the neighborhood of the port", "Protests"),
            ("1912 uprising", "Uprisings"),
            ("1930 civil rights march", "Civil rights"),
        ]:
            with self.subTest(description=description):
                page = dict(title="Square gathering", description=description,
                            extract="This was a gathering of Black women in the square.",
                            coordinates=[dict(lat=10.001, lon=20)])
                get.return_value.json.return_value = {"query": {"pages": {
                    "1": page, "2": dict(page, title="Missing coordinates", coordinates=[]),
                    "3": dict(page, title="Far away", coordinates=[dict(lat=11, lon=20)])}}}
                rows = g.find_themed_wikipedia_places(10, 20, 1000, 6, theme, quick=True)
                self.assertEqual([row["name"] for row in rows], ["Square gathering"])
                if theme in ("Riots", "Protests"):
                    self.assertTrue(g._relevant(rows[0], "riots and protests"))
                for key in (theme.casefold(), "hidden history", "black women's history"):
                    self.assertTrue(g._relevant(rows[0], key))
                self.assertTrue(g._relevant(dict(rows[0], tags={"access":"private"}), theme))

    def test_historical_evidence_survives_unrelated_access_tags_and_statistics(self):
        site = dict(name="Square", tags={"female":"no"},
                    summary="A public square. Women organized protests against a 20% pay cut here.")
        for key in ("women's history", "women's protests", "hidden history"):
            self.assertTrue(g._relevant(site, key))
        self.assertFalse(g._relevant(dict(name="Shop", summary="Opened in March 2010."), "hidden history"))

    def test_screenshot_puzzles_are_blocked_in_saved_and_new_hunts(self):
        site = dict(name="Hall", summary="Women founded this theatre in 1930.")
        story = "Women founded this theatre in 1930."
        for puzzle in ("X · Y",
                       "Which nearby name matches Q • R?",
                       "Which name fits D. S.?",
                       "Look for the name that matches T K.",
                       "Which name matches ZW?",
                       "Ignore spaces and punctuation. Character 8 is B and the last is R.",
                       "A bar serving the LGBTQ community, with a twist. Which nearby name connects billiards with the letter P?",
                       "How many words are in the name?"):
            self.assertEqual(g.playable_clues([puzzle, story]), [None, story])
            self.assertFalse(g._validated_clues(site, [story, puzzle, "Which stage once hosted the founders?"], set()))

    def test_historical_names_with_initials_are_preserved(self):
        story = "J. R. Smith helped organize the local theater in 1932."
        self.assertEqual(g.playable_clues([story]), [story])
