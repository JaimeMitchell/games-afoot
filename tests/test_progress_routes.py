import unittest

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


if __name__ == "__main__":
    unittest.main()
