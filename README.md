# Games Afoot

Games Afoot is a mobile map-based walking game where players follow progressive, story-driven clues blending local history and observable street-level details to discover real-world spots within a neighborhood search circle, a specific walking distance from their start location, or a designated destination.

The Flask API finds named public places in
OpenStreetMap, adds available Wikipedia history, and saves each hunt and its stops in PostgreSQL. The React + Vite client renders the walk with Leaflet. Groq for clue writing. DM Sans is loaded from Google Fonts.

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
| `PUT` | `/hunts/{id}` | Update hunt setup fields. |
| `DELETE` | `/hunts/{id}` | Delete a hunt. |

The client restores active hunts through `GET /hunts/{id}/progress`.
End Hunt and the final discovery delete the hunt, progress and clue-bearing
locations together. The final score stays on screen until the player leaves.
If deletion fails, End Hunt retries it.

The setup uses the player’s location or a supplied start address. An optional destination uses a public OSRM-compatible
foot-routing service. Leaving the destination field previews the route and pins
the exact geocoded address rather than the routing service's nearby snapped point;
generated stops are limited to the walking route corridor.
Players can mark a stop within 25 feet and manually confirm within 50 feet.
When reported location accuracy is worse than 12.19 meters, manual confirmation
extends to 75 feet.

## Deployment configuration

1. Ship the application, migrations, scripts, `app/data/places.sqlite3` and
   `app/data/places.json` together. Run `npm ci` and `npm run build` at the
   repository root. The build checks the catalog checksum and historical
   profiles. Vercel includes the read-only catalog with the API.
2. Use a separate Neon branch for preview. The Vercel production build uses
   DATABASE_URL to upgrade an existing hunt and location schema transactionally.
   It adds missing runtime tables and the ownership column and fails on error.
   It leaves Alembic stamps unchanged. For fresh databases, preview environments
   and full migration tracking, run
   `python -m flask --app app:create_app db upgrade` with the target branch's
   direct DATABASE_URL. For an existing unversioned database, first compare
   hunt and location against migration c3d8d86c58dd, including the clues array
   and foreign key. Only if they match and Alembic has no current revision,
   run `python -m flask --app app:create_app db stamp c3d8d86c58dd` before
   upgrading. Never stamp a new database. Back up before migration.
3. Set the corresponding pooled Neon URL as `DATABASE_URL` for the Vercel
   runtime. Leave `VITE_API_URL` and `CATALOG_ONLY` unset. Groq enrichment uses
   the optional server-side `GROQ_API_KEY`. Keep secrets out of Vite.
4. Check `/api/health` for HTTP 200 and both flags true. On preview, create a
   hunt, reload after unlocking a clue and use End Hunt. Confirm the saved
   game disappears. Check live geocoding, pedestrian routing and source
   availability before promotion. Health checks only cover catalog and schema.

Hunt access requires the same browser's HttpOnly session cookie. Refresh keeps
it. Clearing cookies or ending the browser session can prevent recovery.
Pre-upgrade hunts have no ownership credentials and cannot be resumed after
cutover. Schedule the cutover between games. Older rows stay in the database.

To refresh bundled data, rebuild the snapshot below and run
`python -m scripts.package_catalog catalog.local/places.jsonl.gz`. Keep both
generated files in the release. Loading catalog rows into Neon is optional.

## Search and generation

Keep the default same-origin `/api` proxy. Flask sends suggestions to Photon
after a typing pause and falls back to geotagged Wikipedia titles. Public
Nominatim is for submitted addresses only. No new keys are required.
Leaflet tiles and walking directions still load from their respective services.

PostgreSQL coordinates Photon and Nominatim reservations across workers. Photon requests are spaced
at least 300 ms apart and Nominatim requests at least one second apart.
Busy providers are skipped. Blocked or throttled lookups respect numeric
Retry-After values or pause for 60 seconds. Other providers use per-process cooldowns.

Each hunt searches the indexed public catalog first. If enough stops pass
the route and clue checks, the server skips live discovery and Groq.
Sparse searches can supplement the catalog with live sources. The game
offers a shorter hunt when only some stops qualify. A search with no usable
stops returns a 422 response with a message for the player.
Simultaneous identical source requests share work. Completed search results
for hunts and generated clues are never cached across rounds. The address
autocomplete cache is separate and expires after three minutes.

For relevant history walks the [NYC LGBT Historic Sites Project](https://www.nyclgbtsites.org/)
supplies regional records and selected site overviews. Historical addresses
can mark former venues. Selected map records can also be enriched using
their Wikidata and Wikipedia links.

Hidden History can also query [NYC Parks historical signs](https://data.cityofnewyork.us/Recreation/Directory-Historical-Signs/xdkk-pvdv)
and [Manhattan park boundaries](https://data.cityofnewyork.us/Recreation/Parks-Properties/enfh-gkve).
The server caches these public exports for one hour and matches signs to
small parks by property ID and name. Markers represent boundary points.
The catalog is imported separately. Routes and puzzles are generated at play time.

Each new hunt draws a random bonus under 25 points per catalog place or 15 points per combined candidate
before selection. The tab keeps the last set of public place names in memory
to favor different stops on the next search. Clue writing varies its focus and source-only clues draw
from validated sentence combinations. Destination searches rotate through
available walking alternatives. Sparse sources and single-path routes can
cause repeats. Refresh restores the active hunt, including its final score.
End Hunt or New Hunt deletes the hunt, stops, clues and progress.

## Route planning and verification

The generator scores eligible records using theme relevance (35%), cultural
and historical significance (25%), source detail (20%), walking convenience
(15%) and variety across the selected stops (5%). Nearby records need a
matching identity within 75 m to merge. Stops are more than 22.86 m apart
and no stop has more than one neighbor within 40 m.

Going the distance caps the full pedestrian route, including the return
leg for round trips. For up to six stops the planner starts with 12 nearby
candidates and can expand to 60. It sends the origin and candidate coordinates
to the [OSRM foot router](https://routing.openstreetmap.de/about.html).
If a small table fails, it can send those coordinates to the
[Valhalla pedestrian router](https://valhalla.github.io/valhalla/start/introduction/)
for verification. Newly generated distance hunts return `walking_distance_m`.
If neither router can verify the walk, generation returns HTTP 503 and saves
no unverified stops. The browser loads map directions separately.

Destination routes start with a 400 m corridor and require forward progress.
Expanding a destination search widens the corridor by 100 m per selected
mile, capped at 400 m extra.

Generation budgets 36 seconds for provider work within the 60-second
Vercel function. Discovery waits up to eight seconds (14 for NYC Parks) without an immediate repeat when results are empty. Extra context has a 2.5-second budget. Groq receives
only the theme and selected public place details. Only failed stops go
to the alternate model. Rate limits trigger a per-process cooldown.
If both models fail, the server can use complete sentences from the
current stop's source records. The same factual and puzzle checks apply.
Source sentences may recur when the provider returns the same facts.
Incomplete sets are replaced from the reserve pool while time remains.
Nearby records merge only on matching normalized names, supplied aliases
or a shared Wikidata ID.
A short response includes `status`, `requested` and `available`. Players can
accept, expand or search again. Ending a hunt still deletes its data.

Run `flask --app app:create_app db upgrade` against the direct PostgreSQL URL
before deployment. The `source_cache` table holds public descriptions and
overviews for 24 hours. Expired records are ignored and pruned on writes.
The cache stores neither player routes nor generated clues. No new key is
needed. If the cache is unavailable, generation continues with live sources.

Run `python -m unittest discover -s tests`, `node --test tests/*.test.mjs`
and `npm run build`. With Vite running, run `node tests/shortHunt.browser.mjs`
to exercise all three choices. Set `CHROME_PATH` for a custom Chromium
executable and `TEST_URL` for a non-default local Vite URL.


## Reloading the public place catalog locally

Use the project virtual environment and set DATABASE_URL to the local PostgreSQL
instance. The following commands restore the snapshot created on this computer.

```sh
python -m flask --app app:create_app db upgrade
python -m scripts.import_catalog catalog.local/places.jsonl.gz --load-local
```

Import replaces the represented sources in one transaction. It leaves player
tables alone. The database uses latitude and longitude indexes followed by
distance and route checks. Set CATALOG_ONLY=1 on the API server to test
generation without live discovery or AI. Browser map tiles, address search and
pedestrian routing still use external services.

To rebuild the snapshot from the original Downloads files and staged exports,
run the following before loading. The catalog.local directory is gitignored.
Back it up separately to keep these files when moving the project.

Save the [NPS listed properties workbook](https://www.nps.gov/subjects/nationalregister/data-downloads.htm)
as `catalog.local/exports/national.xlsx`. The release uses the May 22, 2026
workbook. The importer joins its areas of significance to the point export
by reference number and checks the state and address restriction. A listing
date records recognition, not construction. The separate accounts in
`scripts/accounts.json` attach source material to existing record IDs.
No test routes or city centers are used for player searches.

```sh
python -m scripts.import_catalog catalog.local/places.jsonl.gz --downloads "$HOME/Downloads" --exports catalog.local/exports --wiki catalog.local/wiki
python -m scripts.package_catalog catalog.local/places.jsonl.gz
node scripts/check-catalog.mjs
python -m unittest discover -s tests -p test_us_coverage.py
```

The importer reads the supplied GreenThumb garden polygons and inspection CSV,
historic district polygons, UNESCO components and named HOTOSM records.
Duplicate formats, metadata and data dictionaries supply no additional stops.
Both supplied KMZ files reference the same National Register service.
Districts enrich NYC landmarks. Context-only entries, including the outlying
islands, stay out of gameplay. A catalog candidate still needs three valid
clues. A coordinate does not establish public access or current opening hours.
Review access, accuracy and redistribution rights before publishing.

Staged exports include National Register point pages (nps/*.json ordered by
OBJECTID with 2,000 rows per full page), NYC individual landmark sites
(buis-pvji GeoJSON as lpc.json), NYC Parks properties (parks.json) and
historical signs (signs.json), and the NYC LGBT Historic Sites Project index
(lgbt.json). The wiki directory contains geotagged English Wikipedia
introductions from sampled cities. The optional wiki-review.json file maps
excluded page titles to reasons for review. Source files hold public place
data only. They contain no player routes or saved games.
