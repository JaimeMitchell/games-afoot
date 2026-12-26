"""Regression coverage: modern culture, overlapping communities and evidence parity."""
import unittest
from unittest.mock import patch
import requests

from app.services import (
    themes, discovery_fallback as discovery, fact_pipeline as facts,
    place_generator as generator, website_research as websites, providers,
)


class CommunityCultureTests(unittest.TestCase):
    def test_contemporary_community_connections(self):
        cases = (
            ("Women's History", "This hall hosts reproductive justice workshops."),
            ("Women's History", "A dyke march gathered at this plaza in 2023."),
            ("Women's History", "Lesbian organizers meet here each week."),
            ("Women's History", "Sex workers organized for labor rights here in 2023."),
            ("Women's History", "This center promotes intersectional feminism."),
            ("LGBTQI History", "The hall is a sex worker advocacy center."),
            ("LGBTQI History", "Activists gathered here for reproductive justice."),
            ("LGBTQI History", "A women's rights march gathered here."),
            ("LGBTQI History", "This venue hosts a leather community gathering."),
            ("LGBTQI History", "This space hosts kink culture discussions."),
            ("LGBTQI History", "Intersex organizers use this space."),
            ("LGBTQI History", "Trans rights advocates meet at this hall."),
            ("LGBTQI History", "The hall supports bisexual community events."),
            ("Black History", "This is a Black-owned recording studio."),
            ("Black History", "Black artists present exhibitions here."),
            ("Black History", "Juneteenth celebrations take place in this square."),
            ("Black History", "Black Lives Matter organizers met at this site in 2023."),
            ("Black History", "African diaspora artists exhibit here today."),
        )
        for theme, text in cases:
            with self.subTest(theme=theme, text=text):
                site = {"name": "Example Hall", "summary": text,
                        "latitude": 42.0, "longitude": -73.0}
                self.assertTrue(themes.evidence(site, theme))
                self.assertTrue(generator._relevant(site, theme.casefold()))
                self.assertGreater(facts._theme_score(text, theme), 0)

    def test_intersectional_connection_matches_each_broad_theme(self):
        text = "Black lesbian sex workers founded a mutual aid organization here in 2023."
        place = {"name": "Example Hall", "summary": text}
        for theme in ("Women's History", "Black History", "LGBTQI History",
                      "Black women's history", "Black queer history"):
            with self.subTest(theme=theme):
                self.assertTrue(themes.evidence(place, theme))

    def test_cultural_labels_do_not_require_literal_word_culture(self):
        for theme, text in (
            ("Modern Black culture", "A Black-owned theater."),
            ("Contemporary LGBTQI culture", "Intersex organizers meet here."),
            ("Women's culture", "Lesbian activists meet here."),
        ):
            self.assertTrue(themes.evidence({"name": "Hall", "summary": text}, theme))

    def test_hidden_history_includes_documented_current_culture(self):
        for text in ("Black artists present exhibitions here.",
                     "This hall hosts reproductive justice workshops.",
                     "Trans organizers meet here today."):
            self.assertTrue(generator._relevant({"name": "Hall", "summary": text}, "hidden history"))
        self.assertFalse(generator._relevant({"name": "Shop", "summary": "Opened in March 2010."}, "hidden history"))

    def test_specific_custom_themes_remain_specific(self):
        cases = (
            ("Lesbian History", "This is a gay male bar."),
            ("Women in music", "Reproductive rights activists met here."),
            ("Black queer history", "Black feminist organizers met here."),
            ("Black women's history", "The black-painted gallery hosts feminists."),
            ("LGBTQI bookstores", "This is a gay nightclub."),
        )
        for theme, summary in cases:
            with self.subTest(theme=theme, text=summary):
                self.assertFalse(themes.evidence({"name": "Hall", "summary": summary}, theme))

    def test_discovery_leads_are_not_automatic_eligibility(self):
        for theme, text in (
            ("Black History", "The hall has black paint."),
            ("Women's History", "This venue is a generic community center."),
            ("LGBTQI History", "A store sells leather furniture."),
            ("LGBTQI History", "A generic nightclub."),
            ("Women's History", "The hall hosted female impersonators."),
        ):
            self.assertFalse(themes.evidence({"name": "Hall", "summary": text}, theme))

    def test_documented_former_sites_not_discarded_as_closed(self):
        for theme, text in (
            ("Women's history", "Lesbian activists formed an organization here."),
            ("Black history", "This was a Black-owned business in 2023."),
            ("LGBT history", "This site hosted a gay community center."),
        ):
            p = {"name": "Former Hall", "summary": text,
                 "tags": {"disused:amenity": "community_centre"}}
            self.assertTrue(generator._relevant(p, theme))
        self.assertFalse(generator._relevant(
            {"name": "Former Hall", "tags": {"disused:amenity": "bar"}}, "lgbt history"))

    def test_mapped_former_sites_preserved_as_documentary_leads(self):
        record = {"lat": 42.0001, "lon": -73.0, "tags": {
            "name": "Former Hall", "disused:amenity": "bar",
            "description": "This venue hosted a lesbian community."}}
        generic = {"lat": 42.0002, "lon": -73.0, "tags": {
            "name": "Unknown Closed Bar", "disused:amenity": "bar"}}
        with patch.object(generator, "_post_overpass", return_value={"elements": [record, generic]}):
            rows = generator._overpass_places(42.0, -73.0, 1000, "LGBT history")
        self.assertEqual([p["name"] for p in rows], ["Former Hall"])
        self.assertTrue(generator._relevant(rows[0], "lgbt history"))

    def test_map_queries_include_documentary_phrase_variants(self):
        for theme, phrase in (
            ("Women's History", "reproductive[-_ ’']+rights"),
            ("LGBTQI History", "sex[-_ ’']+worker"),
            ("Black History", "black[-_ ’']+owned"),
        ):
            query = generator._overpass_query(42, -73, 1000, theme)
            self.assertIn(phrase, query)

    def test_bounded_queries_cover_multiple_subtopics(self):
        expected = {
            "Women's History": ("lesbian", "sex work", "reproductive", "intersectional feminism", "suffrage"),
            "LGBTQI History": ("lesbian", "bisexual", "transgender", "intersex", "kink", "bdsm", "sex work", "women's rights"),
            "Black History": ("black-owned", "black lives matter", "juneteenth", "black women", "civil rights", "black arts"),
        }
        for theme, required in expected.items():
            queries = discovery.wiki_subject_queries(theme)
            self.assertEqual(len(queries), 8)
            self.assertEqual(len(set(queries)), 8)
            for term in required:
                with self.subTest(theme=theme, term=term):
                    self.assertIn(term, " ".join(queries).casefold())

    def test_early_query_includes_recent_and_shared_topics(self):
        for theme, terms in (
            ("Women's History", ("reproductive rights", "lesbian", "sex worker")),
            ("LGBTQI History", ("bisexual", "intersex", "sex worker")),
            ("Black History", ("black-owned", "black lives matter", "black culture")),
        ):
            query = discovery.wiki_subject_queries(theme)[0].casefold()
            for term in terms:
                self.assertIn(term, query)

    def test_short_provider_pacing_does_not_drop_remaining_queries(self):
        fn = unittest.mock.Mock(side_effect=[
            providers.ProviderCoolingDown(.2),
            [{"public_id": "one"}],
            [{"public_id": "two"}],
        ])
        with patch("time.sleep") as sleep:
            rows = discovery.search_queries(fn, ["first", "second"], "", spacing=0)
        self.assertEqual([p["public_id"] for p in rows], ["one", "two"])
        self.assertEqual(fn.call_count, 3)
        sleep.assert_called_once()

    def test_long_provider_cooldown_is_not_bypassed(self):
        fn = unittest.mock.Mock(side_effect=providers.ProviderCoolingDown(60))
        with patch("time.sleep") as sleep:
            rows = discovery.search_queries(fn, ["first", "second"], "", spacing=0)
        self.assertEqual(rows, [])
        fn.assert_called_once()
        sleep.assert_not_called()

    def test_real_provider_failure_is_not_retried(self):
        fn = unittest.mock.Mock(side_effect=requests.RequestException("403"))
        with patch("time.sleep") as sleep:
            self.assertEqual(discovery.search_queries(fn, ["first", "second"], "", spacing=0), [])
        fn.assert_called_once()
        sleep.assert_not_called()

    def test_contemporary_website_sentences_retained(self):
        text = ("Example Hall hosts weekly drag shows for local performers. "
                "Example Hall runs reproductive rights workshops for local residents. "
                "Example Hall presents exhibitions by Black artists throughout summer.")
        evidence = websites.documentary_text(text, "Example Hall")
        self.assertEqual(evidence, text)

    def test_transactional_text_not_promoted(self):
        text = "Example Hall offers these community shirts in stock, add to cart now."
        self.assertEqual(websites.documentary_text(text, "Example Hall"), "")

    def test_current_cultural_program_links_researched(self):
        html = '<a href="/programs">Community programs</a><a href="/shop">Shop</a>'
        self.assertEqual(websites.historical_links(html, "https://example.org/"),
                         ["https://example.org/programs"])


if __name__ == "__main__":
    unittest.main()
