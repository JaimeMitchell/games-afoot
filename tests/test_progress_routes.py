import unittest
from unittest.mock import patch

from app import create_app
from app.db import db


class ProgressRouteTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(
            {"SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:", "TESTING": True}
        )
        self.client = self.app.test_client()
        with self.app.app_context():
            db.create_all()

    def test_resume_and_locations_hide_stored_answers_without_moving_slots(self):
        from app.models.location import Location
        body = dict(start_latitude="10", start_longitude="20", distance="1",
                    num_sites="1", game_type="Hidden history")
        hunt_id = self.client.post("/api/hunts", json=body).json["id"]
        question = "What Dutch surname, linked to a cemetery with over 100 graves, guides you closer?"
        saved = ["A stone wall runs along the boundary.", question + " Cantine.", "Look for a gate."]
        with self.app.app_context():
            db.session.add(Location(hunt_id=hunt_id, name="Cantine Family Cemetery",
                                    latitude="10", longitude="20", description="", clues=saved))
            db.session.commit()
        expected = [saved[0], question, saved[2]]
        path = f"/hunts/{hunt_id}"
        self.assertEqual(self.client.get(path + "/locations").json["Locations"][0]["location clues"], expected)
        self.assertEqual(self.client.get("/api" + path + "/progress").json["stops"][0]["clues"], expected)
        with self.app.app_context():
            self.assertEqual(Location.query.one().clues, saved)

    def test_create_hunt_initializes_progress(self):
        response = self.client.post(
            "/api/hunts",
            json={
                "start_latitude": "40.7128",
                "start_longitude": "-74.0060",
                "distance": "1",
                "num_sites": "2",
                "game_type": "Hidden history",
            },
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            response.json["progress"],
            {
                "id": 1,
                "hunt_id": 1,
                "current_stop_index": 0,
                "unlocked_clue_level": 1,
                "score": 0,
                "completed_stop_ids": [],
                "is_complete": False,
                "updated_at": response.json["progress"]["updated_at"],
            },
        )

    def test_generated_story_survives_resolution_and_resume_only_for_its_theme(self):
        body = dict(start_latitude="10", start_longitude="20", distance="1",
                    num_sites="2", game_type="Black History")
        hunt_id = self.client.post("/api/hunts", json=body).json["id"]
        path = f"/hunts/{hunt_id}"
        url = "https://www.nps.gov/places/african-meeting-house.htm"
        places = [dict(name="Meeting House", story_url=url),
                  dict(name="Hall", description="Old citation · https://en.wikipedia.org/wiki/Hall")]
        with patch("app.routes.game_routes.generate_locations", return_value=places):
            self.assertEqual(self.client.post(path + "/generate_locations", json={}).status_code, 201)
        stops = self.client.get(path + "/locations").json["Locations"]
        self.assertEqual([s["story_url"] for s in stops], [url, None])
        progress_path = "/api" + path + "/progress"
        for index, stop in enumerate(stops):
            response = self.client.patch(progress_path, json={
                "discovered_stop_id": stop["location id"], "score": 0,
                "unlocked_clue_level": 1, "is_complete": index == 1,
            })
            self.assertEqual(response.status_code, 200)
            saved = self.client.get(progress_path).json
            self.assertEqual([s["story_url"] for s in saved["stops"]], [url, None])
            self.assertEqual(saved["progress"]["current_stop_index"], index + 1)
            self.assertEqual(saved["progress"]["completed_stop_ids"], [s["location id"] for s in stops[:index+1]])
            self.assertEqual(saved["progress"]["is_complete"], index == 1)
        self.assertEqual(self.client.put(path, json={"game_type": "Green Spaces"}).status_code, 200)
        self.assertIsNone(self.client.get(progress_path).json["stops"][0]["story_url"])

    def test_get_and_patch_progress(self):
        created = self.client.post(
            "/api/hunts",
            json={
                "start_latitude": "40.7128",
                "start_longitude": "-74.0060",
                "distance": "1",
                "num_sites": "2",
                "game_type": "Hidden history",
            },
        )
        hunt_id = created.json["id"]

        fetched = self.client.get(f"/api/hunts/{hunt_id}/progress")
        self.assertEqual(fetched.status_code, 200)
        self.assertEqual(fetched.json["hunt"]["id"], hunt_id)
        self.assertEqual(fetched.json["stops"], [])

        updated = self.client.patch(
            f"/api/hunts/{hunt_id}/progress",
            json={
                "unlocked_clue_level": 2,
                "score": 25,
                "is_complete": True,
            },
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json["progress"]["unlocked_clue_level"], 2)
        self.assertEqual(updated.json["progress"]["score"], 25)
        self.assertTrue(updated.json["progress"]["is_complete"])


    def test_end_hunt_removes_only_its_stops_clues_and_progress(self):
        from app.models.hunt import Hunt
        from app.models.location import Location
        from app.models.progress import Progress

        body = dict(start_latitude="10", start_longitude="20", distance="1",
                    num_sites="2", game_type="Hidden history")
        ids = [self.client.post("/api/hunts", json=body).json["id"] for _ in range(2)]
        with self.app.app_context():
            for hunt_id in ids:
                db.session.add(Location(hunt_id=hunt_id, name="Example", latitude="10",
                                        longitude="20", description="", clues=["A", "B", "C"]))
            db.session.commit()
        path = f"/api/hunts/{ids[0]}"
        stranger = self.app.test_client()
        self.assertEqual(stranger.get("/hunts").status_code, 405)
        self.assertEqual(stranger.get(path + "/progress").status_code, 404)
        self.assertEqual(stranger.delete(path).status_code, 404)
        self.assertEqual(self.client.get(path + "/progress").json["stops"][0]["clues"], ["A", "B", "C"])
        self.assertEqual(self.client.delete(path).status_code, 200)
        self.assertEqual(self.client.get(path + "/progress").status_code, 404)
        with self.app.app_context():
            self.assertEqual([h.id for h in Hunt.query.all()], ids[1:])
            for model in (Location, Progress):
                self.assertEqual([row.hunt_id for row in model.query.all()], ids[1:])


if __name__ == "__main__":
    unittest.main()
