import unittest
from unittest.mock import Mock, patch

from app.services.place_generator import (
    PlaceServiceError,
    _overpass_query,
    build_clues,
    find_landmarks,
    find_wikipedia_places,
    generate_places,
)


class PlaceGeneratorTests(unittest.TestCase):
    def test_progressive_clues_mask_the_name_until_the_final_clue(self):
        place = {
            "name": "Pioneer Memorial",
            "latitude": 47.6,
            "longitude": -122.3,
            "tags": {
                "historic": "memorial",
                "inscription": "Pioneer Memorial, 1920",
                "addr:street": "Pine Street",
                "start_date": "1920",
            },
        }

        clues = build_clues(
            place,
            "Pioneer Memorial honors the people who founded the town. "
            "The memorial was dedicated in 1920.",
        )

        self.assertEqual(len(clues), 3)
        self.assertNotIn("pioneer memorial", clues[0].casefold())
        self.assertNotIn("pioneer memorial", clues[1].casefold())
        self.assertIn("Pioneer Memorial", clues[2])
        self.assertIn("Pine Street", clues[2])

    def test_osm_tag_fallback_also_hides_the_name_until_the_final_clue(self):
        place = {
            "name": "Pioneer Memorial",
            "tags": {
                "historic": "memorial",
                "inscription": "Pioneer Memorial, 1920",
                "artist_name": "A. Artist",
                "addr:street": "Pine Street",
            },
        }

        clues = build_clues(place, "")

        self.assertEqual(len(clues), 3)
        self.assertTrue(all("pioneer memorial" not in clue.casefold() for clue in clues[:2]))
        self.assertIn("Pioneer Memorial", clues[2])

    @patch("app.services.place_generator.requests.post")
    def test_overpass_request_uses_public_api_user_agent_and_radius(self, post):
        response = Mock()
        response.json.return_value = {
            "elements": [
                {
                    "type": "node",
                    "id": 8,
                    "lat": 47.6062,
                    "lon": -122.3321,
                    "tags": {"name": "Named Memorial", "historic": "memorial"},
                }
            ]
        }
        post.return_value = response

        landmarks = find_landmarks(
            47.6062, -122.3321, 1609, 1, "Hidden history"
        )

        self.assertEqual(landmarks[0]["name"], "Named Memorial")
        self.assertEqual(
            post.call_args.kwargs["headers"]["User-Agent"].split("/")[0],
            "GamesAfoot",
        )
        self.assertEqual(post.call_args.kwargs["timeout"], (1, 5))
        self.assertIn(
            "around:1609,47.6062,-122.3321",
            post.call_args.kwargs["data"]["data"],
        )

    @patch("app.services.place_generator.requests.get")
    def test_wikipedia_geosearch_requests_nearby_page_coordinates_and_extracts(self, get):
        response = Mock()
        response.json.return_value = {
            "query": {
                "pages": {
                    "1": {
                        "title": "Nearby landmark",
                        "coordinates": [{"lat": 40.73, "lon": -73.97}],
                        "extract": "A nearby historical place.",
                    }
                }
            }
        }
        get.return_value = response

        pages = find_wikipedia_places(40.7299, -73.9765, 6437, 4)

        self.assertEqual(pages[0]["name"], "Nearby landmark")
        self.assertIn("coordinates", get.call_args.kwargs["params"]["prop"])
        self.assertEqual(get.call_args.kwargs["timeout"], (1, 3.5))
        self.assertIn("User-Agent", get.call_args.kwargs["headers"])

    def test_custom_theme_uses_broad_osm_filters_and_wikipedia_fallback(self):
        query = _overpass_query(40.7299, -73.9765, 6437, "DYKE HISTORY")
        self.assertIn('["historic"]', query)
        self.assertIn('["tourism"="museum"]', query)
        self.assertIn('["leisure"="park"]', query)

        places = [
            {
                "name": "Lesbian Herstory Archives",
                "latitude": 40.6895,
                "longitude": -73.9729,
                "tags": {},
                "distance": 4500,
                "summary": "A community archive about lesbian history.",
            },
        ]
        with patch(
            "app.services.place_generator.find_landmarks",
            return_value=[],
        ), patch(
            "app.services.place_generator.find_wikipedia_places",
            return_value=places,
        ):
            result = generate_places(
                40.7299, -73.9765, 4, 4, "DYKE HISTORY"
            )

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["name"], "Lesbian Herstory Archives")
        self.assertEqual(len(result[0]["clues"]), 3)

    def test_wikipedia_fallback_survives_overpass_failure(self):
        place = {
            "name": "Nearby History",
            "latitude": 40.7,
            "longitude": -73.97,
            "tags": {},
            "distance": 1000,
            "summary": "A history page.",
        }
        with patch(
            "app.services.place_generator.find_landmarks",
            side_effect=PlaceServiceError("Overpass timeout"),
        ), patch(
            "app.services.place_generator.find_wikipedia_places",
            return_value=[place],
        ):
            result = generate_places(
                40.7299, -73.9765, 4, 4, "DYKE HISTORY"
            )

        self.assertEqual(result[0]["name"], "Nearby History")


if __name__ == "__main__":
    unittest.main()
