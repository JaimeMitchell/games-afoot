import unittest
from unittest.mock import Mock, patch

from app.services.place_generator import (
    PlaceServiceError,
    build_clues,
    find_landmarks,
    find_themed_wikipedia_places,
    find_wikipedia_places,
    geocode_address,
    generate_places,
)


def _confirm_at_hint(name, region, viewbox, latitude_hint=None, longitude_hint=None):
    return (latitude_hint, longitude_hint)


class PlaceGeneratorTests(unittest.TestCase):
    @patch.dict("os.environ", {"GROQ_API_KEY": ""})
    @patch("app.services.place_generator.find_themed_wikipedia_places", return_value=[])
    @patch("app.services.place_generator._post_overpass")
    def test_theme_aliases_keep_tagged_stops_and_only_widen_when_needed(self, post, wiki):
        def node(name, lat, lon, **tags):
            return {"lat": lat, "lon": lon, "tags": {"name": name, "amenity": "bar", **tags}}

        post.return_value = {"elements": [
            node("Generic", 10.002, 20),
            node("First", 10.0021, 20, lgbtq="primary"),
            node("Second", 10.005, 20.002, lgbt="yes"),
            node("Third", 10.008, 20, description="Queer arts centre"),
            node("Behind", 9.999, 20, lgbtq="yes"),
            node("Far", 10.006, 20.005, lgbtq="yes"),
            node("Unrelated", 10.004, 20, lgbtq="no"),
        ]}
        def names(theme, count):
            stops = generate_places(10, 20, 1, count, theme, [[10, 20], [10.01, 20]])
            return [stop["name"] for stop in stops]

        for term in ("LGBT", "LGBTQ", "LGBTQI", "LGBTQIA+"):
            self.assertEqual(names(term, 5), ["First", "Second", "Third"])
            self.assertEqual(wiki.call_args.args[4], "LGBT")
        self.assertEqual(names("LGBTQI", 2), ["First", "Third"])

    @patch("app.services.place_generator.requests.get")
    def test_theme_search_uses_local_categories_for_acronym_variants(self, get):
        get.return_value.json.return_value = {"query": {"pages": {"1": {
            "title": "Example Hall", "coordinates": [{"lat": 10.005, "lon": 20}],
            "categories": [{"title": "Category:LGBT history"}],
        }}}}
        for theme in ("LGBT landmarks", "LGBTQI landmarks"):
            places = find_themed_wikipedia_places(10, 20, 1609, 1, theme)
            self.assertEqual([p["name"] for p in places], ["Example Hall"])
        queries = [call.kwargs["params"]["gsrsearch"] for call in get.call_args_list]
        self.assertEqual(queries[0], queries[1])
        self.assertIn("nearcoord:", queries[0])

    @patch("app.services.place_generator.requests.get")
    def test_fuzzy_venue_and_ambiguous_queries_require_selection(self, get):
        other = {"lat": "12", "lon": "30", "name": "Blue River Arts and Dance",
                 "display_name": "Blue River Arts and Dance, Other Town"}
        for rows in ([other], [other, {"lat": "13", "lon": "31", "name": "Blue Dance"}]):
            get.return_value.json.return_value = rows
            result = geocode_address("Blue Dance, My Town")
            self.assertEqual(get.call_args.kwargs["params"]["q"], "Blue Dance, My Town")
            self.assertEqual(len(result["matches"]), len(rows))
            self.assertEqual(result["matches"][0]["label"], other["display_name"])
            self.assertNotIn("latitude", result)

    @patch("app.services.place_generator.requests.get")
    def test_pasted_coordinates_skip_geocoding(self, get):
        self.assertEqual(geocode_address("-12.345, 123.45"), {"latitude": -12.345, "longitude": 123.45})
        self.assertIsNone(geocode_address("91.1, 181.1"))
        get.assert_not_called()

    @patch.dict("os.environ", {"GROQ_API_KEY": ""})
    @patch("app.services.place_generator.find_wikipedia_places", return_value=[])
    @patch("app.services.place_generator.find_landmarks")
    def test_short_and_long_destination_hunts_restore_ordered_stops(self, landmarks, _wiki):
        from app import create_app

        app = create_app({"SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:", "TESTING": True})
        client = app.test_client()
        for end in (40.76, 41.75, 42.0):
            with self.subTest(end=end):
                hunt = client.post("/hunts", json={
                    "start_latitude": 40.75, "start_longitude": -74.0,
                    "distance": 1, "num_sites": 4, "game_type": "Hidden History",
                }).get_json()
                route = [(40.75, -74.0), (end, -74.0)]
                landmarks.return_value = [
                    {"name": f"Memorial {i}", "latitude": 40.75 + (end - 40.75) * i / 5,
                     "longitude": -74.0, "distance": i * 200, "tags": {"historic": "memorial"}}
                    for i in (4, 3, 2, 1)
                ]
                path = f"/hunts/{hunt['id']}"
                result = client.post(path + "/generate_locations", json={"route_coordinates": route})
                self.assertEqual(result.status_code, 201, result.get_json())
                self.assertEqual(landmarks.call_args.kwargs["route_coordinates"], route)
                stops = client.get(path + "/progress").get_json()["stops"]
                self.assertEqual([stop["name"] for stop in stops], [f"Memorial {i}" for i in range(1, 5)])

    def test_route_rejects_stops_behind_start_beyond_finish_and_far_to_the_side(self):
        from app.services.place_generator import _forward_stops

        route = [(40, -74), (40.01, -74)]
        places = [
            {"latitude": lat, "longitude": lon}
            for lat, lon in [(40.0103, -74), (40.008, -74), (40.005, -73.997),
                             (39.9997, -74), (40.002, -74), (40, -74)]
        ]
        self.assertEqual(_forward_stops(places, route), [places[4], places[1]])
        self.assertEqual(_forward_stops(places, route[::-1]), [places[1], places[4]])

    def test_route_progress_alone_cannot_send_players_away_from_the_finish(self):
        from app.services.place_generator import _forward_stops

        route = [(0, 0), (0.01, 0)]
        places = [{"latitude": lat, "longitude": lon} for lat, lon in
                  [(0.009, 0), (0.0091, 0.001), (0.0098, 0)]]
        self.assertEqual(_forward_stops(places, route), [places[0], places[2]])

    @patch("app.services.place_generator._generate_places")
    def test_all_sources_reject_a_route_with_only_backward_stops(self, generate):
        generate.return_value = [{"latitude": 0, "longitude": -0.0005}]
        with self.assertRaisesRegex(PlaceServiceError, "No stops found ahead"):
            generate_places(0, 0, 1, 4, "Custom", route_coordinates=[[0, 0], [0, 0.01]])

    def test_destination_route_still_rejects_invalid_coordinates_and_sizes(self):
        from app.services.place_generator import _validate_route_coordinates

        origin = (40.75, -74.0)
        for route in ([origin], [origin] * 251, [origin, (91, 0)], [origin, (0, float("nan"))]):
            with self.assertRaises(ValueError):
                _validate_route_coordinates(route)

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

    def test_masking_landmark_name_preserves_sentence_grammar(self):
        place = {"name": "Tweed Courthouse", "tags": {}}
        clues = build_clues(
            place,
            "The Tweed Courthouse is a historic courthouse. "
            "It was designed in the Second Empire style.",
        )
        title_case_clues = build_clues(
            place,
            "Tweed Courthouse is a historic courthouse. "
            "It stands in Lower Manhattan.",
        )

        self.assertEqual(clues[0], "It was designed in the Second Empire style")
        self.assertEqual(title_case_clues[0], "It stands in Lower Manhattan")
        self.assertNotIn("the this landmark", clues[0].casefold())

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
        self.assertEqual(post.call_args.kwargs["timeout"], (3, 12))
        self.assertIn(
            "around:1609,47.6062,-122.3321",
            post.call_args.kwargs["data"]["data"],
        )

    @patch("app.services.place_generator.requests.post")
    def test_overpass_destination_search_keeps_only_places_on_route(self, post):
        response = Mock()
        response.json.return_value = {
            "elements": [
                {
                    "type": "node",
                    "id": 1,
                    "lat": 40.71,
                    "lon": -74.006,
                    "tags": {"name": "On-route memorial", "historic": "memorial"},
                },
                {
                    "type": "node",
                    "id": 2,
                    "lat": 40.71,
                    "lon": -74.02,
                    "tags": {"name": "Off-route memorial", "historic": "memorial"},
                },
            ]
        }
        post.return_value = response
        route = [[40.70, -74.006], [40.72, -74.006]]

        places = find_landmarks(
            40.70,
            -74.006,
            1609,
            2,
            "Hidden history",
            filters=['["historic"]'],
            route_coordinates=route,
        )

        self.assertEqual([place["name"] for place in places], ["On-route memorial"])
        self.assertIn("around:400,", post.call_args.kwargs["data"]["data"])

    @patch("app.services.place_generator.requests.get")
    def test_wikipedia_geosearch_requests_nearby_page_coordinates_and_extracts(self, get):
        response = Mock()
        response.json.return_value = {
            "query": {
                "pages": {
                    "1": {
                        "title": "Nearby landmark",
                        "description": "Historic building in Manhattan",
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
        self.assertIn("description", get.call_args.kwargs["params"]["prop"])
        self.assertEqual(get.call_args.kwargs["timeout"], (2, 8))
        self.assertIn("User-Agent", get.call_args.kwargs["headers"])

    @patch("app.services.place_generator.requests.get")
    def test_address_lookup_uses_nominatim_with_an_identifying_user_agent(self, get):
        response = Mock()
        response.json.return_value = [{"lat": "40.7128", "lon": "-74.0060"}]
        get.return_value = response

        result = geocode_address("New York City")

        self.assertEqual(result, {"latitude": 40.7128, "longitude": -74.006})
        self.assertEqual(
            get.call_args.args[0],
            "https://nominatim.openstreetmap.org/search",
        )
        self.assertIn("GamesAfoot", get.call_args.kwargs["headers"]["User-Agent"])

    def test_wikipedia_fallback_skips_geographic_overviews(self):
        response = Mock()
        response.json.return_value = {
            "query": {
                "pages": {
                    "1": {
                        "title": "Manhattan",
                        "description": "Borough in New York City",
                        "coordinates": [{"lat": 40.7128, "lon": -74.0060}],
                        "extract": "A borough overview.",
                    },
                    "2": {
                        "title": "New York City Hall",
                        "description": "Seat of New York City's government",
                        "coordinates": [{"lat": 40.7128, "lon": -74.0060}],
                        "extract": "A historic government building.",
                    },
                }
            }
        }
        with patch("app.services.place_generator.requests.get", return_value=response):
            places = find_wikipedia_places(40.7128, -74.0060, 3219, 4)

        self.assertEqual([place["name"] for place in places], ["New York City Hall"])

    def test_clues_remove_pronunciations_nicknames_and_street_names(self):
        place = {
            "name": "Stonewall Inn",
            "tags": {"addr:street": "Christopher Street"},
        }
        summary = (
            "Stonewall Inn (STOHN-wall) is a gay bar and tavern. "
            "It is colloquially known as the Stonewall and hosted the 1969 Stonewall riots "
            "on Christopher Street near First Avenue."
        )

        clues = build_clues(place, summary)

        self.assertNotIn("STOHN-wall", clues[0])
        self.assertNotIn("colloquially known", clues[1])
        self.assertNotIn("Christopher Street", clues[0] + clues[1])
        self.assertNotIn("First Avenue", clues[0] + clues[1])
        self.assertNotIn("First the street", clues[0] + clues[1])
        self.assertNotIn("stonewall", (clues[0] + clues[1]).casefold())
        self.assertIn("hosted the 1969 riots", clues[0])

    def test_clues_mask_disambiguated_titles_and_alternate_names(self):
        clues = build_clues(
            {
                "name": "Cubbyhole (lesbian bar)",
                "tags": {},
                "description": "Lesbian bar in Manhattan, New York",
            },
            "Cubbyhole is a lesbian bar in Manhattan. "
            "The bar is sometimes written as Cubby Hole or Cubby, in the West Village.",
        )

        self.assertNotIn("cubbyhole", (clues[0] + clues[1]).casefold())
        self.assertNotIn("cubby hole", (clues[0] + clues[1]).casefold())
        self.assertNotIn("cubby", (clues[0] + clues[1]).casefold())
        self.assertIn("West Village", clues[0])

    @patch("app.services.place_generator.requests.get")
    def test_dyke_theme_search_expands_lgbtq_terms(self, get):
        response = Mock()
        response.json.return_value = {
            "query": {
                "pages": {
                    "1": {
                        "title": "Lesbian Herstory Archives",
                        "description": "Archive and museum in Brooklyn",
                        "coordinates": [{"lat": 40.6619, "lon": -73.9803}],
                        "extract": "A lesbian history archive founded in New York City.",
                    }
                }
            }
        }
        get.return_value = response

        places = find_themed_wikipedia_places(
            40.7299, -73.9765, 6437, 4, "Dyke History"
        )

        self.assertEqual(places[0]["name"], "Lesbian Herstory Archives")
        search = get.call_args_list[0].kwargs["params"]["gsrsearch"].casefold()
        self.assertIn("lesbian", search)
        self.assertIn("lgbtq", search)
        self.assertNotIn("stonewall", search)
        self.assertNotIn("lesbian herstory archives", search)
        self.assertEqual(get.call_args_list[0].kwargs["params"]["colimit"], "max")

    @patch("app.services.place_generator.requests.get")
    def test_lgbtqi_theme_returns_relevant_nyc_landmarks_with_one_mile_radius(self, get):
        response = Mock()
        response.json.return_value = {
            "query": {
                "pages": {
                    "1": {
                        "title": "Stonewall Inn",
                        "description": "LGBTQ historic site in New York City",
                        "coordinates": [{"lat": 40.7339, "lon": -74.0022}],
                        "extract": "A gay bar and historic site in Manhattan.",
                    },
                    "2": {
                        "title": "Stuyvesant Town",
                        "description": "Residential development in Manhattan",
                        "coordinates": [{"lat": 40.731, "lon": -73.978}],
                        "extract": "An LGBTQ residential development.",
                    },
                }
            }
        }
        get.return_value = response

        places = find_themed_wikipedia_places(
            40.7128, -74.0060, 1609, 4, "LGBTQI Landmarks"
        )

        self.assertEqual([place["name"] for place in places], ["Stonewall Inn"])
        search = get.call_args_list[0].kwargs["params"]["gsrsearch"].casefold()
        self.assertIn("lgbtqi", search)
        self.assertNotIn("stonewall", search)
        self.assertIn("lesbian", search)
        self.assertEqual(get.call_args_list[0].kwargs["params"]["colimit"], "max")

    @patch("app.services.place_generator.requests.get")
    def test_sparse_theme_uses_nearby_wikipedia_geosearch(self, get):
        primary = Mock()
        primary.json.return_value = {"query": {"pages": {}}}
        expanded = Mock()
        expanded.json.return_value = {"query": {"pages": {}}}
        nearby = Mock()
        nearby.json.return_value = {
            "query": {
                "pages": {
                    "1": {
                        "title": "Gay Liberation Monument",
                        "description": "Monument in New York City",
                        "coordinates": [{"lat": 40.73359, "lon": -74.00243}],
                        "extract": "A monument commemorating gay rights.",
                    }
                }
            }
        }
        get.side_effect = [primary, expanded, nearby]

        places = find_themed_wikipedia_places(
            40.7128, -74.0060, 1609, 1, "LGBTQI Landmarks"
        )

        self.assertEqual([place["name"] for place in places], ["Gay Liberation Monument"])
        self.assertEqual(
            get.call_args_list[2].kwargs["params"]["generator"],
            "geosearch",
        )
        self.assertEqual(
            get.call_args_list[2].kwargs["params"]["ggscoord"],
            "40.7128|-74.006",
        )
        self.assertIn("User-Agent", get.call_args_list[2].kwargs["headers"])

    @patch("app.services.place_generator.requests.get")
    def test_sparse_theme_search_expands_to_more_relevant_wikipedia_pages(self, get):
        primary = Mock()
        primary.json.return_value = {
            "query": {
                "pages": {
                    "1": {
                        "title": "Stonewall Inn",
                        "description": "LGBTQ historic site in New York City",
                        "coordinates": [{"lat": 40.7339, "lon": -74.0022}],
                        "extract": "A gay bar and historic site.",
                    }
                }
            }
        }
        expanded = Mock()
        expanded.json.return_value = {
            "query": {
                "pages": {
                    "2": {
                        "title": "Gay Liberation Monument",
                        "description": "Monument in New York City",
                        "coordinates": [{"lat": 40.73359, "lon": -74.00243}],
                        "extract": "A monument to gay rights.",
                    }
                }
            }
        }
        get.side_effect = [primary, expanded]

        places = find_themed_wikipedia_places(
            40.7128, -74.0060, 1609, 2, "LGBTQI Landmarks"
        )

        self.assertEqual(
            {place["name"] for place in places},
            {"Stonewall Inn", "Gay Liberation Monument"},
        )
        search = get.call_args_list[1].kwargs["params"]["gsrsearch"]
        self.assertIn("LGBTQ", search)
        self.assertNotIn("Stonewall", search)
        self.assertNotIn("Manhattan", search)

    @patch("app.services.place_generator.requests.get")
    def test_theme_search_filters_places_to_destination_route_corridor(self, get):
        response = Mock()
        response.json.return_value = {
            "query": {
                "pages": {
                    "1": {
                        "title": "Stonewall Inn",
                        "description": "LGBTQ historic site in New York City",
                        "coordinates": [{"lat": 40.7339, "lon": -74.0022}],
                        "extract": "A gay bar and historic site.",
                    },
                    "2": {
                        "title": "Off-route Queer Landmark",
                        "description": "LGBTQ historic site in New York City",
                        "coordinates": [{"lat": 40.7339, "lon": -74.02}],
                        "extract": "A queer historic site.",
                    },
                }
            }
        }
        get.return_value = response
        route = [[40.73, -74.0022], [40.74, -74.0022]]

        places = find_themed_wikipedia_places(
            40.73,
            -74.0022,
            1609,
            4,
            "LGBTQI Landmarks",
            route_coordinates=route,
        )

        self.assertEqual([place["name"] for place in places], ["Stonewall Inn"])

    @patch("app.services.place_generator.requests.get")
    def test_theme_search_fetches_story_extracts_for_matching_articles(self, get):
        search_response = Mock()
        search_response.json.return_value = {
            "query": {
                "pages": {
                    "123": {
                        "pageid": 123,
                        "title": "Stonewall Inn",
                        "description": "Gay tavern and monument in New York City",
                        "coordinates": [{"lat": 40.7339, "lon": -74.0022}],
                    }
                }
            }
        }
        fallback_response = Mock()
        fallback_response.json.return_value = {"query": {"pages": {}}}
        extract_response = Mock()
        extract_response.json.return_value = {
            "query": {
                "pages": {
                    "123": {
                        "extract": "It was the site of the 1969 uprising."
                    }
                }
            }
        }
        geosearch_response = Mock()
        geosearch_response.json.return_value = {"query": {"pages": {}}}
        get.side_effect = [
            search_response,
            fallback_response,
            geosearch_response,
            extract_response,
        ]

        places = find_themed_wikipedia_places(
            40.7299, -73.9765, 6437, 4, "Dyke History"
        )

        self.assertEqual(places[0]["summary"], "It was the site of the 1969 uprising.")
        self.assertEqual(get.call_count, 4)
        self.assertEqual(get.call_args_list[3].kwargs["params"]["prop"], "extracts")
        self.assertEqual(get.call_args_list[3].kwargs["params"]["exintro"], "1")

    def test_theme_matching_results_take_precedence_over_nearby_generic_places(self):
        generic_places = [
            {
                "name": "Stuyvesant Town",
                "latitude": 40.731,
                "longitude": -73.978,
                "tags": {},
                "distance": 300,
                "summary": "",
            }
        ]
        themed_places = [
            {
                "name": "Henrietta Hudson",
                "latitude": 40.735,
                "longitude": -74.003,
                "tags": {},
                "distance": 2400,
                "summary": "A queer restaurant and former lesbian bar in New York City.",
            }
        ]
        with patch(
            "app.services.place_generator.find_landmarks",
            return_value=generic_places,
        ), patch(
            "app.services.place_generator.find_wikipedia_places",
            return_value=[],
        ), patch(
            "app.services.place_generator.find_themed_wikipedia_places",
            return_value=themed_places,
        ):
            places = generate_places(40.7299, -73.9765, 4, 4, "Dyke History")

        self.assertEqual([place["name"] for place in places], ["Henrietta Hudson"])

    def test_custom_theme_does_not_fall_back_to_generic_nearby_places(self):
        with patch(
            "app.services.place_generator.find_landmarks",
            return_value=[],
        ), patch(
            "app.services.place_generator.find_themed_wikipedia_places",
            return_value=[],
        ):
            with self.assertRaisesRegex(PlaceServiceError, "No nearby landmarks matched"):
                generate_places(40.7299, -73.9765, 4, 4, "DYKE HISTORY")

    def test_custom_theme_prioritizes_wikipedia_places_near_osm_landmarks(self):
        osm_place = {
            "name": "Stonewall Inn",
            "latitude": 40.7339,
            "longitude": -74.0022,
            "distance": 2400,
        }
        themed_places = [
            {
                "name": "Other LGBTQ landmark",
                "latitude": 40.735,
                "longitude": -74.003,
                "distance": 2600,
                "summary": "A queer landmark.",
            },
            {
                "name": "Stonewall Inn",
                "latitude": 40.7339,
                "longitude": -74.0022,
                "distance": 2400,
                "summary": "A historic LGBTQ landmark.",
            },
        ]
        with patch(
            "app.services.place_generator.find_landmarks",
            return_value=[osm_place],
        ) as find_osm, patch(
            "app.services.place_generator.find_themed_wikipedia_places",
            return_value=themed_places,
        ):
            places = generate_places(40.7128, -74.0060, 1, 2, "LGBTQI Landmarks")

        self.assertEqual(places[0]["name"], "Stonewall Inn")
        self.assertIn("amenity", " ".join(find_osm.call_args.kwargs["filters"]))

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
                40.7299, -73.9765, 4, 4, "Hidden history"
            )

        self.assertEqual(result[0]["name"], "Nearby History")

    def test_groq_failure_is_reported_instead_of_falling_back(self):
        with patch.dict("os.environ", {"GROQ_API_KEY": "test-key"}), patch(
            "app.services.place_generator.generate_groq_places",
            side_effect=PlaceServiceError("The AI place search failed: 401 bad key"),
        ), patch(
            "app.services.place_generator.find_landmarks"
        ) as landmarks, patch(
            "app.services.place_generator.find_themed_wikipedia_places"
        ) as wikipedia:
            with self.assertRaisesRegex(PlaceServiceError, "401 bad key"):
                generate_places(40.7299, -73.9765, 4, 1, "Hidden history")

        landmarks.assert_not_called()
        wikipedia.assert_not_called()

    def test_groq_client_uses_groq_api_endpoint(self):
        from app.services.place_generator import GROQ_BASE_URL

        self.assertEqual(GROQ_BASE_URL, "https://api.groq.com/openai/v1")

    def test_stops_within_50_meters_are_deduplicated(self):
        places = [
            {"name": "Stonewall riots", "latitude": 40.7338, "longitude": -74.0021,
             "tags": {}, "distance": 100, "summary": "A history page."},
            {"name": "Stonewall Inn", "latitude": 40.73388889, "longitude": -74.00222222,
             "tags": {}, "distance": 110, "summary": "A bar."},
            {"name": "Cubbyhole", "latitude": 40.73769444, "longitude": -74.00377778,
             "tags": {}, "distance": 500, "summary": "A bar."},
        ]
        with patch(
            "app.services.place_generator.find_landmarks", return_value=places
        ), patch(
            "app.services.place_generator.find_wikipedia_places", return_value=[]
        ):
            result = generate_places(40.7299, -73.9765, 4, 3, "Hidden history")

        self.assertEqual(
            [place["name"] for place in result], ["Stonewall riots", "Cubbyhole"]
        )

    def test_location_clues_column_uses_postgres_string_array(self):
        from sqlalchemy.dialects import postgresql
        from sqlalchemy.schema import CreateTable
        from app.models.location import Location

        ddl = str(CreateTable(Location.__table__).compile(dialect=postgresql.dialect()))
        self.assertIn("clues VARCHAR[]", ddl)

    def test_location_clues_round_trip_as_plain_list(self):
        from app import create_app
        from app.db import db
        from app.models.hunt import Hunt
        from app.models.location import Location

        app = create_app({"SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:", "TESTING": True})
        with app.app_context():
            db.create_all()
            hunt = Hunt(start_latitude="1", start_longitude="2", distance="1",
                        num_sites="1", game_type="x")
            db.session.add(Location(name="a", latitude="1", longitude="2",
                                    description="d", clues=["one", "two"], hunt=hunt))
            db.session.commit()
            self.assertEqual(Location.query.first().clues, ["one", "two"])

    def _groq_stops_payload(self):
        return [
            {
                "name": f"Landmark {chr(65 + index)}",
                "address": f"{index} Main St",
                "latitude": 40.7335 + index * 0.001,
                "longitude": -73.9795,
                "clues": {
                    "clue_1": "A story from long ago.",
                    "clue_2": "A tall brick facade.",
                    "clue_3": "Near the corner.",
                },
                "post_discovery_story": "It was founded long ago.",
                "stands_today": True,
            }
            for index in range(8)
        ]

    def test_groq_places_the_map_confirms_fill_the_hunt(self):
        with patch.dict("os.environ", {"GROQ_API_KEY": "test-key"}), patch(
            "app.services.place_generator.reverse_geocode_neighborhood",
            return_value="East Village, New York",
        ), patch(
            "app.services.place_generator._groq_stops",
            return_value=self._groq_stops_payload(),
        ), patch(
            "app.services.place_generator._nominatim_verify", side_effect=_confirm_at_hint
        ), patch(
            "app.services.place_generator._gather_real_candidates", return_value=[]
        ):
            result = generate_places(40.7335, -73.9795, 1, 4, "LGBTQI Landmarks")

        self.assertEqual(len(result), 4)

    def test_groq_coordinates_far_from_start_are_rejected(self):
        stops = self._groq_stops_payload()
        for stop in stops:
            stop["latitude"] += 0.5
        with patch.dict("os.environ", {"GROQ_API_KEY": "test-key"}), patch(
            "app.services.place_generator.reverse_geocode_neighborhood",
            return_value="East Village, Manhattan, New York, NY",
        ), patch(
            "app.services.place_generator._groq_stops", return_value=stops
        ), patch(
            "app.services.place_generator._nominatim_verify", side_effect=_confirm_at_hint
        ), patch(
            "app.services.place_generator._gather_real_candidates", return_value=[]
        ):
            with self.assertRaisesRegex(PlaceServiceError, "Only 0 matching places"):
                generate_places(40.7335, -73.9795, 1, 4, "LGBTQI Landmarks")

    def test_groq_prompt_requests_closest_landmarks_first(self):
        from app.services.place_generator import _groq_candidate_payload

        prompt = _groq_candidate_payload(
            "LGBTQI Landmarks", "East Village, Manhattan, NY", None, 8,
            origin=(40.7335, -73.9795), radius_miles=4,
        )["model_request"]
        self.assertIn("exactly 8 distinct", prompt)
        self.assertIn("closest to that starting point", prompt)
        self.assertIn("nearest ones first", prompt)

    def test_groq_models_are_currently_supported_ids(self):
        from app.services.place_generator import GROQ_MODELS

        self.assertNotIn("llama-3.3-70b-versatile", GROQ_MODELS)
        self.assertEqual(GROQ_MODELS[0], "openai/gpt-oss-120b")

    def test_nearest_groq_stops_are_chosen(self):
        stops = self._groq_stops_payload()
        stops.reverse()
        with patch.dict("os.environ", {"GROQ_API_KEY": "test-key"}), patch(
            "app.services.place_generator.reverse_geocode_neighborhood",
            return_value="East Village, Manhattan, New York, NY",
        ), patch(
            "app.services.place_generator._groq_stops", return_value=stops
        ), patch(
            "app.services.place_generator._nominatim_verify", side_effect=_confirm_at_hint
        ), patch(
            "app.services.place_generator._gather_real_candidates", return_value=[]
        ):
            result = generate_places(40.7335, -73.9795, 4, 3, "LGBTQI Landmarks")

        self.assertEqual(
            [place["name"] for place in result],
            ["Landmark A", "Landmark B", "Landmark C"],
        )

    def test_groq_retries_when_it_returns_too_few_stops(self):
        import json
        from app.services.place_generator import _groq_stops

        def completion(stops):
            result = Mock()
            result.choices = [Mock(message=Mock(content=json.dumps({"stops": stops})))]
            return result

        client = Mock()
        client.chat.completions.create.side_effect = [
            completion(self._groq_stops_payload()[:1]),
            completion(self._groq_stops_payload()),
        ]
        with patch("app.services.place_generator._groq_client", return_value=client):
            stops = _groq_stops("Jazz", "Brooklyn, NY", None, 8)

        self.assertEqual(len(stops), 8)
        self.assertEqual(client.chat.completions.create.call_count, 2)
        retry_prompt = client.chat.completions.create.call_args.kwargs["messages"][1]["content"]
        self.assertIn("only 1 stops", retry_prompt)

    def test_stops_just_outside_the_radius_are_never_used(self):
        stops = self._groq_stops_payload()
        for index, stop in enumerate(stops):
            stop["latitude"] = 40.7335 + 0.02 + index * 0.0015
        with patch.dict("os.environ", {"GROQ_API_KEY": "test-key"}), patch(
            "app.services.place_generator.reverse_geocode_neighborhood",
            return_value="East Village, Manhattan, New York, NY",
        ), patch(
            "app.services.place_generator._groq_stops", return_value=stops
        ), patch(
            "app.services.place_generator._nominatim_verify", side_effect=_confirm_at_hint
        ), patch(
            "app.services.place_generator._gather_real_candidates", return_value=[]
        ):
            with self.assertRaisesRegex(PlaceServiceError, "Only 0 matching places"):
                generate_places(40.7335, -73.9795, 1, 4, "LGBTQI Landmarks")

    def _real_place(self, name, lat, lon=-73.9795, summary=""):
        return {
            "name": name, "latitude": lat, "longitude": lon, "tags": {"historic": "building"},
            "summary": summary,
        }

    def test_real_nearby_places_outside_the_radius_are_excluded(self):
        from app.services.place_generator import _gather_real_candidates

        near = self._real_place("Near Hall", 40.7340)
        far = self._real_place("Far Hall", 40.7335 + 0.05)
        with patch(
            "app.services.place_generator._overpass_places", return_value=[near, far]
        ), patch(
            "app.services.place_generator.find_themed_wikipedia_places", return_value=[]
        ), patch(
            "app.services.place_generator.find_wikipedia_places", return_value=[]
        ):
            result = _gather_real_candidates(40.7335, -73.9795, 1609, 4, "Hidden history")

        self.assertEqual([place["name"] for place in result], ["Near Hall"])

    def test_real_places_must_lie_on_the_route(self):
        from app.services.place_generator import _gather_real_candidates

        route = [(40.7300, -73.9800), (40.7400, -73.9800)]
        on_route = self._real_place("On Route", 40.7350, -73.9801)
        off_route = self._real_place("Off Route", 40.7350, -73.9700)
        with patch(
            "app.services.place_generator._overpass_places",
            return_value=[on_route, off_route],
        ), patch(
            "app.services.place_generator.find_themed_wikipedia_places", return_value=[]
        ), patch(
            "app.services.place_generator.find_wikipedia_places", return_value=[]
        ):
            result = _gather_real_candidates(
                40.7300, -73.9800, 1609, 4, "Hidden history", route_coordinates=route
            )

        self.assertEqual([place["name"] for place in result], ["On Route"])

    def test_groq_chooses_only_from_real_nearby_places(self):
        candidates = [
            {**self._real_place(f"Real {index}", 40.7335 + index * 0.001), "distance": 100 * index,
             "route_distance": None, "route_progress": None}
            for index in range(5)
        ]
        chosen = [
            (candidates[1], {"clues": {"clue_1": "An old story.", "clue_2": "A brick arch.",
                                       "clue_3": "East of the avenue."},
                             "post_discovery_story": "Built long ago."}),
            (candidates[3], {"clues": {"clue_1": "Another story.", "clue_2": "Green doors.",
                                       "clue_3": "By the corner."}}),
        ]
        with patch.dict("os.environ", {"GROQ_API_KEY": "test-key"}), patch(
            "app.services.place_generator._gather_real_candidates", return_value=candidates
        ), patch(
            "app.services.place_generator.reverse_geocode_neighborhood", return_value="East Village"
        ), patch(
            "app.services.place_generator._groq_curate", return_value=chosen
        ), patch(
            "app.services.place_generator._groq_memory_places"
        ) as memory:
            result = generate_places(40.7335, -73.9795, 1, 3, "Hidden history")

        self.assertEqual(
            [place["name"] for place in result], ["Real 0", "Real 1", "Real 3"]
        )
        self.assertEqual(result[1]["latitude"], str(40.7345))
        memory.assert_not_called()

    def test_curation_failure_still_returns_the_nearest_real_places(self):
        candidates = [
            {**self._real_place(f"Real {index}", 40.7335 + index * 0.001, summary="A historic site."),
             "distance": 100 * index, "route_distance": None, "route_progress": None}
            for index in range(4)
        ]
        with patch.dict("os.environ", {"GROQ_API_KEY": "test-key"}), patch(
            "app.services.place_generator._gather_real_candidates", return_value=candidates
        ), patch(
            "app.services.place_generator.reverse_geocode_neighborhood", return_value="East Village"
        ), patch(
            "app.services.place_generator._groq_curate",
            side_effect=PlaceServiceError("Groq down"),
        ), patch("app.services.place_generator._groq_write_clues", return_value={}):
            result = generate_places(40.7335, -73.9795, 1, 3, "Hidden history")

        self.assertEqual([place["name"] for place in result], ["Real 0", "Real 1", "Real 2"])


    def test_name_matching_tolerates_wikipedia_and_map_naming_differences(self):
        from app.services.place_generator import _names_match

        self.assertTrue(_names_match("St. Brigid Roman Catholic Church (Manhattan)", "St. Brigid Roman Catholic Church"))
        self.assertTrue(_names_match("The Pyramid Club", "Pyramid Club"))
        self.assertFalse(_names_match("Chico Mendez Mural Garden", "Apartment 5"))

    def test_past_tense_wikipedia_leads_are_treated_as_vanished(self):
        from app.services.place_generator import _looks_defunct

        self.assertTrue(_looks_defunct({"summary": "Club 57 was a nightclub in New York City."}))
        self.assertTrue(_looks_defunct({"summary": "The garden was demolished in 1997."}))
        self.assertFalse(_looks_defunct({"summary": "Tompkins Square Park is a public park in Manhattan."}))

    def test_places_missing_from_the_map_are_dropped(self):
        from app.services.place_generator import _confirm_standing_in_osm

        standing = self._real_place("Tompkins Square Park", 40.7265)
        gone = self._real_place("Chico Mendez Mural Garden", 40.7280)
        payload = {"elements": [
            {"lat": 40.7265, "lon": -73.9795, "tags": {"name": "Tompkins Square Park"}},
            {"lat": 40.7280, "lon": -73.9795, "tags": {"name": "Apartment Building"}},
            {"lat": 40.7280, "lon": -73.9795, "tags": {"name": "Chico Mendez Mural Garden",
                                                         "disused:leisure": "garden"}},
        ]}
        with patch("app.services.place_generator._post_overpass", return_value=payload):
            result = _confirm_standing_in_osm([standing, gone])

        self.assertEqual([place["name"] for place in result], ["Tompkins Square Park"])

    def test_unconfirmable_wikipedia_places_are_dropped_when_the_map_is_down(self):
        from app.services.place_generator import _confirm_standing_in_osm

        with patch(
            "app.services.place_generator._post_overpass",
            side_effect=PlaceServiceError("down"),
        ):
            self.assertEqual(_confirm_standing_in_osm([self._real_place("Anywhere", 40.7)]), [])

    def test_groq_curation_rejects_places_not_standing_or_without_theme_evidence(self):
        import json
        from app.services.place_generator import _groq_curate

        candidates = [
            {**self._real_place(name, 40.7335), "distance": 100, "route_distance": None,
             "route_progress": None}
            for name in ("Gone Club", "No Evidence", "Good Place")
        ]
        stops = [
            {"id": 0, "stands_today": False, "theme_evidence": "Was a famous club.", "clues": {}},
            {"id": 1, "stands_today": True, "theme_evidence": "", "clues": {}},
            {"id": 2, "stands_today": True, "theme_evidence": "Hosted the first march.", "clues": {}},
        ]
        completion = Mock()
        completion.choices = [Mock(message=Mock(content=json.dumps({"stops": stops})))]
        client = Mock()
        client.chat.completions.create.return_value = completion
        with patch("app.services.place_generator._groq_client", return_value=client):
            chosen = _groq_curate("LGBTQI", "East Village", candidates, 3, False)

        self.assertEqual([place["name"] for place, _stop in chosen], ["Good Place"])

    @patch.dict("os.environ", {"GROQ_API_KEY": "test-key"})
    @patch("app.services.place_generator._groq_memory_places")
    @patch("app.services.place_generator._groq_write_clues", return_value={})
    @patch("app.services.place_generator._groq_curate", return_value=[])
    @patch("app.services.place_generator.reverse_geocode_neighborhood", return_value="Nearby")
    @patch("app.services.place_generator._gather_real_candidates")
    def test_two_sourced_stops_still_request_missing_slots(self, gather, area, curate, clues, extra):
        gather.return_value = [
            {"name": name, "latitude": lat, "longitude": 20, "distance": distance,
             "tags": {"lgbtq": "primary", "amenity": "bar"}}
            for name, lat, distance in [("One", 10.002, 222), ("Two", 10.004, 444)]
        ]
        extra.return_value = [{"name": "Three", "latitude": "10.006", "longitude": "20"}]
        result = generate_places(10, 20, 1, 3, "LGBTQI")
        self.assertEqual([p["name"] for p in result], ["One", "Two", "Three"])
        self.assertEqual(extra.call_args.args[3:5], (1, "LGBT"))
        self.assertEqual(extra.call_args.kwargs["excluded_names"], {"one", "two"})

    def test_custom_themes_are_not_filled_with_unrelated_places(self):
        candidates = [
            {**self._real_place(f"Bar {index}", 40.7335 + index * 0.001), "distance": 100 * index,
             "route_distance": None, "route_progress": None}
            for index in range(5)
        ]
        with patch.dict("os.environ", {"GROQ_API_KEY": "test-key"}), patch(
            "app.services.place_generator._gather_real_candidates", return_value=candidates
        ), patch(
            "app.services.place_generator.reverse_geocode_neighborhood", return_value="East Village"
        ), patch(
            "app.services.place_generator._groq_curate", return_value=[]
        ), patch(
            "app.services.place_generator._groq_memory_places", return_value=[]
        ):
            with self.assertRaisesRegex(PlaceServiceError, "Only 0 matching places"):
                generate_places(40.7335, -73.9795, 1, 4, "LGBTQI Landmarks")

    def test_saved_placeholders_are_repaired_without_mutating_the_hunt(self):
        from app.services.place_generator import improve_clues

        place = {"name": "Copper Bell"}
        old = ["A bar.", "Use the search zone on the map to narrow down where to look.", "Head north."]
        new = improve_clues(place, old)
        self.assertEqual(old[0], "A bar.")
        self.assertIn("order a round", new[0])
        self.assertIn("C · B", new[1])
        self.assertEqual(new[2], old[2])
        self.assertEqual(improve_clues(place, new), new)
        good = ["A bell rings at dusk.", "Look for a copper arch.", "Head north."]
        self.assertEqual(improve_clues(place, good), good)

    def test_stops_without_sourced_facts_get_type_clues_and_a_computed_direction(self):
        from app.services.place_generator import _finish_place

        place = {"name": "Club X", "latitude": 40.7335, "longitude": -73.9795,
                 "tags": {"amenity": "bar", "addr:street": "Avenue A"}}
        stop = _finish_place(place, origin=(40.7300, -73.9795))

        self.assertIn("raise a glass", stop["clues"][0])
        self.assertIn("C · X", stop["clues"][1])
        self.assertNotIn("Club X", " ".join(stop["clues"][:2]))
        self.assertIn("to the north, on Avenue A.", stop["clues"][2])
        self.assertEqual(stop["description"], "")

    def test_ai_clues_hide_the_name_and_street_and_distances_are_unit_neutral(self):
        from app.services.place_generator import _finish_place

        place = {"name": "Club X", "latitude": 40.7335, "longitude": -73.9795,
                 "tags": {"amenity": "bar", "addr:street": "Avenue A"}}
        stop = _finish_place(
            place,
            written={"clue_1": "Club X began as a stage for local performers near 123 East 9th Street.",
                     "clue_2": "Look for the neon sign on Avenue A."},
            origin=(40.7300, -73.9795),
        )

        joined = " ".join(stop["clues"][:2])
        self.assertNotIn("Club X", joined)
        self.assertNotIn("Avenue A", joined)
        self.assertNotIn("9th Street", joined)
        self.assertIn("[[m:", stop["clues"][2])


    def test_route_stops_are_spread_along_the_whole_route(self):
        from app.services.place_generator import _spread_along_route

        ranked = [({"route_progress": value, "name": str(value)}, None) for value in (10, 20, 30, 900, 500)]
        picked = _spread_along_route(ranked, 3, 1000)

        self.assertEqual(sorted(place["route_progress"] for place, _ in picked), [10, 500, 900])


if __name__ == "__main__":
    unittest.main()
