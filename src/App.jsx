import { useEffect, useMemo, useState } from "react";
import {
    CircleMarker,
    MapContainer,
    Marker,
    TileLayer,
    Tooltip,
    useMap,
} from "react-leaflet";
import L from "leaflet";

const API_BASE = (import.meta.env.VITE_API_URL || "/api").replace(/\/$/, "");
const DEFAULT_CENTER = [47.6062, -122.3321];
const ARRIVAL_RADIUS_METERS = 45;
const API_TIMEOUT_MS = 15000;

async function apiRequest(path, options = {}) {
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), API_TIMEOUT_MS);

    try {
        const response = await fetch(`${API_BASE}${path}`, {
            ...options,
            signal: controller.signal,
            headers: {
                ...(options.body ? { "Content-Type": "application/json" } : {}),
                ...options.headers,
            },
        });

        const contentType = response.headers.get("content-type") || "";
        const body = contentType.includes("application/json")
            ? await response.json()
            : await response.text();

        if (!response.ok) {
            const detail =
                body && typeof body === "object" ? body.message : body;
            throw new Error(detail || `Request failed (${response.status})`);
        }

        return body;
    } catch (error) {
        if (error.name === "AbortError") {
            throw new Error("The server took too long to respond. Please try again.");
        }
        throw error;
    } finally {
        clearTimeout(timeoutId);
    }
}

function distanceBetween(from, to) {
    const radians = (degrees) => (degrees * Math.PI) / 180;
    const [lat1, lon1] = from.map(radians);
    const [lat2, lon2] = to.map(radians);
    const latDelta = lat2 - lat1;
    const lonDelta = lon2 - lon1;
    const value =
        Math.sin(latDelta / 2) ** 2 +
        Math.cos(lat1) * Math.cos(lat2) * Math.sin(lonDelta / 2) ** 2;
    return 6371000 * 2 * Math.atan2(Math.sqrt(value), Math.sqrt(1 - value));
}

function normalizeLocations(payload) {
    const rows = Array.isArray(payload) ? payload : payload?.Locations;
    if (!Array.isArray(rows)) {
        throw new Error("The server returned locations in an unexpected format.");
    }

    return rows.map((row) => ({
        id: row.id ?? row["location id"],
        name: row.name ?? row["location name"] ?? "Untitled stop",
        latitude: Number(row.latitude ?? row["location lat"]),
        longitude: Number(row.longitude ?? row["location long"]),
        description: row.description ?? row["location description"] ?? "",
        clues: Array.isArray(row.clues ?? row["location clues"])
            ? row.clues ?? row["location clues"]
            : [],
    })).filter((location) =>
        Number.isFinite(location.latitude) && Number.isFinite(location.longitude)
    );
}

function MapRecenter({ position }) {
    const map = useMap();

    useEffect(() => {
        if (position) map.setView(position, Math.max(map.getZoom(), 14));
    }, [map, position]);

    return null;
}

function pinIcon(number, status) {
    return L.divIcon({
        className: "waypoint-icon-wrap",
        html: `<span class="waypoint-pin waypoint-pin--${status}"><span class="pin-number">${number}</span></span>`,
        iconSize: [36, 44],
        iconAnchor: [18, 40],
    });
}

function formatDistance(meters) {
    if (meters < 1000) return `${Math.max(1, Math.round(meters))} m`;
    return `${(meters / 1000).toFixed(1)} km`;
}

function App() {
    const [phase, setPhase] = useState("setup");
    const [address, setAddress] = useState("");
    const [startPosition, setStartPosition] = useState(null);
    const [playerPosition, setPlayerPosition] = useState(null);
    const [gameType, setGameType] = useState("Hidden history");
    const [distance, setDistance] = useState(2);
    const [stopCount, setStopCount] = useState(4);
    const [locations, setLocations] = useState([]);
    const [activeIndex, setActiveIndex] = useState(0);
    const [visited, setVisited] = useState([]);
    const [huntId, setHuntId] = useState(null);
    const [busy, setBusy] = useState(false);
    const [notice, setNotice] = useState("");

    const activeLocation = locations[activeIndex];
    const center = playerPosition || startPosition || DEFAULT_CENTER;
    const activeDistance = activeLocation && playerPosition
        ? distanceBetween(playerPosition, [
            activeLocation.latitude,
            activeLocation.longitude,
        ])
        : Number.POSITIVE_INFINITY;
    const isNear = activeDistance <= ARRIVAL_RADIUS_METERS;
    const unlockedClues = activeDistance <= 200
        ? 3
        : activeDistance <= 500
            ? 2
            : activeDistance <= 1000
                ? 1
                : 0;
    const score = visited.length * 100;
    const isComplete = phase === "hunt" && visited.length === locations.length;

    useEffect(() => {
        if (phase !== "hunt" || !navigator.geolocation) return undefined;

        const watchId = navigator.geolocation.watchPosition(
            ({ coords }) => setPlayerPosition([coords.latitude, coords.longitude]),
            (error) => setNotice(`Location unavailable: ${error.message}`),
            { enableHighAccuracy: true, maximumAge: 5000, timeout: 15000 }
        );

        return () => navigator.geolocation.clearWatch(watchId);
    }, [phase]);

    const locateMe = () => {
        setNotice("");
        if (!navigator.geolocation) {
            setNotice("This browser does not support location services.");
            return;
        }

        navigator.geolocation.getCurrentPosition(
            ({ coords }) => {
                const position = [coords.latitude, coords.longitude];
                setStartPosition(position);
                setPlayerPosition(position);
                setAddress("Current location");
            },
            (error) => setNotice(`Could not get your location: ${error.message}`),
            { enableHighAccuracy: true, timeout: 15000 }
        );
    };

    const resolveAddress = async () => {
        const query = address.trim();
        if (!query || query === "Current location") {
            if (startPosition) return startPosition;
            throw new Error("Enter an address or use your current location.");
        }

        const result = await apiRequest(`/geocode?q=${encodeURIComponent(query)}`);
        return [Number(result.latitude), Number(result.longitude)];
    };

    const startHunt = async (event) => {
        event.preventDefault();
        setBusy(true);
        setNotice("");

        try {
            const position = await resolveAddress();
            setStartPosition(position);
            setPlayerPosition(position);

            const hunt = await apiRequest("/hunts", {
                method: "POST",
                body: JSON.stringify({
                    start_latitude: String(position[0]),
                    start_longitude: String(position[1]),
                    distance: String(distance),
                    num_sites: String(stopCount),
                    game_type: gameType,
                }),
            });
            if (!hunt?.id) throw new Error("The server did not return a hunt ID.");

            setHuntId(hunt.id);
            await apiRequest(`/hunts/${hunt.id}/generate_locations`, {
                method: "POST",
            });
            const result = await apiRequest(`/hunts/${hunt.id}/locations`);
            const stops = normalizeLocations(result);
            if (!stops.length) {
                throw new Error("No valid stops were returned for this hunt.");
            }

            setLocations(stops);
            setActiveIndex(0);
            setVisited([]);
            setPhase("hunt");
        } catch (error) {
            setNotice(error.message || "Unable to start a hunt right now.");
        } finally {
            setBusy(false);
        }
    };

    const completeStop = () => {
        if (!activeLocation || !isNear) return;
        setVisited((current) =>
            current.includes(activeIndex) ? current : [...current, activeIndex]
        );
        if (activeIndex < locations.length - 1) {
            setActiveIndex((index) => index + 1);
        }
    };

    const resetHunt = () => {
        setPhase("setup");
        setLocations([]);
        setVisited([]);
        setActiveIndex(0);
        setHuntId(null);
        setNotice("");
    };

    const markers = useMemo(() => locations.map((location, index) => {
        const meters = playerPosition
            ? distanceBetween(playerPosition, [location.latitude, location.longitude])
            : Number.POSITIVE_INFINITY;
        const status = visited.includes(index)
            ? "found"
            : index === activeIndex
                ? meters <= 200
                    ? "near"
                    : "active"
                : "waiting";
        return { location, index, status };
    }), [activeIndex, locations, playerPosition, visited]);

    return (
        <main className="app-shell">
            <header className="topbar">
                <a className="wordmark" href="/" aria-label="Games Afoot home">
                    <img src="/brand/gamesafoot.svg" alt="Games Afoot" />
                </a>
                <div className="topbar-note">
                    <span className="live-dot" />
                    {phase === "hunt" ? "FIELD MODE" : "YOUR CITY, REIMAGINED"}
                </div>
                <a className="about-link" href="#how-it-works">HOW TO PLAY <span>↗</span></a>
            </header>

            <section className="workspace">
                <aside className="side-panel">
                    {phase === "setup" ? (
                        <div className="setup-content">
                            <p className="eyebrow"><span>01</span> THE ART OF WANDERING</p>
                            <h1>Take the<br /><em>long way.</em></h1>
                            <p className="intro-copy">
                                A little curiosity can turn any walk into a story.
                                Pick a starting point and we’ll find the trail.
                            </p>

                            <form className="setup-form" onSubmit={startHunt}>
                                <label className="field-label" htmlFor="start-point">STARTING POINT</label>
                                <div className="location-field">
                                    <span className="field-icon" aria-hidden="true">⌖</span>
                                    <input
                                        id="start-point"
                                        value={address}
                                        onChange={(event) => {
                                            setAddress(event.target.value);
                                            setStartPosition(null);
                                        }}
                                        placeholder="Address, neighborhood, or landmark"
                                        autoComplete="street-address"
                                    />
                                </div>
                                <button className="gps-link" type="button" onClick={locateMe}>
                                    <span aria-hidden="true">◎</span> USE MY CURRENT LOCATION
                                </button>

                                <div className="form-rule" />
                                <label className="field-label" htmlFor="theme">CHOOSE YOUR CURIOSITY</label>
                                <select id="theme" value={gameType} onChange={(event) => setGameType(event.target.value)}>
                                    <option>Hidden history</option>
                                    <option>Architecture &amp; design</option>
                                    <option>Art & culture</option>
                                    <option>Green spaces</option>
                                    <option>Local favorites</option>
                                </select>

                                <div className="range-row">
                                    <label className="field-label" htmlFor="distance">WALKING RADIUS</label>
                                    <output htmlFor="distance">{distance} <small>mi</small></output>
                                </div>
                                <input
                                    className="range-input"
                                    id="distance"
                                    type="range"
                                    min="1"
                                    max="8"
                                    value={distance}
                                    onChange={(event) => setDistance(event.target.value)}
                                />
                                <div className="range-ends"><span>1 mile</span><span>8 miles</span></div>

                                <div className="range-row stop-row">
                                    <label className="field-label" htmlFor="stops">NUMBER OF STOPS</label>
                                    <select id="stops" value={stopCount} onChange={(event) => setStopCount(event.target.value)}>
                                        {[3, 4, 5, 6].map((count) => (
                                            <option key={count} value={count}>{count} stops</option>
                                        ))}
                                    </select>
                                </div>

                                {notice && <p className="notice" role="alert">{notice}</p>}
                                <button className="primary-button" type="submit" disabled={busy}>
                                    {busy ? "Creating your hunt…" : "Start a hunt"} <span aria-hidden="true">→</span>
                                </button>
                            </form>

                            <div className="panel-footnote" id="how-it-works">
                                <span className="footnote-icon">✳</span>
                                <p><b>Made for meandering.</b><br />Address lookups go to OpenStreetMap; your hunt and stops are saved to the configured database.</p>
                            </div>
                        </div>
                    ) : (
                        <div className="hunt-content">
                            <p className="eyebrow"><span>FIELD NOTES</span> / HUNT {huntId}</p>
                            {isComplete ? (
                                <>
                                    <div className="completion-stamp">✳</div>
                                    <h1>Well <em>wandered.</em></h1>
                                    <p className="intro-copy">You found every stop and made a day of it.</p>
                                    <div className="score-card">
                                        <span>YOUR FIELD SCORE</span>
                                        <strong>{score}</strong>
                                        <small>{visited.length} discoveries made</small>
                                    </div>
                                    <button className="primary-button" type="button" onClick={resetHunt}>
                                        Plan another walk <span aria-hidden="true">→</span>
                                    </button>
                                </>
                            ) : activeLocation && (
                                <>
                                    <div className="hunt-summary">
                                        <span className="summary-tag">{gameType}</span>
                                        <span className="summary-tag">{distance} MILE LOOP</span>
                                    </div>
                                    <div className="progress-heading">
                                        <p className="eyebrow"><span>STOP {String(activeIndex + 1).padStart(2, "0")}</span> OF {String(locations.length).padStart(2, "0")}</p>
                                        <strong>{score}<small> PTS</small></strong>
                                    </div>
                                    <div className="progress-track" aria-label={`${visited.length} of ${locations.length} stops complete`}>
                                        <span style={{ width: `${(visited.length / locations.length) * 100}%` }} />
                                    </div>
                                    <h1 className="stop-title">
                                        {unlockedClues >= 3 ? activeLocation.name : "The next discovery"}
                                    </h1>
                                    <p className="distance-readout">
                                        <span className={`distance-dot ${isNear ? "distance-dot--near" : ""}`} />
                                        {playerPosition ? `${formatDistance(activeDistance)} from you` : "Waiting for your location"}
                                    </p>

                                    <section className="clue-card" aria-live="polite">
                                        <div className="card-kicker"><span>YOUR CLUES</span><span>{Math.min(unlockedClues, activeLocation.clues.length)} / {activeLocation.clues.length || 3} REVEALED</span></div>
                                        {unlockedClues === 0 ? (
                                            <div className="locked-clue">
                                                <span className="clue-number">01</span>
                                                <p>Your first clue will appear when you’re within 1 km.</p>
                                                <span className="lock-symbol">⌑</span>
                                            </div>
                                        ) : activeLocation.clues.slice(0, unlockedClues).map((clue, index) => (
                                            <div className="revealed-clue" key={`${activeLocation.id}-${index}`}>
                                                <span className="clue-number">{String(index + 1).padStart(2, "0")}</span>
                                                <p>{clue}</p>
                                            </div>
                                        ))}
                                        {unlockedClues > 0 && unlockedClues < activeLocation.clues.length && (
                                            <p className="next-clue-note">Get closer to uncover the next hint.</p>
                                        )}
                                    </section>

                                    <div className={`arrival-card ${isNear ? "arrival-card--ready" : ""}`}>
                                        <span className="arrival-symbol">{isNear ? "✳" : "↗"}</span>
                                        <p>{isNear ? "You’re at the spot." : "Keep wandering toward the pin."}<small>{isNear ? activeLocation.description : "Your next discovery is waiting."}</small></p>
                                    </div>
                                    <button className="primary-button" type="button" onClick={completeStop} disabled={!isNear}>
                                        {isNear ? "Mark this discovery" : "Get within 45 meters"} <span aria-hidden="true">→</span>
                                    </button>
                                </>
                            )}
                            {notice && <p className="notice" role="status">{notice}</p>}
                            <button className="quiet-button" type="button" onClick={resetHunt}>← END THIS WALK</button>
                        </div>
                    )}
                </aside>

                <section className="map-panel" aria-label="Hunt map">
                    <div className="map-badge"><img src="/mark.svg" alt="" /> {phase === "hunt" ? "YOUR WALK, UNFOLDING" : "A WORLD TO DISCOVER"}</div>
                    <div className="map-note">{phase === "hunt" ? "Trust your curiosity." : "Search. Walk. Arrive."}</div>
                    <MapContainer center={center} zoom={13} scrollWheelZoom>
                        <TileLayer
                            attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
                            url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
                        />
                        <MapRecenter position={center} />
                        {playerPosition && (
                            <CircleMarker
                                center={playerPosition}
                                radius={9}
                                pathOptions={{ color: "#fff", weight: 3, fillColor: "#266384", fillOpacity: 1 }}
                            >
                                <Tooltip>You are here</Tooltip>
                            </CircleMarker>
                        )}
                        {markers.map(({ location, index, status }) => (
                            <Marker
                                key={location.id ?? `${location.latitude}-${location.longitude}`}
                                position={[location.latitude, location.longitude]}
                                icon={pinIcon(index + 1, status)}
                            >
                                <Tooltip>
                                    {visited.includes(index) ? location.name : `Stop ${index + 1}`}
                                </Tooltip>
                            </Marker>
                        ))}
                    </MapContainer>
                    <button className="locate-button" type="button" onClick={locateMe} aria-label="Locate me" title="Locate me">
                        <span className="locate-target" aria-hidden="true">◎</span>
                    </button>
                    {phase === "hunt" && (
                        <div className="map-legend">
                            <span><i className="legend-dot legend-dot--active" /> NEXT STOP</span>
                            <span><i className="legend-dot legend-dot--found" /> FOUND</span>
                        </div>
                    )}
                    <div className="map-credit">OPENSTREETMAP <span>·</span> FIND YOUR OWN PACE</div>
                </section>
            </section>

            <footer className="page-footer">
                <span>GAMES AFOOT <span className="footer-divider">/</span> A FIELD GUIDE TO EVERYDAY ADVENTURE</span>
                <span>TAKE NOTHING BUT THE LONG WAY HOME.</span>
            </footer>
        </main>
    );
}

export default App;
