from routing_fixture import walking_fixture
import unittest
from threading import Event
from time import monotonic
from unittest.mock import Mock, patch

import requests
from app import create_app
from app.services import providers, place_generator as g, heritage


class LiveSearchTests(unittest.TestCase):
    def setUp(self):
        providers._cache.clear()
        providers._resume.clear()
        self.client = create_app({"SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:", "TESTING": True}).test_client()

    @patch("app.services.providers.requests.get")
    def test_blocked_photon_falls_back_and_caches(self, get):
        denied = Mock(status_code=403, headers={})
        denied.raise_for_status.side_effect = requests.HTTPError()
        wiki = Mock(status_code=200)
        wiki.json.return_value = {"query": {"pages": {"1": {
            "title": "Example Hall", "coordinates": [{"lat": 10, "lon": 20}]}}}}
        get.side_effect = [denied, wiki]
        for _ in range(2):
            result = self.client.get("/geocode?q=example&suggest=1")
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json["matches"][0]["latitude"], 10)
        self.assertEqual(get.call_count, 2)
        self.assertIn("GamesAfoot", get.call_args.kwargs["headers"]["User-Agent"])
        self.assertNotIn("nominatim", get.call_args.args[0])

    @patch.dict("os.environ", {"GROQ_API_KEY": ""})
    @patch.object(g, "SOURCE_SECONDS", 0.15)
    @patch.object(g, "find_themed_wikipedia_places")
    @patch.object(g, "find_landmarks")
    def test_slow_provider_does_not_block_generation_or_restore(self, osm, wiki):
        self.enterContext(patch("app.services.selection.walking_matrix", side_effect=walking_fixture))
        release = Event()
        wiki.side_effect = lambda *a, **kw: release.wait(4) and []
        osm.return_value = [
            dict(name=name, latitude=lat, longitude=20, tags={"lgbtq": "primary"},
                 summary=f"{name} is a theatre. Performers staged plays here in {year}. "
                         f"The local guild gathered at this venue in {year+1}. "
                         f"Residents restored its old stage in {year+2}.")
            for name, lat, year in [("A Hall", 10.003, 1903), ("B Hall", 10.006, 1906)]
        ]
        hunt = self.client.post("/hunts", json=dict(start_latitude=10, start_longitude=20,
                                num_sites=6, distance=1, game_type="LGBTQI Landmarks")).json
        path = f"/hunts/{hunt['id']}"
        start = monotonic()
        try:
            result = self.client.post(path + "/generate_locations", json={"route_coordinates": [[10,20],[10.01,20]]})
            self.assertEqual(result.status_code, 201)
            self.assertLess(monotonic() - start, 2)
        finally:
            release.set()
        stops = self.client.get(path + "/progress").json["stops"]
        self.assertEqual([p["name"] for p in stops], ["A Hall", "B Hall"])
        self.assertTrue(all(len(p["clues"]) == 3 for p in stops))

    def test_theme_requires_specific_evidence(self):
        for p in [
            {"name": "Eye and Ear Hospital", "categories": ["LGBT health"]},
            {"name": "Generic Bar", "tags": {"amenity": "bar"}},

            {"name": "Gay Street"},
        ]:
            self.assertFalse(g._relevant(p, "lgbt landmarks"))
        self.assertTrue(g._relevant(
            {"name": "Community Office", "tags": {
                "access": "private", "lgbtq": "primary"
            }}, "lgbt landmarks"))
        self.assertTrue(g._relevant({"name": "Example Hospital"}, "hospitals"))
        self.assertFalse(g._relevant({"name": "Example", "tags": {"lgbtq": "primary"}}, "lgbt bookstores"))

    @patch.object(heritage.requests, "get")
    def test_historical_source_retains_residences_rejects_invalid_records(self, get):
        record = dict(link="https://www.nyclgbtsites.org/site/example/",
                      meta={"latitude": "40.7", "longitude": "-74"},
                      site_type={"name": "Arts"}, title={"rendered": "Example Hall"},
                      class_list=["type-sites","status-publish","era-1980s","cultural_significance-theater"])
        get.return_value.json.return_value = [record, {}, dict(record, title={"rendered":"A Residence"}),
                                               dict(record, meta={"latitude":"nan","longitude":"0"})]
        sites = heritage.fetch_sites()
        self.assertEqual([s["name"] for s in sites], ["Example Hall", "A Residence"])
        self.assertEqual(sites[0]["eras"], ["1980s"])

    def test_inflight_work_shared(self):
        release = Event()
        task = Mock(side_effect=lambda: release.wait(2))
        key = ("map", "same theme and region")
        try:
            self.assertEqual(providers.settled({key: task}, 0.01), {})
            self.assertEqual(providers.settled({key: task}, 0.01), {})
        finally:
            release.set()
        self.assertTrue(providers.settled({key: task}, 1)[key])
        task.assert_called_once()

    def test_failures_retry(self):
        task = Mock(side_effect=[requests.Timeout(), ["ok"]])
        key = ("lookup", "region")
        self.assertEqual(providers.settled({key: task}, 1), {})
        self.assertEqual(providers.settled({key: task}, 1)[key], ["ok"])
        self.assertEqual(providers.settled({key: task}, 1)[key], ["ok"])
        self.assertEqual(task.call_count, 2)


class DynamicRoundTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch(
            "app.services.hosted_ai.configured", return_value=False
        ))
        self.place = dict(name="Example Playhouse", latitude=10.003, longitude=20,
                          tags={"historic": "building", "start_date": "1932",
                                "description": "Cooperative theatre founded by textile workers."})
        self.hints = ["Textile workers founded a cooperative here in 1932.",
                      "The people who worked at the looms also took to this stage.",
                      "Which local theatre traces its roots to a workers’ cooperative?"]

    @patch.dict("os.environ", {"GROQ_API_KEY": "test"})
    @patch.object(g, "_groq_client")
    @patch.object(g, "_groq_json")
    def test_retry_rejects_word_games_and_duplicate_clues(self, request, client):
        for bad in ["Count ten characters ignoring spaces and punctuation.", self.hints[1]]:
            request.reset_mock()
            request.side_effect = [
                {"clues": [{"id": 0, "hints": [bad, *self.hints[1:]]}]},
                {"clues": [{"id": 0, "hints": self.hints}]},
            ]
            stop = g._write_round([self.place], "Labor history")[0]
            self.assertEqual(request.call_count, 2)
            self.assertEqual([c.args[1] for c in request.call_args_list], list(g.GROQ_MODELS))
            self.assertIn("textile workers", request.call_args.args[2])
            self.assertIn("1932", stop["clues"][0])
            self.assertEqual(len(set(stop["clues"])), 3)

    @patch.dict("os.environ", {"GROQ_API_KEY": "test"})
    @patch.object(g, "_groq_write_clues")
    @patch.object(g, "find_wikipedia_places", return_value=[])
    @patch.object(g, "find_landmarks")
    def test_new_hunts_make_fresh_queries_and_do_not_reuse_clues(self, osm, wiki, writer):
        osm.return_value = [self.place]
        writer.side_effect = [
            {g._clue_identity(self.place): self.hints},
            {g._clue_identity(self.place): list(reversed(self.hints))},
        ]
        rounds = [g.generate_places(10, 20, 1, 1, "Hidden History") for _ in range(2)]
        self.assertEqual(osm.call_count, 2)
        self.assertEqual(wiki.call_count, 2)
        self.assertNotEqual(rounds[0][0]["clues"], rounds[1][0]["clues"])

    @patch.dict("os.environ", {"GROQ_API_KEY": "test"})
    @patch.object(g, "_groq_write_clues")
    def test_only_retry_missing_stops_and_keep_completed_sets(self, writer):
        second = dict(self.place, name="Other Site")
        writer.side_effect = [{g._clue_identity(self.place): self.hints}, {}]
        stops = g._write_round([self.place, second], "Labor history")
        self.assertEqual([p["name"] for p in stops], [self.place["name"]])
        self.assertEqual(writer.call_args.args[0], [second])

    @patch.dict("os.environ", {"GROQ_API_KEY": ""})
    def test_no_invented_clues_from_sparse_tags(self):
        with self.assertRaisesRegex(g.PlaceServiceError, "try again"):
            g._write_round([self.place], "Hidden history")

    @patch.object(heritage.requests, "get")
    def test_overview_excludes_photo_captions(self, get):
        get.return_value.text = ('<div class="overview-wrapper"><h2>Overview</h2>'
                                 '<p>Community <b>arts</b> &amp; culture.</p><div>Photo credit</div></div>')
        self.assertEqual(heritage.overview(heritage.URL.split("/wp-json")[0] + "/site/example/"),
                         "Community arts & culture.")

    def test_event_names_survive_but_unverified_signs_are_rejected(self):
        place = dict(self.place, name="Example AIDS Memorial", summary="Dedicated on World AIDS Day.")
        hints = ["This tribute was dedicated on World AIDS Day.", *self.hints[1:]]
        self.assertIn("World AIDS Day", g._validated_clues(place, hints, set())[0])
        hints[-1] = "Look for the brightly lit sign above the door."
        self.assertFalse(g._validated_clues(place, hints, set()))
