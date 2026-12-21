
from flask import Blueprint, current_app, jsonify, request, abort, make_response
from datetime import datetime, timezone
from ..db import db
from ..models.location import Location
from ..models.hunt import Hunt
from ..models.progress import Progress
from sqlalchemy.exc import SQLAlchemyError
from ..services.providers import settled, suggestions, SEARCH
from ..services.place_generator import (
    PlaceServiceError,
    _distance_meters,
    generate_places,
    improve_clues,
    geocode_address,
)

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

        db.create_all()
        new_hunt = Hunt(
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
        return make_response(response, 201)
    except Exception as error:
        current_app.logger.exception("Failed to create a hunt")
        try:
            db.session.rollback()
        except Exception:
            current_app.logger.exception("Failed to roll back failed hunt creation")
        return make_response(jsonify({"error": str(error)}), 500)

@bp.get("", strict_slashes=False)
def get_hunts():
    hunts = Hunt.query.all()
    response = []

    for hunt in hunts:
        response.append({
            "id": hunt.id,
            "start_latitude": hunt.start_latitude,
            "start_longitude": hunt.start_longitude,
            "distance": hunt.distance,
            "num_sites": hunt.num_sites,
            "game_type": hunt.game_type
        })

    return jsonify(response)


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
        "stops": [{**location.to_dict(), "clues": improve_clues({"name": location.name}, location.clues)}
                  for location in hunt.locations],
        "progress": progress.to_dict(),
    }


@bp.get("/<int:hunt_id>/progress", strict_slashes=False)
@api_bp.get("/<int:hunt_id>/progress", strict_slashes=False)
def get_hunt_progress(hunt_id):
    hunt = db.session.get(Hunt, hunt_id)
    if hunt is None:
        return make_response(jsonify({"error": "Hunt not found."}), 404)
    try:
        return jsonify(_progress_payload(hunt))
    except SQLAlchemyError as error:
        db.session.rollback()
        current_app.logger.exception("Failed to read hunt progress")
        return make_response(jsonify({"error": str(error)}), 500)


@bp.patch("/<int:hunt_id>/progress", strict_slashes=False)
@api_bp.patch("/<int:hunt_id>/progress", strict_slashes=False)
def update_hunt_progress(hunt_id):
    hunt = db.session.get(Hunt, hunt_id)
    if hunt is None:
        return make_response(jsonify({"error": "Hunt not found."}), 404)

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
        return make_response(jsonify({"error": str(error)}), 500)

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
        response["Locations"].append({
            "location name": location.name,
            "location lat": location.latitude,
            "location long": location.longitude,
            "location description": location.description,
            "location clues": improve_clues({"name": location.name}, location.clues),
            "location id": location.id
        })

    return jsonify(response)

@bp.post("/<int:char_id>/generate_locations", strict_slashes=False)
def add_locations(char_id):
    hunt = validate_model(Hunt, char_id)

    # Check if locations have already been generated
    if hunt.locations:
        return make_response(jsonify(f"Locations already generated for Hunt ID {hunt.id}"), 201)

    request_body = request.get_json(silent=True) or {}
    if not isinstance(request_body, dict):
        return make_response(jsonify({"error": "A JSON object is required."}), 400)

    try:
        locations = generate_locations(
            hunt,
            route_coordinates=request_body.get("route_coordinates"),
        )
    except PlaceServiceError as error:
        return make_response(jsonify({"error": str(error)}), 502)
    except (TypeError, ValueError) as error:
        return make_response(jsonify({"error": str(error)}), 400)
    except Exception as error:
        current_app.logger.exception("Unexpected failure generating stops for hunt %s", hunt.id)
        return make_response(
            jsonify({"error": f"Could not generate stops for this hunt: {str(error)[:200]}"}),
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
                description=location.get("description", ""),
                clues=location.get("clues", []),
                hunt=hunt
            )
            new_locations.append(new_location)

        db.session.add_all(new_locations)
        db.session.commit()

        return make_response(jsonify(f"Locations successfully added to Hunt ID {hunt.id}"), 201)

    except SQLAlchemyError as e:
        db.session.rollback()
        current_app.logger.exception("Failed to save locations for hunt %s", hunt.id)
        return make_response(jsonify({"error": f"Failed to save hunt stops: {e}"}), 500)

def generate_locations(hunt, route_coordinates=None):
    latitude = float(hunt.start_latitude)
    longitude = float(hunt.start_longitude)
    distance_miles = float(hunt.distance)
    count = int(hunt.num_sites)

    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        raise ValueError("Invalid hunt coordinates.")
    if not 0.1 <= distance_miles <= 20 or not 1 <= count <= 12:
        raise ValueError("Invalid hunt parameters.")

    places = generate_places(
        latitude,
        longitude,
        distance_miles,
        count,
        hunt.game_type,
        route_coordinates=route_coordinates,
    )
    if not route_coordinates:
        # Stops are played in order, so the nearest one to the player comes first.
        places = sorted(
            places,
            key=lambda place: _distance_meters(
                (latitude, longitude),
                (float(place["latitude"]), float(place["longitude"])),
            ),
        )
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
        return make_response(jsonify(f"Failed to update hunt: {str(e)}"), 500)


@bp.delete("/<int:char_id>", strict_slashes=False)
def delete_hunt(char_id):
    hunt = validate_model(Hunt, char_id)

    try:
        db.session.delete(hunt)
        db.session.commit()

        return make_response(jsonify(f"Hunt ID {hunt.id} deleted successfully"), 200)

    except SQLAlchemyError as e:
        db.session.rollback()
        return make_response(jsonify(f"Failed to delete hunt: {str(e)}"), 500)

# # Locations I can't quite figure out why I'd want to update locations or how that would work in the game play. I think it's smarter to just delete and regenerate locations. Saves space and time.
#
# @bp.put("/locations/<int:location_id>", strict_slashes=False)
# def update_location(location_id):
#     location = validate_model(Location, location_id)

#     request_body = request.get_json()

#     try:
#         location.name = request_body.get('name', location.name)
#         location.start_latitude = request_body.get('start_latitude', location.start_latitude)
#         location.start_longitude = request_body.get('start_longitude', location.start_longitude)
#         location.description = request_body.get('description', location.description)
#         location.clues = request_body.get('clues', location.clues)

#         db.session.commit()

#         return make_response(location.to_dict(), 200)

#     except KeyError as e:
#         abort(make_response({"message": f"missing required value: {e}"}, 400))

#     except SQLAlchemyError as e:
#         db.session.rollback()
#         return make_response(jsonify(f"Failed to update location: {str(e)}"), 500)


# @bp.delete("/locations/<int:location_id>", strict_slashes=False)
# def delete_location(location_id):
#     location = validate_model(Location, location_id)

#     try:
#         db.session.delete(location)
#         db.session.commit()

#         return make_response(jsonify(f"Location ID {location.id} deleted successfully"), 200)

#     except SQLAlchemyError as e:
#         db.session.rollback()
#         return make_response(jsonify(f"Failed to delete location: {str(e)}"), 500)


def validate_model(cls, id):
    try:
        id = int(id)
    except ValueError:
        abort(make_response({"message": f"{cls.__name__} {id} invalid"}, 400))

    model = cls.query.get(id)
    if not model:
        abort(make_response({"message": f"{cls.__name__} {id} not found"}, 404))

    return model
