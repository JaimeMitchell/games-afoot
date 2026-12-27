"""Going the distance must use verified walking legs, even during router failures."""
import math
from unittest.mock import Mock, patch

import pytest
import requests

from app import create_app
from app.db import db
from app.services import place_generator as game, selection
from routing_fixture import walking_fixture

ORIGIN = (40.7359, -73.9903)


def sites(count):
    return [dict(name=f"Place {i}", latitude=ORIGIN[0] + .0004 * i, longitude=ORIGIN[1],
                 clues=["A question?", "A second hint.", "One last hint."])
            for i in range(1, count + 1)]


def fallback_table(values, units="kilometers"):
    response = Mock(status_code=200)
    response.json.return_value = dict(units=units, sources_to_targets=[
        [dict(from_index=i, to_index=j, distance=value) for j, value in enumerate(row)]
        for i, row in enumerate(values)])
    return response


@pytest.mark.parametrize("loop", [False, True])
def test_dense_neighborhood_uses_compact_table_once(loop):
    cache = {}
    with patch.object(selection, "walking_matrix", side_effect=walking_fixture) as lookup:
        chosen = selection.choose_round_trip(sites(63), 4, game._distance_meters,
                                             (ORIGIN, 1609, cache, loop))
        result = selection.order_open(*ORIGIN, chosen, game._distance_meters,
                                      return_to_start=loop, max_meters=1609, walking_cache=cache)
    assert len(result) == 4
    assert lookup.call_count == 1
    assert len(lookup.call_args.args[0]) == 10


def test_busy_city_fallback_stays_within_100_pairs():
    def backup(url, **options):
        body = options["json"]
        n = len(body["sources"])
        assert n * len(body["targets"]) <= 100
        return fallback_table([[abs(i - j) * .05 for j in range(n)] for i in range(n)])

    with patch.object(selection.providers, "_resume", {}), \
            patch("requests.get", side_effect=requests.Timeout()), patch("requests.post", side_effect=backup) as post:
        chosen = selection.choose_round_trip(sites(63), 4, game._distance_meters, (ORIGIN, 1609, {}, True))
    assert len(chosen) == 4
    post.assert_called_once()


@pytest.mark.parametrize("expanded_fails", [False, True])
def test_barriers_expand_search_and_preserve_a_verified_partial_walk(expanded_fails):
    def matrix(points):
        if len(points) > 10 and expanded_fails:
            raise selection.WalkingDistancesUnavailable()
        rows = walking_fixture(points)
        for i in range(3, 10):
            for j in range(len(points)):
                rows[i][j] = rows[j][i] = math.inf
        return rows

    cache = {}
    with patch.object(selection, "walking_matrix", side_effect=matrix) as lookup:
        chosen = selection.choose_round_trip(sites(63), 4, game._distance_meters,
                                             (ORIGIN, 1609, cache, True))
        result = selection.order_open(*ORIGIN, chosen, game._distance_meters, return_to_start=True,
                                      max_meters=1609, walking_cache=cache)
    assert [len(call.args[0]) for call in lookup.call_args_list] == [10, 61]
    assert len(result) == (2 if expanded_fails else 4)


@pytest.fixture
def create_walk():
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite://"})
    client = app.test_client()
    hunt = client.post("/hunts", json=dict(start_latitude=ORIGIN[0], start_longitude=ORIGIN[1],
                                              distance=1, num_sites=2, game_type="Hidden History")).json
    path = f"/hunts/{hunt['id']}"

    def plan(*args, **kwargs):
        return selection.choose(sites(2), 2, None, game._distance_meters)

    with patch("app.routes.game_routes.generate_places", side_effect=plan), \
            patch.object(selection.providers, "_resume", {}):
        yield client, path


@pytest.mark.parametrize("options", [
    {},
    {"route_coordinates": [list(ORIGIN), [40.74, -73.9903]]},
    {"total_distance": True, "round_trip": True},
    {"total_distance": True, "round_trip": False},
], ids=["aimlessly", "on-a-mission", "going-the-distance-loop", "going-the-distance-open"])
def test_story_links_work_with_original_location_schema(options):
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite://"})
    with app.app_context():
        db.create_all()
        assert "story_source" not in db.metadata.tables["location"].columns
    client = app.test_client()
    body = dict(start_latitude=ORIGIN[0], start_longitude=ORIGIN[1], distance=1,
                num_sites=4, game_type="Hidden History")
    hunt = client.post("/hunts", json=body).json
    path = f"/hunts/{hunt['id']}"
    stops = sites(4)
    stops[0]["story_url"] = "https://en.wikipedia.org/wiki/Stonewall_Inn"
    stops[0]["description"] = "The 1969 uprising began here."
    with patch("app.routes.game_routes.generate_places", return_value=stops), \
            patch.object(selection, "walking_matrix", side_effect=walking_fixture):
        response = client.post(path + "/generate_locations", json=options)
        assert response.status_code == 201
        assert response.json["available"] == 4
        assert client.post(path + "/generate_locations", json=options).json["available"] == 4
    locations = client.get(path + "/locations").json["Locations"]
    assert len(locations) == 4
    assert locations[0]["story_url"] == stops[0]["story_url"]
    assert locations[0]["location description"] == stops[0]["description"]
    assert locations[0]["location clues"] == stops[0]["clues"]
    first = locations[0]["location id"]
    assert client.patch(path + "/progress", json={"discovered_stop_id": first}).status_code == 200
    restored = client.get(path + "/progress").json
    assert restored["progress"]["completed_stop_ids"] == [first]
    assert restored["stops"][0]["story_url"] == stops[0]["story_url"]
    assert restored["stops"][0]["description"] == stops[0]["description"]
    assert client.delete(path).status_code == 200
    assert client.get(path + "/progress").status_code == 404
    # A failed start must also be removable before it has any stops.
    empty = client.post("/hunts", json=body).json
    assert client.delete(f"/hunts/{empty['id']}").status_code == 200


@pytest.mark.parametrize(("loop", "expected"), [(False, 700), (True, 1500)])
def test_router_timeout_recovers_without_an_extra_lookup(create_walk, loop, expected, caplog):
    client, path = create_walk
    response = fallback_table([[0, .3, .7], [.3, 0, .4], [.8, None, 0]])
    with patch("requests.get", side_effect=requests.Timeout("private-origin")) as get, \
            patch("requests.post", return_value=response) as post:
        result = client.post(path + "/generate_locations", json={"total_distance": True, "round_trip": loop})
    assert result.status_code == 201
    assert result.json["walking_distance_m"] == expected
    assert result.json["available"] == 2
    assert len(client.get(path + "/locations").json["Locations"]) == 2
    assert get.call_count == post.call_count == 1
    assert post.call_args.kwargs["json"]["costing"] == "pedestrian"
    assert post.call_args.kwargs["allow_redirects"] is False
    assert "private-origin" not in caplog.text and str(ORIGIN[0]) not in caplog.text


@pytest.mark.parametrize("failure", ["timeout", "units", "index", "negative", "nan", "shape"])
def test_dual_outage_never_saves_unverified_stops_or_blames_input(create_walk, failure):
    client, path = create_walk
    second = fallback_table([[0, .1, .2], [.1, 0, .2], [.2, .2, 0]])
    data = second.json.return_value
    if failure == "timeout":
        second.json.side_effect = requests.Timeout()
    elif failure == "units":
        data["units"] = "miles"
    elif failure == "index":
        data["sources_to_targets"][1][0]["from_index"] = 2
    elif failure == "shape":
        data["sources_to_targets"].pop()
    else:
        data["sources_to_targets"][1][0]["distance"] = -1 if failure == "negative" else math.nan
    with patch("requests.get", side_effect=requests.ConnectionError()), patch("requests.post", return_value=second):
        result = client.post(path + "/generate_locations", json={"round_trip": True, "total_distance": True})
    assert result.status_code == 503
    assert result.json["code"] == "walking_unavailable"
    assert not client.get(path + "/locations").json["Locations"]


def test_backup_walk_cannot_exceed_budget_even_when_the_crow_flies_less(create_walk):
    client, path = create_walk
    response = fallback_table([[0, .3, .6], [.3, 0, .6], [.95, .85, 0]])
    with patch("requests.get", side_effect=requests.Timeout()), patch("requests.post", return_value=response):
        result = client.post(path + "/generate_locations", json={"round_trip": True, "total_distance": True})
    assert result.status_code == 201
    assert result.json == dict(status="short", available=1, requested=2, walking_distance_m=600)
