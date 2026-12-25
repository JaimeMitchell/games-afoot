import unittest
from unittest.mock import patch
from app.services import discovery_fallback as d


class GeographicSearchConstraintsTests(unittest.TestCase):

    @patch.object(d, "get", return_value={})
    def test_geographic_search(self, get):
        for center in [
            (41.927, -73.997),
            (37.761, -122.435),
            (32.407, -87.021)
        ]:
            with self.subTest(center=center):
                d.wiki_search(
                    "civil rights", "",
                    center=center, radius=1600
                )

                params = get.call_args.args[1]
                search = params["gsrsearch"]

                self.assertIn("nearcoord:3km,", search)
                self.assertIn("civil rights", search)

    @patch.object(d, "get")
    def test_invalid_coordinates(self, get):
        with self.assertRaises(ValueError):
            d.wiki_search(
                "history", "",
                center=(100, 200)
            )

        get.assert_not_called()

    @patch.object(d, "get", return_value={})
    def test_locality_search_compatibility(self, get):
        d.wiki_search("history", "Example City")

        self.assertEqual(
            get.call_args.args[1]["gsrsearch"],
            "history Example City"
        )
