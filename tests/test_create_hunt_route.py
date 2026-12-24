from routing_fixture import walking_fixture
import unittest
from unittest.mock import patch

from app import create_app
from app.db import db
from app.models.hunt import Hunt


class CreateHuntRouteTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(
            {"SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"}
        )
        self.app.testing = True
        self.client = self.app.test_client()

    def test_create_hunt_creates_schema_before_persisting(self):
        with patch.object(db, "create_all") as create_all, patch.object(
            db.session, "add"
        ) as add, patch.object(db.session, "commit") as commit:
            response = self.client.post(
                "/hunts",
                json={
                    "start_latitude": "40.7128",
                    "start_longitude": "-74.0060",
                    "distance": "2",
                    "num_sites": "4",
                    "game_type": "Hidden history",
                },
            )

        self.assertEqual(response.status_code, 201)
        create_all.assert_called_once_with()
        add.assert_called_once()
        commit.assert_called_once_with()
        self.assertEqual(response.json["game_type"], "Hidden history")

    def test_database_failure_returns_json_error(self):
        with patch.object(db, "create_all", side_effect=RuntimeError("schema unavailable")), patch.object(
            db.session, "rollback"
        ) as rollback:
            response = self.client.post(
                "/hunts",
                json={
                    "start_latitude": "40.7128",
                    "start_longitude": "-74.0060",
                    "distance": "2",
                    "num_sites": "4",
                    "game_type": "Hidden history",
                },
            )

        self.assertEqual(response.status_code, 500)
        self.assertIn("error", response.json)
        self.assertNotIn("schema unavailable", response.json["error"])
        rollback.assert_called_once_with()

    def test_destination_route_is_used_to_generate_and_save_hunt_stops(self):
        self.enterContext(patch("app.services.selection.walking_matrix", side_effect=walking_fixture))
        hunt = Hunt(
            id=9,
            locations=[],
            start_latitude="40.7128",
            start_longitude="-74.0060",
            distance="1",
            num_sites="2",
            game_type="LGBTQI Landmarks",
        )
        route = [[40.7128, -74.006], [40.7339, -74.0022]]
        generated = [{
            "name": "Stonewall Inn",
            "latitude": "40.7339",
            "longitude": "-74.0022",
            "description": "Historic LGBTQ landmark.",
            "clues": ["Clue one", "Clue two", "Clue three"],
        }]

        with patch("app.routes.game_routes.validate_model", return_value=hunt), patch(
            "app.routes.game_routes.generate_places", return_value=generated
        ) as generate_places, patch.object(db.session, "add_all") as add_all, patch.object(
            db.session, "commit"
        ) as commit:
            response = self.client.post(
                "/hunts/9/generate_locations",
                json={"route_coordinates": route},
            )

        self.assertEqual(response.status_code, 201)
        generate_places.assert_called_once_with(
            40.7128,
            -74.006,
            1.0,
            2,
            "LGBTQI Landmarks",
            route_coordinates=route,
        )
        self.assertEqual(len(add_all.call_args.args[0]), 1)
        commit.assert_called_once_with()

    def test_invalid_destination_route_returns_a_json_error(self):
        hunt = Hunt(
            id=9,
            locations=[],
            start_latitude="40.7128",
            start_longitude="-74.0060",
            distance="1",
            num_sites="2",
            game_type="LGBTQI Landmarks",
        )

        with patch("app.routes.game_routes.validate_model", return_value=hunt), patch.object(
            db.session, "add_all"
        ) as add_all:
            response = self.client.post(
                "/hunts/9/generate_locations",
                json={"route_coordinates": [[40.7128, -74.006]]},
            )

        self.assertEqual(response.status_code, 400)
        self.assertIn("route is invalid", response.json["error"])
        add_all.assert_not_called()

    def test_stops_without_a_destination_are_saved_nearest_to_the_player_first(self):
        self.enterContext(patch("app.services.selection.walking_matrix", side_effect=walking_fixture))
        hunt = Hunt(
            id=9,
            locations=[],
            start_latitude="40.7335",
            start_longitude="-73.9795",
            distance="1",
            num_sites="3",
            game_type="Hidden history",
        )

        def stop(name, latitude):
            return {
                "name": name,
                "latitude": str(latitude),
                "longitude": "-73.9795",
                "description": "",
                "clues": ["a", "b", "c"],
            }

        generated = [stop("Far", 40.7500), stop("Near", 40.7340), stop("Mid", 40.7400)]
        with patch("app.routes.game_routes.validate_model", return_value=hunt), patch(
            "app.routes.game_routes.generate_places", return_value=generated
        ), patch.object(db.session, "add_all") as add_all, patch.object(
            db.session, "commit"
        ):
            response = self.client.post("/hunts/9/generate_locations", json={})

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            [location.name for location in add_all.call_args.args[0]],
            ["Near", "Mid", "Far"],
        )
