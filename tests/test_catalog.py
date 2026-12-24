import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import create_app
from app.db import db
from app.models.source import CatalogPlace
from app.services import catalog, place_generator as game
from scripts.import_catalog import load, record, snapshot


class CatalogTests(unittest.TestCase):
    def setUp(self):
        app = create_app({"TESTING": True, "USE_BUNDLED_CATALOG": False, "SQLALCHEMY_DATABASE_URI": "sqlite://"})
        context = app.app_context()
        context.push()
        self.addCleanup(context.pop)
        db.create_all()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name)/"places.gz"
        rows = [
            record("test", 1, "Clock Tower", 179.999, 10, "Historic tower",
                   "The bell first rang in 1875. The tower overlooks a cobbled market square. "
                   "Local artisans designed the bronze clock face."),
            record("test", 2, "Town Hall", -179.997, 10, "Historic hall",
                   "The council opened this building in 1930. The carved doors face the harbor. "
                   "A tiled roof covers the assembly chamber."),
            record("test", 3, "Restricted", 179.999, 10, "Historic", "", False),
            record("test", 4, "Bad coordinates", 181, 95, "Tower", ""),
        ]
        with patch("scripts.import_catalog.read", return_value={}):
            snapshot(rows, path)
        load(path)
        load(path)

    @patch.object(game, "settled", side_effect=AssertionError("unexpected network discovery"))
    def test_local_repeat_and_dateline(self, network):
        self.assertEqual(db.session.query(CatalogPlace).count(), 3)
        self.assertEqual(len(catalog.nearby((10, 179.998), 1000, None, 0)), 2)
        args = (10, 179.998, 1, 1, "Hidden History")
        first = game.generate_places(*args)[0]
        second = game.generate_places(*args, previous_names=[first["name"]])[0]
        self.assertNotEqual(first["name"], second["name"])
        for stop in (first, second):
            self.assertEqual(len(set(stop["clues"])), 3)

    def test_database_records_survive_empty_bundle(self):
        from flask import current_app
        with patch.dict(current_app.config, {"USE_BUNDLED_CATALOG": True}), patch.object(catalog, "_bundled", return_value=[]):
            self.assertEqual(len(catalog.nearby((10, 179.998), 1000, None, 0)), 2)

    @patch.dict(os.environ, {"CATALOG_ONLY": "1"})
    def test_no_matches(self):
        with self.assertRaises(game.InsufficientCoverage):
            game.generate_places(0, 0, 1, 4, "Hidden History")

    def test_theme_evidence(self):
        self.assertFalse(game._relevant(dict(name="Black Stone Tower"), "black history"))
        self.assertTrue(game._relevant(dict(name="Hall", summary="African American musicians played here."), "black history"))
        self.assertFalse(game._relevant(dict(name="Park Avenue Viaduct", source="nrhp"), "green spaces"))


class LandmarkImportTests(unittest.TestCase):
    def test_shared_lot_uses_individual_footprints(self):
        from scripts.import_catalog import landmark_point

        def fixture(x, width):
            ring = [[x, 40.7], [x+width, 40.7], [x+width, 40.70002], [x, 40.70002], [x, 40.7]]
            return landmark_point(dict(properties=dict(latitude="0", longitude="0", bbl="0"),
                                       geometry=dict(type="MultiPolygon", coordinates=[[ring]])))

        first = fixture(-74, .00002)
        self.assertEqual(first[2], "footprint")
        self.assertNotEqual(first[:2], fixture(-74.01, .00002)[:2])
        self.assertEqual(fixture(-74, .01)[2], "context")


class StoryTests(unittest.TestCase):
    def test_person_and_action_outrank_dates_and_tags(self):
        site = dict(name="Example Hall", heritage_url="source", overview=(
            "This site was a gay club from 1963 to 1974. "
            "In 1965, gay musicians organized a benefit concert in this building to fund a free clinic. "
            "Volunteers converted the former ticket booth into a reception desk. "
            "The clinic provided free evening appointments to factory workers after their shifts."))
        clues = game._source_clues(site, "LGBTQI Landmarks", set())
        self.assertEqual(len(clues), 3)
        self.assertIn("benefit concert", clues[0])
        self.assertIn("factory workers", " ".join(clues))

    def test_rewording_the_same_event_is_not_a_new_fact(self):
        self.assertFalse(game._distinct_facts([
            "In 1974, volunteers opened a free neighborhood clinic here.",
            "Volunteers opened a free neighborhood clinic in this building in 1974."]))


class RouteCoverageTests(unittest.TestCase):
    @patch.dict(os.environ, {"CATALOG_ONLY": "1"})
    def test_union_square_walk_from_release_catalog(self):
        app = create_app({"TESTING": True, "USE_BUNDLED_CATALOG": True,
                          "SQLALCHEMY_DATABASE_URI": "sqlite://"})
        route = [[40.731, -73.9765], [40.730, -73.980], [40.7346, -73.9897], [40.7359, -73.9903]]
        with app.app_context():
            for theme in ("LGBTQI History", "Women's History", "Green spaces",
                          "Architecture & design", "Hidden History"):
                with self.subTest(theme=theme):
                    stops = game.generate_places(*route[0], 1, 6, theme, route_coordinates=route)
                    self.assertEqual(len({s["name"] for s in stops}), 6)
                    for stop in stops:
                        self.assertEqual(len(set(stop["clues"])), 3)
                        if theme in ("LGBTQI History", "Women's History"):
                            self.assertTrue(game.themes.evidence(
                                {"name": "", "summary": stop["clues"][0]}, theme), stop)

    def test_unrelated_opening_is_replaced_by_the_subject(self):
        hints = ["An Episcopal parish hosted an Alcoholics Anonymous meeting here.",
                 "Gay activists organized a community health campaign here in 1982.",
                 "Volunteers distributed leaflets to residents along the avenue."]
        place = dict(name="Sample Parish", summary=" ".join(hints))
        clues = game._themed_clues(place, hints, set(), "LGBTQI history")
        self.assertEqual(clues[0], hints[1])
        place["tags"] = {"lgbtq": "primary"}
        place["summary"] = hints[0] + " " + hints[2] + " Local residents restored the church in 1983."
        self.assertFalse(game._source_clues(place, "LGBTQI history", set()))
