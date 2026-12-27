import json
import unittest
from unittest.mock import patch

from app.services import article_clues

# Actual Kingston article excerpts and the category-only clue from the failed audit.
KINGSTON = {
    "name": "Unicorn Bar",
    "latitude": 41.93368232, "longitude": -73.99684359,
    "documentary_evidence": (
        "In 1938 the location opened as the Kozy Tavern, and with a couple of late era management changes, "
        "remained the Kozy until August of 2017, when, after being shuttered for a couple of years, it "
        "reemerged with a vengeance and a meticulous appreciation of its history as The Beverly Lounge. "
        "In 2020, due to the COVID pandemic, The Beverly Lounge was forced to shut down, "
        "and the space remained empty until the spring of 2024 when it reopened as a bar."
    ),
    "tags":{"description":"gay bar"},
}
HINTS = [
    {"clue":"Travel back to 1938, when a tavern first welcomed patrons here.",
     "evidence":"In 1938 the location opened as the Kozy Tavern"},
    {"clue":"Which watering hole returned to life under a new identity in 2017?",
     "evidence":"remained the Kozy until August of 2017, when, after being shuttered for a couple of years, it reemerged"},
    {"clue":"After a pandemic closure, this gathering spot stirred again in spring 2024.",
     "evidence":"the space remained empty until the spring of 2024 when it reopened as a bar"},
]

class ArticleCluesTests(unittest.TestCase):
    def setUp(self):
        self.record = {"id":0, "answer":KINGSTON["name"], "article":article_clues.article(KINGSTON)}
    def test_article_riddles_pass_without_rewriting(self):
        self.assertEqual(article_clues.validate(self.record,HINTS),[h["clue"] for h in HINTS])

    def test_forty_word_clue_is_allowed_but_forty_one_is_not(self):
        clue = ("Which gathering spot first opened as a tavern in 1938, changed its name "
                "after a couple of years behind closed doors, and then sat empty when the "
                "pandemic forced the lounge to close in 2020 until the spring of 2024?")
        self.assertEqual(len(clue.split()), 40)
        hints = [clue, HINTS[1]["clue"], HINTS[2]["clue"]]
        self.assertEqual(article_clues.validate(self.record, hints), hints)
        hints[0] = clue.replace("Which", "Which local")
        self.assertEqual(article_clues.validate(self.record, hints), [])
    def test_category_only_and_source_copy_are_not_clues(self):
        for bad in [
            {"clue":'The site is described as “gay bar”.',"evidence":"description: gay bar"},
            {"clue":"In 1938 the location opened as the Kozy Tavern.","evidence":HINTS[0]["evidence"]},
        ]:
            self.assertEqual(article_clues.validate(self.record,[bad,*HINTS[1:]]),[])
    def test_missing_evidence_and_answer_leak_refused(self):
        for bad in [
            dict(HINTS[0],evidence="An invented account of this property"),
            dict(HINTS[0],clue="Find Unicorn Bar, established as a tavern."),
            dict(HINTS[0],clue="Imagine a tavern that was here since 1955."),
        ]:
            self.assertEqual(article_clues.validate(self.record,[bad,*HINTS[1:]]),[])
    def test_duplicate_evidence_refused(self):
        self.assertEqual(article_clues.validate(self.record,[HINTS[0],dict(HINTS[1],evidence=HINTS[0]["evidence"]),HINTS[2]]),[])
    def test_model_gets_intact_article_and_results_are_not_rewritten(self):
        def model(prompt, timeout):
            payload=json.loads(prompt.split("\n",1)[1])
            self.assertIn(KINGSTON["documentary_evidence"],payload["stops"][0]["article"])
            return {"clues":[{"id":0,"hints":HINTS}]}
        self.assertEqual(article_clues.compose([KINGSTON],"LGBTQI History",model,lambda p:[],set(),5),
                         {0:[h["clue"] for h in HINTS]})
    def test_provider_failure_returns_no_copied_fallback(self):
        self.assertEqual(article_clues.compose([KINGSTON],"LGBTQI History",lambda *a,**k:{},lambda p:[],set(),5),{})

class ArticleIntegrationTests(unittest.TestCase):
    def test_live_batch_uses_article_ai_before_legacy_composer(self):
        from app.services import place_generator as g, hosted_ai
        mode=g._article_mode.set(True)
        used=g._used.set(set())
        calls=g._clue_calls.set(0)
        try:
            with patch.object(g,"settled",side_effect=lambda jobs,*a,**kw:{k:v() for k,v in jobs.items()}), \
                 patch.object(hosted_ai,"complete",return_value={"clues":[{"id":0,"hints":HINTS}]}), \
                 patch.object(g,"_source_clues_uncached",side_effect=AssertionError("legacy composer called")):
                result=g._write_round([KINGSTON],"LGBTQI History")
                self.assertEqual(result[0]["clues"],[h["clue"] for h in HINTS])
                self.assertEqual(g._source_clues(KINGSTON,"LGBTQI History",set()),[])
        finally:
            g._article_mode.reset(mode)
            g._used.reset(used)
            g._clue_calls.reset(calls)

    def test_generate_places_enables_article_mode_and_bounds_deadline(self):
        from time import monotonic
        from app.services import place_generator as g, hosted_ai
        def generate(*args, **kwargs):
            self.assertTrue(g._article_mode.get())
            self.assertLess(g._deadline.get()-monotonic(), .1)
            return []
        with patch.dict("os.environ", {"GAMES_AFOOT_ARTICLE_CLUES":"1","CATALOG_ONLY":"0"}), \
             patch.object(hosted_ai,"providers",return_value=[("test","url","key","model")]), \
             patch.object(g,"GENERATION_SECONDS",.04), \
             patch.object(g,"_generate_places",side_effect=generate):
            self.assertEqual(g.generate_places(10,20,1,1,"LGBTQI History"),[])
        self.assertFalse(g._article_mode.get())

    def test_generate_places_catalog_only_or_explicit_offline_stays_legacy(self):
        from app.services import place_generator as g, hosted_ai
        def generate(*args, **kwargs):
            self.assertFalse(g._article_mode.get())
            return []
        with patch.object(hosted_ai,"providers",return_value=[("test","url","key","model")]), \
             patch.object(g,"_generate_places",side_effect=generate):
            for env in (
                {"GAMES_AFOOT_ARTICLE_CLUES":"0","CATALOG_ONLY":"0"},
                {"GAMES_AFOOT_ARTICLE_CLUES":"1","CATALOG_ONLY":"1"}
            ):
                with patch.dict("os.environ",env):
                    self.assertEqual(g.generate_places(10,20,1,1,"Hidden History"),[])


class ScavengerHuntTests(unittest.TestCase):
    def test_category_only_stop_never_reaches_model(self):
        from unittest.mock import Mock
        model = Mock()
        label = {"name": "Jacques Cabaret", "description": "Gay bar in Boston, Massachusetts, United States",
                 "tags": {"description": "gay bar", "amenity": "bar"}}
        self.assertEqual(article_clues.compose([label], "LGBTQI History", model, lambda p: [], set(), 8), {})
        model.assert_not_called()

    def test_subject_and_gps_stay_separate(self):
        from app.services.place_generator import playable_clues
        artist = {
            "name": "Clay Studio", "latitude": 42.3601, "longitude": -71.0589,
            "summary": "By the mid 90's the artist had again relocated, this time to New York City where he "
                       "worked to establish his first studio. His clay vessels won a design award in 1999.",
        }
        questions = ["Where did an artist put down roots after moving to New York City?",
                     "Which workshop was the first studio he established?",
                     "Find the maker whose clay vessels won a 1999 design award."]

        def model(message, timeout):
            self.assertIn(artist["summary"], message)
            self.assertNotIn("42.3601", message)
            self.assertNotIn("-71.0589", message)
            return {"clues": questions}

        result = article_clues.compose([artist], "Art & Culture", model, lambda p: [], set(), 8)
        self.assertEqual(playable_clues(result[0]), questions)

    def test_another_venue_on_same_site_does_not_supply_facts(self):
        p = {"name": "North Stage", "website_evidence": (
            "Our 944-seat theater stands in another city and opened in 1869.\n"
            "North Stage (NS)\n"
            "The Broadway Theatre opened here in 1927 as a movie palace and vaudeville house. "
            "Purchased in 1947, it became a first-run movie house. With a 1510-seat capacity, "
            "it is the largest proscenium theater for miles around.\n"
            "Footnotes:\nA. Writer, 1988.")}
        result = article_clues.article(p)
        self.assertIn("1510-seat", result)
        self.assertNotIn("944-seat", result)
        self.assertNotIn("1988", result)

    def test_rejected_batch_does_not_discard_other_stops(self):
        from app.services import place_generator as g, hosted_ai
        places = [dict(KINGSTON, name=f"Place {i}", latitude=41 + i/100) for i in range(6)]
        mode = g._article_mode.set(True)
        calls = g._clue_calls.set(0)
        self.addCleanup(g._article_mode.reset, mode)
        self.addCleanup(g._clue_calls.reset, calls)

        retries = []
        def model(message, timeout):
            rows = json.loads(message.split("\n", 1)[1])["stops"]
            self.assertEqual(len(rows), 3)
            if "answer" not in rows[0]:
                retries.append(rows)
                return {}
            if rows[0]["answer"] == "Place 0":
                return {}
            return {"clues": [{"id": 1, "hints": [h["clue"] for h in HINTS]}]}

        with patch.object(hosted_ai, "complete", side_effect=model), patch.object(
                g, "_source_clues_uncached", side_effect=AssertionError("extractive rewrite")):
            result = g._write_round(places, "Hidden History")
        self.assertEqual([p["name"] for p in result], ["Place 4"])
        self.assertEqual(len(retries), 1)
        self.assertEqual(g._clue_calls.get(), 3)

    def test_live_article_rejects_leaks_dates_and_unrelated_details(self):
        record = {"id": 0, "answer": "Unicorn Bar", "article": article_clues.article(KINGSTON)}
        clues = [h["clue"] for h in HINTS]
        for invalid in ("The site is described as “gay bar”.", "Seek the tavern on Foxhall Avenue.",
                        "Where did a tavern open in 1998?", "Which cathedral hides two gargoyles?",
                        "Where can you find Unicorn Bar today?"):
            with self.subTest(invalid):
                self.assertEqual(article_clues.validate(record, [invalid, *clues[1:]]), [])


class StopRecoveryTests(unittest.TestCase):
    def setUp(self):
        from app.services import place_generator as g, hosted_ai
        self.g = g
        for variable, value in [(g._used, set()), (g._clue_calls, 0), (g._failed_articles, set()),
                                (g._article_mode, True)]:
            self.addCleanup(variable.reset, variable.set(value))
        self.store = {}
        def exchange(keys=(), updates=None, **kwargs):
            self.store.update(updates or {})
            return {k: self.store[k] for k in keys if k in self.store}
        self.enterContext(patch.object(g.source_cache, "exchange", exchange))
        self.enterContext(patch.object(g, "settled", side_effect=lambda tasks, *a, **kw:
                                     {k: job() for k, job in tasks.items()}))
        self.model = self.enterContext(patch.object(hosted_ai, "complete"))
        self.hints = [h["clue"] for h in HINTS]
        self.place = dict(KINGSTON, _kind="bar", _score=100, distance=200)
        self.theme = "LGBTQI History"

    def test_standalone_surname_is_removed_before_publication_and_on_cache_read(self):
        question = "What Dutch surname, linked to a cemetery with over 100 graves, guides you closer?"
        place = dict(self.place, name="Cantine Family Cemetery", _clue_article=(
            "The Dutch family cemetery has more than 100 graves. A stone wall and oak gate mark the boundary."))
        hints = [question, "A stone wall still stands nearby.", "Look toward the old oak gate."]
        self.model.return_value = {"clues": [question + " Cantine.", *hints[1:]]}
        self.assertEqual(self.g._write_round([place], "Hidden History")[0]["clues"], hints)
        cached = next(iter(self.store.values()))
        self.assertEqual(cached["clues"], hints)
        cached["clues"][0] = question + "\nAnswer: Cantine."
        self.g._used.set(set())
        self.assertEqual(self.g._write_round([place], "Hidden History")[0]["clues"], hints)
        self.model.assert_called_once()

    def test_question_must_stand_on_its_own_without_the_answer(self):
        for bad in ["Which one? A tavern that opened in 1938.",
                    "Who once lived among the mountains? The tavern owner.",
                    "The answer is the tavern from 1938. Where was it?"]:
            with self.subTest(bad=bad):
                record = article_clues.record_for(self.place, 0, lambda p: [], self.theme)
                self.assertEqual(article_clues.validate(record, [bad, *self.hints[1:]]), [])

    def test_leaked_solution_retries_only_rejected_stop_before_live_discovery(self):
        second = dict(self.place, name="South Hall", longitude=-73.99, distance=500,
                      documentary_evidence="A former silk mill now hosts puppet shows. The red brick tower has a green clock. "
                                    "A dragon sculpture stands in the courtyard.")
        good = ["Where did a silk mill give way to puppet shows?",
                "A green clock sits above the red brick.",
                "Look for a dragon in the courtyard."]
        leaked = [self.hints[0] + " Unicorn Bar.", *self.hints[1:]]
        self.model.side_effect = [{"clues": [{"id": 0, "hints": leaked}, {"id": 1, "hints": good}]},
                                  {"clues": self.hints}]
        stops = self.g._catalog_stops([self.place, second], 2, None, self.theme)
        self.assertEqual([p["clues"] for p in stops], [self.hints, good])
        retry = self.model.call_args.args[0]
        self.assertNotIn("Unicorn Bar", retry)
        self.assertNotIn("silk mill", retry)
        self.assertIn("Kozy Tavern", retry)
        self.assertEqual(self.g._clue_calls.get(), 2)
        self.assertEqual(len(self.store), 2)

    def test_cached_clues_survive_outage_and_recheck_source_alias_and_theme(self):
        self.model.return_value = {"clues": self.hints}
        self.g._write_round([self.place], self.theme)
        self.model.return_value = {}
        self.g._used.set(set())
        cached = self.g._write_round([self.place], self.theme)
        self.assertEqual(cached[0]["clues"], self.hints)
        self.model.assert_called_once()
        for changed, theme in [(dict(self.place, aliases=["watering hole"]), self.theme),
                               (dict(self.place, _clue_article="A different public account."), self.theme),
                               (self.place, "Hidden History"), (dict(self.place, latitude=40.1), self.theme)]:
            self.g._used.set(set())
            self.g._clue_calls.set(0)
            self.g._failed_articles.set(set())
            self.assertEqual(self.g._write_round([changed], theme), [])
        self.assertEqual(len(self.store), 1)

    def test_invalid_retry_never_publishes_or_repeats_during_live_search(self):
        self.model.return_value = {"clues": ["Which tavern became [destination] in 1938?", *self.hints[1:]]}
        for _ in range(2):
            self.assertEqual(self.g._write_round([self.place], self.theme), [])
        self.assertEqual(self.model.call_count, 2)
        self.assertFalse(self.store)

    def test_local_retry_hides_the_name_and_street_but_checks_original_dates(self):
        from app.services import hosted_ai
        place = dict(self.place, _clue_article="Unicorn Bar at 224 Foxhall Avenue. " + self.place["documentary_evidence"])
        self.model.side_effect = [{"clues": ["Where is Unicorn Bar today?", *self.hints[1:]]},
                                  {"clues": ["Which tavern opened in 1998?", *self.hints[1:]]}]
        with patch.object(hosted_ai, "local_model", return_value="local"):
            self.assertEqual(self.g._write_round([place], self.theme), [])
        message = self.model.call_args.args[0]
        self.assertNotIn("Unicorn Bar", message)
        self.assertNotIn("Foxhall", message)
        self.assertIn("Kozy Tavern", message)
        self.assertFalse(self.store)


class VerifiedGeoFallbackTests(unittest.TestCase):
    def setUp(self):
        from app.services import place_generator as g, hosted_ai
        self.g = g
        self.enterContext(patch.dict("os.environ", {"CATALOG_ONLY": "0", "GAMES_AFOOT_ARTICLE_CLUES": "1"}))
        self.enterContext(patch.object(g.source_cache, "exchange", return_value={}))
        self.enterContext(patch.object(g, "_enrich"))
        self.enterContext(patch("app.services.discovery_fallback.enrich_article_records"))
        self.enterContext(patch("app.services.discovery_fallback.persist"))
        self.model = self.enterContext(patch.object(hosted_ai, "complete", return_value={}))

    def test_outage_keeps_sparse_stops_without_using_unverified_leads(self):
        g = self.g
        sparse = dict(name="Old Orchard", latitude=41.935, longitude=-73.998, tags={"leisure": "park"})
        unrelated = dict(sparse, name="Allied Hardware", tags={}, latitude=41.937)
        outside = dict(sparse, name="Distant park", latitude=43)
        def settled(jobs, *a, **kw):
            return {k: run() for k, run in jobs.items() if k[0] == "article-clues"}
        with patch.object(g.catalog, "nearby", return_value=[sparse, unrelated, outside]), patch.object(g, "settled", settled):
            stops = g.generate_places(41.93, -74, 1, 3, "Green Spaces")
        self.assertEqual([p["name"] for p in stops], ["Old Orchard"])
        self.model.assert_not_called()
        self.assertIsNone(stops[0]["story_url"])
        self.assertNotIn("wikipedia.org", stops[0]["description"])
        self.check_clues(stops[0])

    def check_clues(self, stop):
        clues = stop["clues"]
        self.assertEqual(len(set(clues)), 3)
        self.assertTrue(clues[0].endswith("?"))
        self.assertNotIn(stop["name"], " ".join(clues))
        self.assertEqual(self.g.playable_clues(clues), clues)
        self.assertTrue(all(5 <= len(c.split()) <= 40 for c in clues))
        self.assertTrue(all(self.g._complete_hint(c) for c in clues))

    def test_mixed_batch_preserves_good_clues_and_rescues_rejected_answer(self):
        g = self.g
        first = dict(KINGSTON, tags={"historic": "yes"}, wikipedia_page_id=123)
        second = dict(first, name="Cantine Family Cemetery", tags={"historic": "yes"}, latitude=41.935,
                      wikipedia_page_id=None, _kind="cemetery")
        self.model.side_effect = [
            {"clues": [{"id": 0, "hints": HINTS}, {"id": 1, "hints": ["Cantine."] * 3}]}, {},
        ]
        with patch.object(g.catalog, "nearby", return_value=[first, second]), patch.object(
                g, "settled", side_effect=lambda jobs, *a, **kw: {k: f() for k, f in jobs.items()}):
            stops = g.generate_places(41.93, -74, 1, 2, "Hidden History")
        self.assertEqual([p["name"] for p in stops], [first["name"], second["name"]])
        self.assertEqual(stops[0]["clues"], [h["clue"] for h in HINTS])
        self.assertIsNone(stops[0]["story_url"])
        self.assertNotIn("curid", stops[0]["description"])
        self.check_clues(stops[1])
        self.assertNotIn("Cantine", " ".join(stops[1]["clues"]))
        self.assertEqual(self.model.call_count, 2)

    def test_spent_call_limit_still_fills_verified_loop_without_network_inference(self):
        from app.services import selection
        from routing_fixture import walking_fixture
        g = self.g
        for var, value in [(g._article_mode, True), (g._clue_calls, 3), (g._used, set()),
                           (selection.round_trip_budget, ((0, 0), 1500, {}, True))]:
            self.addCleanup(var.reset, var.set(value))
        original = [dict(KINGSTON, name=f"Hall {i}", latitude=0, longitude=i / 1000, _score=1,
                         _kind="hall") for i in range(1, 7)]
        pool = [g._live_candidate(row, (0, 0), 1500, None, 0) for row in original]
        with patch.object(selection, "walking_matrix", side_effect=walking_fixture):
            stops = g._fill(pool, 6, None, "Hidden History")
        self.assertCountEqual([s["name"] for s in stops], [p["name"] for p in original])
        self.assertEqual(len({s["clues"][0] for s in stops}), 6)
        for stop in stops:
            self.check_clues(stop)
            self.assertIn("east", stop["clues"][1])
        self.model.assert_not_called()

    def test_range_cannot_become_an_invented_historical_year(self):
        from app.services.fact_pipeline import compose_final_nudge_for_location
        place = dict(KINGSTON, _compass=45, distance=1925, _kind="bar")
        clues = article_clues.geo_clues(place, set())
        self.assertIn("[[m:1925]]", clues[1])
        self.assertIn("N 41° 56.02′, W 73° 59.81′", clues[2])
        self.assertIsNone(compose_final_nudge_for_location(place["name"], "", clues))

    def test_story_prefers_only_the_article_matching_the_selected_theme(self):
        wiki = "https://en.wikipedia.org/wiki/African_Meeting_House"
        archive = "https://www.nps.gov/places/african-meeting-house.htm"
        place = dict(name="African Meeting House", account_url=archive,
                     overview="African American residents hosted meetings on abolition and women's rights.",
                     evidence_sources=[dict(source="wikipedia", url=wiki, kind="full_article",
                                            summary="African American residents built this church in 1806.")])
        self.assertEqual(self.g._story_url(place, "Black History"), wiki)
        self.assertEqual(self.g._story_url(place, "Women's History"), archive)
        self.assertIsNone(self.g._story_url(place, "Green Spaces"))

    def test_story_falls_back_to_a_matching_clue_source(self):
        page = "https://example.org/community"
        place = dict(KINGSTON, evidence_sources=[
            dict(website_evidence_url="https://example.org/news", documentary_evidence="A new garden opened."),
            dict(website_evidence_url=page, documentary_evidence="The venue hosted queer artists and drag shows."),
        ])
        self.assertEqual(self.g._story_url(place, "LGBTQI History"), page)
        self.assertIsNone(self.g._story_url(place, "Black History"))

    def test_dated_wikipedia_account_retains_its_exact_url_for_hidden_history(self):
        url = "https://en.wikipedia.org/wiki/St._Mark%27s_Church_in-the-Bowery"
        place = dict(source="wikipedia", url=url, summary="Worship continued here since the mid-17th century.")
        self.assertEqual(self.g._story_url(place, "Hidden History"), url)
        self.assertIsNone(self.g._story_url(place, "Green Spaces"))

    def test_attached_passage_and_property_sources_stay_bound_to_their_evidence(self):
        archive = "https://www.loc.gov/item/123/"
        place = dict(public_id="local/1", historical_evidence=[
            dict(property_id="local/2", scope="property", source_url="https://example.org/other",
                 passage="This theatre hosted Black artists."),
        ], passages=[dict(source_url=archive, source="library_of_congress",
                          text="Black artists founded the theatre.")])
        self.assertEqual(self.g._story_url(place, "Black History"), archive)
        self.assertIsNone(self.g._story_url(place, "Women's History"))

    def test_wiki_does_not_inherit_an_unrelated_publishers_theme_after_merge(self):
        from app.services import selection
        site = dict(name="Hall", latitude=42, longitude=-71)
        wiki = dict(site, source="wikipedia", url="https://en.wikipedia.org/?curid=123",
                    summary="The garden opened in 1930.")
        archive = dict(site, account_url="https://example.org/history",
                       summary="Black musicians founded an orchestra here and hosted concerts every summer.")
        merged, = selection.merge([wiki, archive], self.g._distance_meters)
        self.assertEqual(self.g._story_url(merged, "Black History"), archive["account_url"])
        self.assertEqual(self.g._story_url(merged, "Green Spaces"), wiki["url"])

    def test_story_ignores_unsafe_urls_searches_and_unverified_leads(self):
        passage = "African American residents built the historic meeting house in 1806."
        place = dict(name="Hall", wikipedia_page_id=123, wikipedia_title="Hall",
                     tags={"wikipedia": "en:Hall"}, website="https://example.org",
                     description=passage + " · https://en.wikipedia.org/wiki/Hall",
                     evidence_sources=[{"public_id": "wikipedia/123"}, {"wikipedia_page_id": 456}])
        self.assertIsNone(self.g._story_url(place, "Black History"))
        for url in ("https://en.wikipedia.org.evil.example/wiki/Hall", "https://en.wikipedia.org@other.org/wiki/Hall",
                    "https://en.wikipedia.org/wiki/Special%3ASearch", "https://en.wikipedia.org/w/index.php?search=Hall",
                    "http://en.wikipedia.org/?curid=123", "javascript:alert(1)", "https://[", "https://example.org"):
            with self.subTest(url=url):
                self.assertIsNone(self.g._story_url(dict(place, source="wikipedia", url=url,
                                                         summary=passage), "Black History"))
        self.assertIsNone(self.g._story_url(dict(place, account_url="javascript:alert(1)",
                                                 overview=passage), "Black History"))
