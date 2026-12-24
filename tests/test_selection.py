from routing_fixture import walking_fixture
import unittest
from unittest.mock import patch
from threading import Event
from time import monotonic

from app import create_app
from app.db import db
from app.services import selection as s, place_generator as g, source_cache as cache


def candidate(i, name=None, **fields):
    return dict(name=name or f"Site {i}", latitude=0, longitude=i / 111195,
                distance=i, route_distance=0, route_progress=i, _kind="hall", _score=100-i/100, **fields)


class PlanningTests(unittest.TestCase):
    def test_identity_merge_and_distinct_neighbors(self):
        rows = [
            candidate(1, "Example Hall", tags={"historic": "yes", "alt_name": "Former Hall"}),
            candidate(54, "Former Hall", summary="Detailed history"),
            candidate(25, "Adjacent monument"),
            candidate(200, "Example Hall"),
        ]
        out = s.merge(rows, g._distance_meters)
        self.assertEqual(len(out), 3)
        self.assertEqual(out[0]["summary"], "Detailed history")
        self.assertEqual(out[0]["tags"]["historic"], "yes")

    def test_adjacent_institutions_need_evidence_of_shared_identity(self):
        rows = [candidate(1, "LGBT Community Center"), candidate(35, "Lesbian and Gay Community Center")]
        self.assertEqual(len(s.merge(rows, g._distance_meters)), 2)
        for row in rows:
            row["tags"] = {"wikidata": "Q123"}
        merged = s.merge(rows, g._distance_meters)
        self.assertEqual(len(merged), 1)
        self.assertIn(rows[1]["name"], s.source_names(merged[0]))

    def test_provider_failure_uses_only_this_stops_source_sentences(self):
        with patch.dict("os.environ", {"GROQ_API_KEY": ""}):
            for subject in ("Glassworkers", "Printmakers"):
                facts = [
                    f"{subject} organized a cooperative here in 1923.",
                    f"The courtyard hosted workshops led by {subject} every summer.",
                    f"Apprentices learned their craft alongside experienced {subject}.",
                ]
                place = candidate(1, "Example Hall", overview=" ".join(facts))
                clues = g._write_round([place], subject)[0]["clues"]
                self.assertCountEqual([c.rstrip(".") for c in clues], [f.rstrip(".") for f in facts])

    def test_short_form_is_derived_from_source(self):
        row = candidate(1, "Example Arts Society Uptown Office",
                        overview="Example Arts Society (EAS) started in a workshop.")
        self.assertEqual(g._mask_generated_answer("EAS opened in 1940.", row), "It opened in 1940.")
        self.assertEqual(g._mask_generated_answer("Example Arts Society hosted classes.", row),
                         "It hosted classes.")

    def test_mask_uses_source_noun_after_possessive(self):
        site = candidate(1, "Sample Arts School", summary="She founded the school in 1910.")
        self.assertEqual(g._mask_generated_answer("She relocated her experimental Sample Arts School.", site),
                         "She relocated her experimental school.")
        self.assertEqual(g._hide_address("It grew on East 11th and 12th Streets in 1920.", {}),
                         "It grew in 1920.")

    def test_address_redaction_does_not_supply_canned_directions(self):
        text = "Local artists opened their first gallery on Orchard Lane in 1978."
        self.assertEqual(g._hide_address(text, {}), "Local artists opened their first gallery in 1978.")

    def test_weighted_rank_and_spacing(self):
        rich = candidate(300, heritage_url="source", eras=["1970s"], topics=["arts"])
        rich["route_distance"] = 300
        self.assertAlmostEqual(s.score(rich, "arts", "x"*450, 400, 1609), 83.75)
        self.assertGreater(rich["_score"], s.score(candidate(2), "arts", "", 400, 1609))
        chosen = s.choose([candidate(i) for i in [1, 5, 26, 51, 150]], 5, None, g._distance_meters)
        self.assertEqual(len(chosen), 3)
        for p in chosen:
            others = [g._distance_meters(s.point(p), s.point(q)) for q in chosen if p != q]
            self.assertGreater(min(others), 22.86)
            self.assertLessEqual(sum(x <= 40 for x in others), 1)

    def test_variety_and_substitution(self):
        pool = [candidate(i) for i in [100, 200, 300, 400]]
        pool[-1]["_kind"] = "museum"
        route = [(0,0),(0,.01)]
        with patch.object(g, "_write_round", side_effect=lambda batch, _: [p for p in batch if p["distance"] != 100]) as writer:
            out = g._fill(pool, 2, route, "history")
        self.assertEqual([p["distance"] for p in out], [200,400])
        self.assertEqual([p["distance"] for p in writer.call_args.args[0]], [200])

    def test_failed_branch_does_not_discard_another_with_the_same_name(self):
        first = candidate(100, "Shared name")
        second = candidate(300, "Shared name")
        with patch.object(g, "_write_round", side_effect=[[], [second]]) as writer:
            self.assertEqual(g._fill([first, second], 1, None, "history"), [second])
        self.assertEqual(writer.call_args.args[0], [second])

    def test_unrequested_stop_cannot_enter_the_route(self):
        with patch.object(g, "_write_round", return_value=[candidate(500, "Shared name")]):
            with self.assertRaises(g.PlaceServiceError):
                g._fill([candidate(100, "Shared name")], 1, None, "history")

    def test_new_hunt_prefers_new_live_places_and_keeps_reserves(self):
        rows = [candidate(i, tags={"historic": "monument"}) for i in range(100, 601, 100)]
        with patch.object(g, "find_landmarks", return_value=rows) as search, \
             patch.object(g, "find_wikipedia_places", return_value=[]), \
             patch.object(g, "_write_round", side_effect=lambda batch, _: batch):
            first = g.generate_places(0, 0, 1, 3, "Hidden History")
            names = {p["name"] for p in first}
            second = g.generate_places(0, 0, 1, 3, "Hidden History", previous_names=names)
            self.assertEqual(len(second), 3)
            self.assertTrue(names.isdisjoint(p["name"] for p in second))
            search.return_value = first
            third = g.generate_places(0, 0, 1, 3, "Hidden History", previous_names=names)
            self.assertEqual(names, {p["name"] for p in third})
            self.assertEqual(search.call_count, 3)

    def test_empty_sources_never_seed_a_hunt(self):
        with patch.object(g, "find_landmarks", return_value=[]), \
             patch.object(g, "find_wikipedia_places", return_value=[]), \
             patch.object(g, "_write_round") as writer:
            with self.assertRaises(g.PlaceServiceError):
                g.generate_places(12, 13, 1, 4, "Hidden History")
            writer.assert_not_called()

    def test_no_coordinate_defaults_for_invalid_source_rows(self):
        for invalid in (None, False, "", "nan", "inf", 91):
            with self.subTest(latitude=invalid):
                row = dict(name="Example", latitude=invalid, longitude=0)
                self.assertIsNone(g._live_candidate(row, (0, 0), 1609, None, 400))

    def test_enrichment_budget(self):
        gate = Event()
        start = monotonic()
        try:
            with patch.object(g, "ENRICH_SECONDS", .03), patch.object(g.heritage, "overview", side_effect=lambda _: gate.wait(3)):
                g._enrich([candidate(1, heritage_url="slow"), candidate(2, summary="x"*500)])
            self.assertLess(monotonic()-start, .5)
        finally:
            gate.set()

    def test_cache_reuse_expiration_and_upsert(self):
        app = create_app({"SQLALCHEMY_DATABASE_URI":"sqlite:///:memory:", "TESTING":True})
        with app.app_context(), patch.object(g.heritage, "overview", side_effect=["first", "second"]) as get:
            db.create_all()
            for _ in range(2):
                row = candidate(10, heritage_url="public")
                g._enrich([row])
                self.assertEqual(row["overview"], "first")
            get.assert_called_once()
            with patch.object(cache, "time", return_value=4000000000):
                g._enrich([row])
                self.assertEqual(row["overview"], "second")
                self.assertEqual(cache.exchange(["history-v3:public"]), {"history-v3:public":{"overview":"second"}})

    def test_short_hunt_response(self):
        self.enterContext(patch("app.services.selection.walking_matrix", side_effect=walking_fixture))
        app = create_app({"SQLALCHEMY_DATABASE_URI":"sqlite:///:memory:", "TESTING":True})
        c = app.test_client()
        h = c.post("/hunts", json=dict(start_latitude=0,start_longitude=0,distance=1,num_sites=6,game_type="history")).json
        url = f"/hunts/{h['id']}/generate_locations"
        with patch("app.routes.game_routes.generate_places", return_value=[candidate(i) for i in range(5)]):
            for _ in range(2):
                self.assertEqual(c.post(url, json={}).json, dict(status="short", requested=6, available=5))

    def test_answer_acronym_and_punctuation(self):
        place = candidate(1, "ABC Writers-Hall")
        self.assertEqual(g._mask_generated_answer("The Arts Book Club Writers‑Hall opened today.", place),
                         "It opened today.")

    def test_expansion_uses_wider_route_only_on_request(self):
        route = [(0,0), (.03,0)]
        row = candidate(1, "Historic Hall", tags={"historic":"building"})
        row.update(latitude=.015, longitude=.004)
        with patch.object(g, 'find_landmarks', return_value=[row]), patch.object(g, 'find_wikipedia_places', return_value=[]), patch.object(g, '_write_round', side_effect=lambda batch, theme: batch):
            with self.assertRaises(g.PlaceServiceError):
                g.generate_places(0,0,1,1,"Hidden History",route)
            self.assertEqual(len(g.generate_places(0,0,2,1,"Hidden History",route,expanded=True)),1)

    def test_generation_deadline_bounds_unresponsive_sources(self):
        gate = Event()
        def slow(*args, **kwargs):
            gate.wait(3)
            return []
        try:
            start = monotonic()
            with patch.object(g, "GENERATION_SECONDS", .04), patch.object(g, "find_landmarks", slow), patch.object(g, "find_wikipedia_places", slow):
                with self.assertRaises(g.PlaceServiceError):
                    g.generate_places(12, 13, 1, 6, "Hidden History")
            self.assertLess(monotonic()-start, .5)
        finally:
            gate.set()


class TotalDistanceTests(unittest.TestCase):
    def test_one_way_and_round_trip_use_different_budgets(self):
        pool = [candidate(100), candidate(200), candidate(300)]
        origin = (0, 0)
        def matrix(points):
            return [[abs(a[1] - b[1]) * 111195 for b in points] for a in points]
        with patch.object(s, "walking_matrix", side_effect=matrix):
            one = s.choose_round_trip(pool, 3, g._distance_meters, (origin, 350, {}, False))
            loop = s.choose_round_trip(pool, 3, g._distance_meters, (origin, 350, {}, True))
        self.assertEqual(len(one), 3)
        self.assertEqual(len(loop), 1)
