
import unittest
from unittest.mock import patch
from app.services import discovery_fallback as d


class GeographicDiscoveryTests(unittest.TestCase):

    def setUp(self):
        self.discover = d.geographic_wikipedia
        # Exercise the actual implementation despite runner isolation.
        if hasattr(self.discover, "mock_calls"):
            self.discover = ORIGINAL

    def test_empty_response(self):
        with patch.object(d, "get", return_value={}):
            self.assertEqual(self.discover((40, -74), 1000), [])

    def test_geographic_discovery_without_catalog(self):
        response = {"query": {"pages": {
            "123": {
                "pageid": 123,
                "title": "Example Community Hall",
                "coordinates": [{"lat": 40.001, "lon": -74}],
                "extract": "A documented community meeting place.",
                "description": "Community hall"
            },
            "124": {"pageid": 124, "title": "Missing coordinates"}
        }}}

        for origin in [(40, -74), (34, -118), (47, -122)]:
            with self.subTest(origin=origin):
                with patch.object(d, "get", return_value=response) as get:
                    rows = self.discover(origin, 1000)
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0]["public_id"], "wikipedia/123")
                    self.assertTrue(rows[0]["summary"])
                    params = get.call_args.args[1]
                    self.assertEqual(params["generator"], "geosearch")
                    self.assertEqual(params["ggscoord"],
                                     f"{origin[0]:.4f}|{origin[1]:.4f}")

    def test_radius_limits(self):
        for radius, expected in [(1, 10), (50000, 10000)]:
            with patch.object(d, "get", return_value={}) as get:
                self.discover((40, -74), radius)
                self.assertEqual(get.call_args.args[1]["ggsradius"],
                                 expected)


ORIGINAL = getattr(d, "_original_geographic_wikipedia",
                   d.geographic_wikipedia)
