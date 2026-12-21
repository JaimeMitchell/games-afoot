import unittest
from unittest.mock import Mock, patch
from app.services.place_generator import (
    PlaceServiceError,
    _normalize_query,
    _fallback_geocode,
    reverse_geocode_neighborhood,
    _nominatim_verify,
    generate_groq_places,
    _distance_meters,
    generate_places,
    build_clues,
    geocode_address,
)

class PlaceGeneratorTests(unittest.TestCase):
    def test_normalize_query(self):
        q = _normalize_query("St. Marks Pl.")
        self.assertIn("Saint Marks", q)
        self.assertIn("Place", q)
        self.assertIn("New York, NY", q)

    @patch("app.services.place_generator._req.get")
    def test_fallback_geocode(self, get_mock):
        resp = Mock()
        resp.json.return_value = [{"lat": "40.7128", "lon": "-74.0060"}]
        get_mock.return_value = resp

        coords = _fallback_geocode("City Hall, New York")
        self.assertEqual(coords, (40.7128, -74.0060))

    @patch("app.services.place_generator.requests.get")
    def test_reverse_geocode_neighborhood(self, get_mock):
        resp = Mock()
        resp.status_code = 200
        resp.json.return_value = {
            "address": {
                "neighbourhood": "East Village",
                "borough": "Manhattan",
                "state": "NY"
            }
        }
        get_mock.return_value = resp

        neighborhood = reverse_geocode_neighborhood(40.7299, -73.9765)
        self.assertEqual(neighborhood, "East Village, Manhattan, NY")

    @patch("app.services.place_generator.requests.get")
    def test_nominatim_verify(self, get_mock):
        resp = Mock()
        resp.status_code = 200
        resp.json.return_value = [{"lat": "40.7339", "lon": "-74.0022"}]
        get_mock.return_value = resp

        lat, lon = _nominatim_verify("Stonewall Inn", "Manhattan, New York, NY", latitude_hint=40.0, longitude_hint=-74.0)
        self.assertEqual(lat, 40.7339)
        self.assertEqual(lon, -74.0022)

    @patch("app.services.place_generator.requests.post")
    @patch.dict("os.environ", {"GROQ_API_KEY": "test-key"})
    def test_generate_groq_places(self, post_mock):
        resp = Mock()
        resp.status_code = 200
        resp.json.return_value = {
            "choices": [{
                "message": {
                    "content": json_content := '{"places": [{"name": "Stonewall Inn", "address": "53 Christopher St", "latitude": 40.7339, "longitude": -74.0022, "post_discovery_story": "Historic LGBTQ site.", "clues": {"clue_1": "A famous riot happened here.", "clue_2": "Look for the rainbow flag.", "clue_3": "Near Christopher Street."}}]}'
                }
            }]
        }
        post_mock.return_value = resp

        places = generate_groq_places("LGBTQI Landmarks", "Manhattan, New York, NY", 1.0, 1, (40.7128, -74.0060))
        self.assertEqual(len(places), 1)
        self.assertEqual(places[0]["name"], "Stonewall Inn")

    def test_distance_meters(self):
        dist = _distance_meters((40.7128, -74.0060), (40.7339, -74.0022))
        self.assertGreater(dist, 1000)

    @patch("app.services.place_generator._nominatim_verify")
    @patch("app.services.place_generator.generate_groq_places")
    @patch("app.services.place_generator.reverse_geocode_neighborhood")
    @patch.dict("os.environ", {"GROQ_API_KEY": "test-key"})
    def test_generate_places(self, rev_geo_mock, gen_groq_mock, nominatim_mock):
        rev_geo_mock.return_value = "Manhattan, New York, NY"
        gen_groq_mock.return_value = [{
            "name": "Stonewall Inn",
            "address": "53 Christopher St",
            "latitude": 40.7339,
            "longitude": -74.0022,
            "post_discovery_story": "Historic LGBTQ site.",
            "clues": {
                "clue_1": "A famous riot took place here involving activists.",
                "clue_2": "Observe the historic plaque and exterior entrance flags.",
                "clue_3": "Located near Christopher Street and 7th Avenue intersection."
            }
        }]
        nominatim_mock.return_value = (40.7339, -74.0022)

        places = generate_places(40.7128, -74.0060, 2.0, 1, "LGBTQI Landmarks")
        self.assertEqual(len(places), 1)
        self.assertEqual(places[0]["name"], "Stonewall Inn")
        self.assertEqual(len(places[0]["clues"]), 3)

    def test_build_clues(self):
        clues = build_clues({}, "Some summary")
        self.assertEqual(len(clues), 3)

    @patch("app.services.place_generator._fallback_geocode")
    def test_geocode_address(self, fb_mock):
        fb_mock.return_value = (40.7128, -74.0060)
        res = geocode_address("New York")
        self.assertEqual(res, (40.7128, -74.0060))
