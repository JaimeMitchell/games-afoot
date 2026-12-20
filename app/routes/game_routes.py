
from flask import Blueprint, current_app, jsonify, request, abort, make_response
from ..db import db
from ..models.location import Location
from ..models.hunt import Hunt
from sqlalchemy.exc import SQLAlchemyError
from ..services.place_generator import (
    PlaceServiceError,
    generate_places,
    geocode_address,
)

bp = Blueprint("hunts", __name__, url_prefix="/hunts")
geocode_bp = Blueprint("geocode", __name__, url_prefix="/geocode")


@geocode_bp.get("")
def lookup_address():
    address = (request.args.get("q") or "").strip()
    if not address:
        return make_response(jsonify({"message": "An address is required."}), 400)
    if len(address) > 250:
        return make_response(jsonify({"message": "Address is too long."}), 400)

    try:
        result = geocode_address(address)
    except PlaceServiceError as error:
        return make_response(jsonify({"message": str(error)}), 502)
    if result is None:
        return make_response(jsonify({"message": "No matching address was found."}), 404)
    return jsonify(result)

@bp.post("", strict_slashes=False)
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
        db.session.add(new_hunt)
        db.session.commit()

        return make_response(new_hunt.to_dict(), 201)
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

@bp.get("/<int:char_id>/locations", strict_slashes=False)
def get_hunt(char_id):
    hunt = validate_model(Hunt, char_id)

    if not hunt:
        return make_response(jsonify(f"No hunt found for ID {char_id}"), 404)

    locations = Location.query.filter_by(hunt_id=hunt.id).all()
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
            "location clues": location.clues,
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

    return generate_places(
        latitude,
        longitude,
        distance_miles,
        count,
        hunt.game_type,
        route_coordinates=route_coordinates,
    )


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
