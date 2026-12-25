import unittest
from unittest.mock import patch

from app.services import selection
from app.services.place_generator import _distance_meters


def record(name, lat, lon):
    return {
        "name": name,
        "latitude": lat,
        "longitude": lon,
        "tags": {},
        "aliases": [],
        "summary": ""
    }


class SpatialMergeTests(unittest.TestCase):

    def test_distant_candidates_preserved(self):
        rows = [
            record(f"Site {i}", 43 + i * .004, -76)
            for i in range(100)
        ]

        with patch.object(
            selection, "documented_same_building",
            return_value=False
        ) as compare:
            result = selection.merge(rows, _distance_meters)

        self.assertEqual(len(result), 100)
        self.assertEqual(compare.call_count, 0)

    def test_nearby_historical_identity(self):
        rows = [
            record("Former Community Center", 43, -76),
            record("Historic Assembly Hall", 43.001, -76)
        ]

        with patch.object(
            selection, "documented_same_building",
            return_value=True
        ):
            result = selection.merge(rows, _distance_meters)

        self.assertEqual(len(result), 1)

    def test_distinct_nearby_places_preserved(self):
        rows = [
            record("Community Center", 43, -76),
            record("Historic Theater", 43.001, -76)
        ]

        with patch.object(
            selection, "documented_same_building",
            return_value=False
        ):
            result = selection.merge(rows, _distance_meters)

        self.assertEqual(len(result), 2)

    def test_antimeridian(self):
        rows = [
            record("Former Hall", 0, 179.9995),
            record("Historic Hall", 0, -179.9995)
        ]

        with patch.object(
            selection, "documented_same_building",
            return_value=True
        ):
            result = selection.merge(rows, _distance_meters)

        self.assertEqual(len(result), 1)
