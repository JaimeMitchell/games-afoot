# Games Afoot

A privacy-conscious walking hunt: the Flask API finds named public places in
OpenStreetMap, adds available Wikipedia history, and saves each hunt and its
stops in PostgreSQL. The React + Vite client renders the walk with Leaflet.
Groq clue writing is optional. DM Sans is loaded from Google Fonts.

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
| `GET` | `/geocode?q={address}` | Resolve an address or append `&suggest=1` for autocomplete. |
| `POST` | `/hunts` | Create a hunt. JSON: `start_latitude`, `start_longitude`, `distance` (miles), `num_sites`, and `game_type`. Returns the hunt record with its ID. |
| `POST` | `/hunts/{id}/generate_locations` | Find real OSM places, add Wikipedia summaries/clues when available, and persist the stops. Optionally accepts `route_coordinates` as `[latitude, longitude]` pairs for Destination Mode. Existing stops are reused. |
| `GET` | `/hunts/{id}/locations` | Return the saved hunt stops and clues. |
| `GET` | `/hunts` | List hunts. |
| `PUT` | `/hunts/{id}` | Update hunt setup fields. |
| `DELETE` | `/hunts/{id}` | Delete a hunt. |

The client restores saved hunts through `GET /hunts/{id}/progress`.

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

## Search and generation

Keep the default same-origin `/api` proxy. Flask sends suggestions to Photon
after a typing pause and falls back to geotagged Wikipedia titles. Public
Nominatim is for submitted addresses only. No new keys are required.
Leaflet tiles and walking directions still load from their respective services.

Provider limits apply per warm Python process. Photon requests are spaced
at least 300 ms apart and Nominatim requests at least one second apart.
Busy providers are skipped. Blocked or throttled lookups respect numeric
Retry-After values or pause for 60 seconds. Multiple replicas need a shared
limiter or a dedicated geocoder to enforce an app-wide quota.

Generation shares in-flight lookups and caches successful nonempty source
results for three minutes (128 entries). Map and Wikipedia keys include
theme and search region. For relevant historical walks within its coverage,
the [NYC LGBT Historic Sites Project](https://www.nyclgbtsites.org/) provides
a live feed cached across routes. Historic stops can mark former venues.
Only matching stops within the walking area are used. A hunt may be shorter
when sources fail or there are too few qualifying sites.

The Flask handler waits up to eight seconds for sources and another five
for optional clue writing, leaving room for database work within the
60-second function setting in `vercel.json`. Set server-only `GROQ_API_KEY`
to enable writing from selected place facts. Otherwise the app builds
puzzles from those facts and the place name. Wording can repeat. New hunts
do not reuse a cache of completed clues. Resuming keeps saved clues stable.
