import hashlib
import json
import os
import secrets

from flask import Blueprint, current_app, jsonify, request, abort, make_response
from datetime import datetime, timezone
from ..db import db
from ..models.location import Location
from ..models.hunt import Hunt
from ..models.progress import Progress
from sqlalchemy.exc import SQLAlchemyError
from ..services.providers import settled, suggestions, SEARCH
from ..services.selection import WalkingDistancesUnavailable, order_open, round_trip_budget
from ..services.place_generator import (
    PlaceServiceError,
    InsufficientCoverage,
    _distance_meters,
    generate_places,
    playable_clues,
    geocode_address,
)
from ..services.fact_pipeline import compose_final_nudge_for_location

bp = Blueprint("hunts", __name__, url_prefix="/hunts")
api_bp = Blueprint("api_hunts", __name__, url_prefix="/api/hunts")
geocode_bp = Blueprint("geocode", __name__, url_prefix="/geocode")


@geocode_bp.get("")
def lookup_address():
    address = (request.args.get("q") or "").strip()
    if not address:
        return make_response(jsonify({"message": "An address is required."}), 400)
    if len(address) > 250:
        return make_response(jsonify({"message": "Address is too long."}), 400)

    if request.args.get("suggest") == "1":
        rows = suggestions(address) if len(address) >= 3 else []
        if rows is None:
            return jsonify(message="Suggestions unavailable. Try entering an address."), 503
        return jsonify(matches=rows)

    key = ("address", address.casefold())
    resolved = settled({key: lambda: geocode_address(address)}, 4, pool=SEARCH)
    result = resolved.get(key)
    if not result:
        rows = suggestions(address)
        if rows:
            return jsonify(matches=rows)
        if key not in resolved or rows is None:
            return jsonify(message="Address search unavailable. Please retry."), 503
    if result is None:
        return make_response(jsonify({"message": "No match found. Enter a street address or paste coordinates (latitude, longitude)."}), 404)
    return jsonify(result)

@bp.after_request
@api_bp.after_request
def private_hunt_response(response):
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _cookie_name(hunt_id):
    return f"ga_hunt_{hunt_id}"


@bp.post("", strict_slashes=False)
@api_bp.post("", strict_slashes=False)
def create_hunt():
    try:
        request_body = request.get_json(silent=True)
        if not isinstance(request_body, dict):
            return make_response(
                jsonify({"error": "A JSON object is required."}), 400
            )

        required_fields = (
            "start_latitude",
            "start_longitude",
            "distance",
            "num_sites",
            "game_type",
        )
        missing_fields = [field for field in required_fields if field not in request_body]
        if missing_fields:
            return make_response(
                jsonify({"error": f"Missing required fields: {', '.join(missing_fields)}"}),
                400,
            )

        # PostgreSQL uses release migrations. Keep schema setup out of player requests.
        if db.engine.dialect.name == "sqlite":
            db.create_all()
        token = secrets.token_urlsafe(32)
        new_hunt = Hunt(
            owner_digest=hashlib.sha256(token.encode()).hexdigest(),
            start_latitude=str(request_body["start_latitude"]),
            start_longitude=str(request_body["start_longitude"]),
            distance=str(request_body["distance"]),
            num_sites=str(request_body["num_sites"]),
            game_type=str(request_body["game_type"]),
        )
        new_hunt.progress = Progress(
            current_stop_index=0,
            unlocked_clue_level=1,
            score=0,
            completed_stop_ids=[],
            is_complete=False,
        )
        db.session.add(new_hunt)
        db.session.commit()

        response = new_hunt.to_dict()
        response["progress"] = new_hunt.progress.to_dict()
        result = make_response(response, 201)
        result.set_cookie(_cookie_name(new_hunt.id), token, httponly=True,
                          secure=request.is_secure or os.getenv("VERCEL") == "1",
                          samesite="Strict")
        return result
    except Exception as error:
        current_app.logger.exception("Failed to create a hunt")
        try:
            db.session.rollback()
        except Exception:
            current_app.logger.exception("Failed to roll back failed hunt creation")
        return make_response(jsonify({"error": "Unable to save or retrieve hunt data. Please retry."}), 500)

# Keep the verified citation with the existing stop description. Plain text
# from earlier hunts remains readable and never supplies a link on its own.
_STORY_PREFIX = "GamesAfoot:story:v1:"


def _stored_description(stop, theme):
    description = stop.get("description") or ""
    url = stop.get("story_url")
    if not url and not description.startswith(_STORY_PREFIX):
        return description
    return _STORY_PREFIX + json.dumps({"text": description, "theme": theme, "url": url})


def _playable_stop(location, theme):
    description = location.description
    url = None
    if description.startswith(_STORY_PREFIX):
        try:
            story = json.loads(description[len(_STORY_PREFIX):])
        except ValueError:
            story = None
        if isinstance(story, dict) and isinstance(story.get("text"), str):
            description = story["text"]
            if story.get("theme") == theme:
                url = story.get("url")
    clues = playable_clues(location.clues)
    return {
        **location.to_dict(), "description": description, "story_url": url, "clues": clues,
        "final_nudge": compose_final_nudge_for_location(location.name, description, clues),
    }


def _progress_payload(hunt):
    progress = hunt.progress
    if progress is None:
        progress = Progress(
            hunt=hunt,
            current_stop_index=0,
            unlocked_clue_level=1,
            score=0,
            completed_stop_ids=[],
            is_complete=False,
        )
        db.session.add(progress)
    return {
        "hunt": hunt.to_dict(),
        "stops": [_playable_stop(location, hunt.game_type) for location in hunt.locations],
        "progress": progress.to_dict(),
    }


@bp.get("/<int:hunt_id>/progress", strict_slashes=False)
@api_bp.get("/<int:hunt_id>/progress", strict_slashes=False)
def get_hunt_progress(hunt_id):
    hunt = validate_model(Hunt, hunt_id)
    try:
        return jsonify(_progress_payload(hunt))
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.exception("Failed to read hunt progress")
        return make_response(jsonify({"error": "Unable to save or retrieve hunt data. Please retry."}), 500)


@bp.patch("/<int:hunt_id>/progress", strict_slashes=False)
@api_bp.patch("/<int:hunt_id>/progress", strict_slashes=False)
def update_hunt_progress(hunt_id):
    hunt = validate_model(Hunt, hunt_id)

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return make_response(jsonify({"error": "A JSON object is required."}), 400)

    progress = hunt.progress
    if progress is None:
        progress = Progress(hunt=hunt)

    if "unlocked_clue_level" in body:
        value = body["unlocked_clue_level"]
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 3:
            return make_response(
                jsonify({"error": "unlocked_clue_level must be an integer from 1 to 3."}),
                400,
            )
        progress.unlocked_clue_level = value
    elif "clue_level" in body:
        value = body["clue_level"]
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 3:
            return make_response(
                jsonify({"error": "clue_level must be an integer from 1 to 3."}),
                400,
            )
        progress.unlocked_clue_level = value

    if "current_stop_index" in body:
        value = body["current_stop_index"]
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            return make_response(
                jsonify({"error": "current_stop_index must be a non-negative integer."}),
                400,
            )
        progress.current_stop_index = value

    if "score" in body:
        value = body["score"]
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            return make_response(
                jsonify({"error": "score must be a non-negative integer."}),
                400,
            )
        progress.score = value

    discovered_stop_id = body.get(
        "discovered_stop_id",
        body.get("stop_id", body.get("discovered_location_id")),
    )
    if discovered_stop_id is not None:
        if not isinstance(discovered_stop_id, int) or isinstance(discovered_stop_id, bool):
            return make_response(
                jsonify({"error": "discovered_stop_id must be an integer."}),
                400,
            )
        stop_ids = {location.id for location in hunt.locations}
        if discovered_stop_id not in stop_ids:
            return make_response(
                jsonify({"error": "The discovered stop is not in this hunt."}),
                400,
            )
        completed = list(progress.completed_stop_ids or [])
        if discovered_stop_id not in completed:
            completed.append(discovered_stop_id)
        progress.completed_stop_ids = completed
        progress.current_stop_index = len(completed)

    if "completed_stop_ids" in body:
        value = body["completed_stop_ids"]
        if not isinstance(value, list) or any(
            not isinstance(stop_id, int) or isinstance(stop_id, bool)
            for stop_id in value
        ):
            return make_response(
                jsonify({"error": "completed_stop_ids must be a JSON list of integers."}),
                400,
            )
        stop_ids = {location.id for location in hunt.locations}
        if any(stop_id not in stop_ids for stop_id in value):
            return make_response(
                jsonify({"error": "completed_stop_ids contains a stop outside this hunt."}),
                400,
            )
        progress.completed_stop_ids = list(dict.fromkeys(value))

    if "is_complete" in body:
        value = body["is_complete"]
        if not isinstance(value, bool):
            return make_response(
                jsonify({"error": "is_complete must be a boolean."}),
                400,
            )
        progress.is_complete = value
    elif body.get("completed") is True:
        progress.is_complete = True

    progress.updated_at = datetime.now(timezone.utc)
    try:
        db.session.add(progress)
        db.session.commit()
        return jsonify(_progress_payload(hunt))
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.exception("Failed to update hunt progress")
        return make_response(jsonify({"error": "Unable to save or retrieve hunt data. Please retry."}), 500)

@bp.get("/<int:char_id>/locations", strict_slashes=False)
def get_hunt(char_id):
    hunt = validate_model(Hunt, char_id)

    if not hunt:
        return make_response(jsonify(f"No hunt found for ID {char_id}"), 404)

    locations = (
        Location.query.filter_by(hunt_id=hunt.id).order_by(Location.id).all()
    )
    response = {
        "hunt_Id": hunt.id,
        "Locations": []
    }
    for location in locations:
        stop = _playable_stop(location, hunt.game_type)
        response["Locations"].append({
            "location name": location.name,
            "location lat": location.latitude,
            "location long": location.longitude,
            "location description": stop["description"],
            "story_url": stop["story_url"],
            "location clues": stop["clues"],
            "final_nudge": stop["final_nudge"],
            "location id": location.id
        })

    return jsonify(response)

def _generation_response(hunt, actual, **summary):
    requested = int(hunt.num_sites)
    return jsonify({"status": "short" if actual < requested else "ready",
                    "requested": requested, "available": actual, **summary}), 201


@bp.post("/<int:char_id>/generate_locations", strict_slashes=False)
def add_locations(char_id):
    hunt = validate_model(Hunt, char_id)

    # Check if locations have already been generated
    if hunt.locations:
        return _generation_response(hunt, len(hunt.locations))

    request_body = request.get_json(silent=True) or {}
    if not isinstance(request_body, dict):
        return make_response(jsonify({"error": "A JSON object is required."}), 400)

    previous = request_body.get("previous_names", [])
    if not isinstance(previous, list) or len(previous) > 60 or not all(isinstance(n, str) for n in previous):
        return make_response(jsonify({"error": "Invalid previous stop names."}), 400)

    route_summary = {}
    try:
        locations = generate_locations(
            hunt,
            route_coordinates=request_body.get("route_coordinates"),
            expanded=request_body.get("expanded") is True,
            previous_names=previous,
            round_trip=request_body.get("round_trip") is True,
            total_distance=request_body.get("total_distance") is True,
            route_summary=route_summary,
        )
    except WalkingDistancesUnavailable:
        return jsonify({"error": "Walking routes are temporarily unavailable. Please try again.",
                        "code": "walking_unavailable"}), 503
    except InsufficientCoverage as error:
        current_app.logger.warning(
            "generate_locations unavailable hunt_id=%s theme=%r count=%s reason=%s",
            char_id, hunt.game_type, hunt.num_sites, error,
        )
        return jsonify({"status": "unavailable", "requested": int(hunt.num_sites),
                        "available": 0, "reason": str(error)}), 200
    except PlaceServiceError as error:
        current_app.logger.warning("Generation failed for hunt %s: %s", char_id, error)
        return make_response(jsonify({"error": str(error)}), 502)
    except (TypeError, ValueError) as error:
        return make_response(jsonify({"error": str(error)}), 400)
    except Exception as error:
        current_app.logger.exception("Unexpected failure generating stops for hunt %s", hunt.id)
        return make_response(
            jsonify({"error": "Could not generate stops for this hunt. Please retry."}),
            502,
        )

    # Add new locations to the database
    try:
        new_locations = []

        for location in locations:
            new_location = Location(
                name=location.get("name", ""),
                latitude=str(location.get("latitude", "")),
                longitude=str(location.get("longitude", "")),
                description=_stored_description(location, hunt.game_type),
                clues=location.get("clues", []),
                hunt=hunt
            )
            new_locations.append(new_location)

        db.session.add_all(new_locations)
        db.session.commit()

        return _generation_response(hunt, len(locations), **route_summary)

    except SQLAlchemyError as e:
        db.session.rollback()
        current_app.logger.exception("Failed to save locations for hunt %s", hunt.id)
        return make_response(jsonify({"error": "Failed to save hunt stops."}), 500)

def generate_locations(hunt, route_coordinates=None, expanded=False, previous_names=(), round_trip=False,
                       total_distance=False, route_summary=None):
    latitude = float(hunt.start_latitude)
    longitude = float(hunt.start_longitude)
    distance_miles = float(hunt.distance)
    count = int(hunt.num_sites)

    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        raise ValueError("Invalid hunt coordinates.")
    if not 0.1 <= distance_miles <= 20 or not 1 <= count <= 12:
        raise ValueError("Invalid hunt parameters.")

    budgeted = round_trip or total_distance
    if budgeted and route_coordinates:
        raise ValueError("A total-distance hunt cannot also have a destination.")
    walking_cache = {} if budgeted else None
    token = round_trip_budget.set(((latitude, longitude), distance_miles * 1609.344, walking_cache, round_trip) if budgeted else None)
    try:
        places = generate_places(
            latitude,
            longitude,
            distance_miles / 2 if round_trip else distance_miles,
            count,
            hunt.game_type,
            route_coordinates=route_coordinates,
            **({"expanded": True} if expanded else {}),
            **({"previous_names": previous_names} if previous_names else {}),
        )
    finally:
        round_trip_budget.reset(token)
    if budgeted and not places:
        raise InsufficientCoverage("Could not verify the requested number of stops within your walking distance. Try again or adjust your choices.")
    places = order_open(latitude, longitude, places, _distance_meters,
                        return_to_start=round_trip,
                        destination=route_coordinates[-1] if route_coordinates else None,
                        max_meters=distance_miles * 1609.344 if budgeted else None,
                        walking_cache=walking_cache, route_summary=route_summary)
    return places


@bp.put("/<int:char_id>", strict_slashes=False)
def update_hunt(char_id):
    hunt = validate_model(Hunt, char_id)

    request_body = request.get_json()

    try:
        hunt.start_latitude = request_body.get('start_latitude', hunt.start_latitude)
        hunt.start_longitude = request_body.get('start_longitude', hunt.start_longitude)
        hunt.distance = request_body.get('distance', hunt.distance)
        hunt.num_sites = request_body.get('num_sites', hunt.num_sites)
        hunt.game_type = request_body.get('game_type', hunt.game_type)

        db.session.commit()

        return make_response(hunt.to_dict(), 200)

    except KeyError as e:
        abort(make_response({"message": f"missing required value: {e}"}, 400))

    except SQLAlchemyError as e:
        db.session.rollback()
        return make_response(jsonify("Failed to update hunt."), 500)


@bp.delete("/<int:char_id>", strict_slashes=False)
@api_bp.delete("/<int:char_id>", strict_slashes=False)
def delete_hunt(char_id):
    hunt = validate_model(Hunt, char_id)

    try:
        db.session.delete(hunt)
        db.session.commit()

        response = make_response(jsonify(f"Hunt ID {hunt.id} deleted successfully"), 200)
        response.delete_cookie(_cookie_name(char_id))
        return response

    except SQLAlchemyError as e:
        db.session.rollback()
        return make_response(jsonify("Failed to delete hunt."), 500)

def validate_model(cls, id):
    try:
        id = int(id)
    except ValueError:
        abort(make_response({"message": f"{cls.__name__} {id} invalid"}, 400))

    token = request.cookies.get(_cookie_name(id))
    model = db.session.get(cls, id) if token else None
    if not model or not model.owner_digest or not secrets.compare_digest(
        model.owner_digest, hashlib.sha256(token.encode()).hexdigest()
    ):
        abort(make_response({"error": "Hunt not found."}, 404))
    return model
