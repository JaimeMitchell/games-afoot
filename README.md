# Games Afoot

A privacy-conscious walking hunt: the Flask API finds named public places in
OpenStreetMap, adds available Wikipedia history, and saves each hunt and its
stops in PostgreSQL. The React + Vite client renders the walk with Leaflet.
No AI services or API keys are used; DM Sans is loaded from Google Fonts.

## App

**[View Live Demo](https://games-afoot.vercel.app)**

## Local development

1. Install Node.js and Python dependencies:

   ```sh
   npm install
   python -m pip install -r requirements.txt
   ```

2. Set `DATABASE_URL` to a PostgreSQL connection string. A Neon pooled URL is
   appropriate for application traffic; run database migrations with a direct
   (non-pooled) URL:

   ```sh
   DATABASE_URL="postgresql://<role>:<password>@<host>/<database>" flask --app app:create_app db upgrade
   ```
3. Start the frontend with `npm run dev`. The Vite configuration proxies
   `/api` requests to `http://127.0.0.1:5000`; start the Flask app separately
   with `flask --app app:create_app run --port 5000`.
4. Build the client with `npm run build`.

The frontend uses the same-origin `/api` prefix by default. Set
`VITE_API_URL` only when the API is hosted at a different origin.

## API endpoints

All API paths are under `/api` on Vercel. The app also accepts the unprefixed
paths for local development.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/geocode?q={address}` | Resolve an address using OpenStreetMap Nominatim. |
| `POST` | `/hunts` | Create a hunt. JSON: `start_latitude`, `start_longitude`, `distance` (miles), `num_sites`, and `game_type`. Returns the hunt record with its ID. |
| `POST` | `/hunts/{id}/generate_locations` | Find real OSM places, add Wikipedia summaries/clues when available, and persist the stops. Optionally accepts `route_coordinates` as `[latitude, longitude]` pairs for Destination Mode. Existing stops are reused. |
| `GET` | `/hunts/{id}/locations` | Return the saved hunt stops and clues. |
| `GET` | `/hunts` | List hunts. |
| `PUT` | `/hunts/{id}` | Update hunt setup fields. |
| `DELETE` | `/hunts/{id}` | Delete a hunt. |

The client uses geocoding, hunt creation, location generation, and location
retrieval. Scores and visit progress remain in the browser because the current
backend has no progress endpoint.

The setup defaults to New York City, a one-mile walking radius, and the custom
theme `LGBTQI Landmarks`. An optional destination uses a public OSRM-compatible
foot-routing service. Leaving the destination field previews the route and pins
the exact geocoded address rather than the routing service's nearby snapped point;
generated stops are limited to the walking route corridor.
Players can mark a stop within 25 feet and manually confirm within 50 feet.
When reported location accuracy is worse than 12.19 meters, manual confirmation
extends to 75 feet.

## Deployment configuration

Add `DATABASE_URL` in the Vercel project settings. It must point to a PostgreSQL
database; use the pooled Neon URL for serverless requests. There is no
`OPENAI_API_KEY` or other API key requirement. `VITE_API_URL` is optional and
should normally be left unset for same-origin deployment.

The address fields send search text to Photon after a short typing pause.
Selecting a suggestion uses its coordinates directly. Manually submitted
addresses use OpenStreetMap Nominatim. Nearby places come from Overpass.
Wikipedia's public API provides optional history. Hunt coordinates and generated
stops are stored in the configured PostgreSQL database. The backend sets a
descriptive User-Agent on its public API requests and falls back to OSM tags when
Wikipedia has no matching article.
