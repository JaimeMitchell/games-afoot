
if (typeof window !== 'undefined') {
  window.addEventListener('error', (e) => console.error('Caught UI error:', e.error || e.message));
}
function getMarkerUrl(name) {
    const isMobile = typeof window !== "undefined" && window.innerWidth < 768;
    const subfolder = isMobile ? "Ink" : "Mobile";
    const extension = isMobile ? "svg" : "png";
    return `/GamesAfoot-Map-Markers/${subfolder}/${name}.${extension}`;
}

function useResponsiveMarkerUrl(name) {
    const [url, setUrl] = useState(() => getMarkerUrl(name));
    useEffect(() => {
        const handleResize = () => {
            setUrl(getMarkerUrl(name));
        };
        window.addEventListener("resize", handleResize);
        return () => window.removeEventListener("resize", handleResize);
    }, [name]);
    return url;
}

function ResponsiveMarkerImage({ name, alt = "", width = 36, height = 36, style }) {
    const src = useResponsiveMarkerUrl(name);
    return <img src={src} alt={alt} width={width} height={height} style={{ display: "block", objectFit: "contain", ...style }} />;
}
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import {
    Circle,
    CircleMarker,
    MapContainer,
    Marker,
    TileLayer,
    Tooltip,
    useMap,
    useMapEvents,
} from "react-leaflet";
import L from "leaflet";

const API_BASE = (import.meta.env.VITE_API_URL || "/api").replace(/\/$/, "");
const DEFAULT_CENTER = [40.7128, -74.0060];
const DEFAULT_ORIGIN_ADDRESS = "New York City";
const ARRIVAL_RADIUS_METERS = 15.24;
const GPS_FALLBACK_RADIUS_METERS = 36.576;
const API_TIMEOUT_MS = 15000;
const GENERATE_TIMEOUT_MS = 75000;
const WALKING_ROUTE_URL = "https://routing.openstreetmap.de/routed-foot/route/v1/driving";
const CUSTOM_THEME = "__custom__";
const DEFAULT_THEME = "LGBTQI Landmarks";
const ACTIVE_HUNT_KEY = "activeHuntId";

function readActiveHuntId() {
    try {
        return window.localStorage.getItem(ACTIVE_HUNT_KEY);
    } catch {
        return null;
    }
}

function saveActiveHuntId(huntId) {
    try {
        window.localStorage.setItem(ACTIVE_HUNT_KEY, String(huntId));
    } catch {
        // Storage can be unavailable (private mode); the hunt just won't survive a refresh.
    }
}

function clearActiveHuntId() {
    try {
        window.localStorage.removeItem(ACTIVE_HUNT_KEY);
    } catch {
        // Nothing to clear if storage is unavailable.
    }
}

async function apiRequest(path, options = {}) {
    const controller = new AbortController();
    const { timeoutMs = API_TIMEOUT_MS, ...fetchOptions } = options;
    const timeoutId = setTimeout(() => controller.abort(), timeoutMs);

    try {
        const response = await fetch(`${API_BASE}${path}`, {
            ...fetchOptions,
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
            const detail = body && typeof body === "object"
                ? body.error || body.message
                : typeof body === "string" && !/^\s*</.test(body)
                    ? body
                    : null;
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

// Clues carry distances as [[m:350]] so they follow the MI/KM toggle.
function localizeClue(text, unit) {
    return String(text).replace(/\[\[m:(\d+)\]\]/g, (_, meters) => formatDistance(Number(meters), unit));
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

function MapRecenter({ position, routeCoordinates, focusPoints, focusKey }) {
    const map = useMap();
    const latestFocus = useRef(focusPoints);
    latestFocus.current = focusPoints;

    useEffect(() => {
        if (routeCoordinates?.length > 1) return;
        if (latestFocus.current?.length > 1) {
            map.fitBounds(latestFocus.current, { padding: [70, 70], maxZoom: 17 });
        }
    }, [map, routeCoordinates, focusKey]);

    useEffect(() => {
        if (routeCoordinates?.length > 1 || latestFocus.current?.length > 1) return;
        if (position) map.setView(position, Math.max(map.getZoom(), 14));
    }, [map, position, routeCoordinates, focusKey]);

    return null;
}

function MapLocate({ position, tick }) {
    const map = useMap();
    const latestPosition = useRef(position);
    latestPosition.current = position;

    useEffect(() => {
        if (tick > 0 && latestPosition.current) {
            map.setView(latestPosition.current, Math.max(map.getZoom(), 16));
        }
    }, [map, tick]);

    return null;
}

const FOOTPRINT_SIZE_PX = [12, 27];
const FOOTPRINT_SPACING_PX = 30;
const FOOTPRINT_STRIDE_OFFSET_PX = 5;

function footprintIcon(bearing, isLeft, color) {
    return L.divIcon({
        className: "footprint-icon-wrap",
        html: `<span class="footprint" style="transform:rotate(${bearing.toFixed(1)}deg)">`
            + `<svg viewBox="0 0 14 32" width="${FOOTPRINT_SIZE_PX[0]}" height="${FOOTPRINT_SIZE_PX[1]}"`
            + ` aria-hidden="true"${isLeft ? ' style="transform:scaleX(-1)"' : ""}>`
            + `<path fill="${color}" d="M7 0C3.2 0 1 3.6 1 8c0 3.4 1 6 2 8.4.6 1.6 1 3 1 4.6h6c0-1.6.4-3 1-4.6 1-2.4 2-5 2-8.4C13 3.6 10.8 0 7 0z"/>`
            + `<path fill="${color}" d="M4 24h6c.8 0 1.2 1 1 2.4C10.7 29.6 9.2 32 7 32s-3.7-2.4-4-5.6C2.8 25 3.2 24 4 24z"/>`
            + "</svg></span>",
        iconSize: FOOTPRINT_SIZE_PX,
        iconAnchor: [FOOTPRINT_SIZE_PX[0] / 2, FOOTPRINT_SIZE_PX[1] / 2],
    });
}

// Places alternating left/right footprints along a path, pointing the way it runs.
function footprintsAlong(path, metersPerPixel, bounds, color) {
    const spacing = FOOTPRINT_SPACING_PX * metersPerPixel;
    const offset = FOOTPRINT_STRIDE_OFFSET_PX * metersPerPixel;
    const prints = [];
    let untilNext = spacing / 2;

    for (let index = 0; index < path.length - 1; index += 1) {
        const [lat1, lon1] = path[index];
        const [lat2, lon2] = path[index + 1];
        const length = distanceBetween([lat1, lon1], [lat2, lon2]);
        if (length === 0) continue;

        const lonScale = Math.cos(((lat1 + lat2) / 2) * Math.PI / 180);
        const bearing = (Math.atan2((lon2 - lon1) * lonScale, lat2 - lat1) * 180 / Math.PI + 360) % 360;
        const sideRadians = (bearing + 90) * Math.PI / 180;

        let travelled = untilNext;
        while (travelled <= length) {
            const fraction = travelled / length;
            const isLeft = prints.length % 2 === 0;
            const side = isLeft ? -1 : 1;
            const latitude = lat1 + (lat2 - lat1) * fraction
                + (Math.cos(sideRadians) * offset * side) / 111320;
            const longitude = lon1 + (lon2 - lon1) * fraction
                + (Math.sin(sideRadians) * offset * side) / (111320 * Math.max(lonScale, 0.01));
            if (bounds.contains([latitude, longitude])) {
                prints.push({ position: [latitude, longitude], bearing, isLeft, color });
            } else {
                prints.push(null);
            }
            travelled += spacing;
        }
        untilNext = travelled - length;
    }
    return prints.filter(Boolean);
}

function FootprintTrail({ routeCoordinates, locations, visited, activeIndex, playerPosition }) {
    const map = useMap();
    const [view, setView] = useState(() => ({ zoom: map.getZoom(), bounds: map.getBounds().pad(0.3) }));

    useMapEvents({
        zoomend: () => setView({ zoom: map.getZoom(), bounds: map.getBounds().pad(0.3) }),
        moveend: () => setView({ zoom: map.getZoom(), bounds: map.getBounds().pad(0.3) }),
    });

    const segmentPrints = useMemo(() => {
        if (!routeCoordinates || routeCoordinates.length < 2) return [];
        const center = view.bounds.getCenter();
        const metersPerPixel = 156543.03392 * Math.cos(center.lat * Math.PI / 180) / 2 ** view.zoom;

        const stopPoints = [routeCoordinates[0]];
        locations.forEach((loc, idx) => {
            const pt = visited.includes(idx) ? [loc.latitude, loc.longitude] : offsetSearchZone(loc, idx);
            stopPoints.push(pt);
        });
        stopPoints.push(routeCoordinates[routeCoordinates.length - 1]);

        let currentIndex = 0;
        const segments = [];

        for (let i = 0; i < stopPoints.length - 1; i++) {
            const startPt = stopPoints[i];
            const endPt = stopPoints[i + 1];

            let bestStartIdx = currentIndex;
            let bestStartDist = Number.POSITIVE_INFINITY;
            for (let k = currentIndex; k < routeCoordinates.length; k++) {
                const d = distanceBetween(routeCoordinates[k], startPt);
                if (d < bestStartDist) {
                    bestStartDist = d;
                    bestStartIdx = k;
                }
                if (k > currentIndex + 50 && d > bestStartDist * 2) break;
            }

            let bestEndIdx = bestStartIdx + 1;
            let bestEndDist = Number.POSITIVE_INFINITY;
            for (let k = bestStartIdx; k < routeCoordinates.length; k++) {
                const d = distanceBetween(routeCoordinates[k], endPt);
                if (d < bestEndDist) {
                    bestEndDist = d;
                    bestEndIdx = k;
                }
            }

            if (bestEndIdx <= bestStartIdx) {
                bestEndIdx = Math.min(routeCoordinates.length - 1, bestStartIdx + 1);
            }

            const subPath = routeCoordinates.slice(bestStartIdx, bestEndIdx + 1);
            currentIndex = bestEndIdx;

            if (subPath.length >= 2) {
                const isCompleted = i < visited.length || visited.includes(i);
                // Upcoming route segments: Deep Navy (#004777)
                // Completed segments: Vibrant Red-Orange (#FF2E00)
                const color = isCompleted ? "#FF2E00" : "#004777";
                segments.push({ subPath, color });
            }
        }

        if (segments.length === 0) {
            return footprintsAlong(routeCoordinates, metersPerPixel, view.bounds, "#004777");
        }

        let allPrints = [];
        segments.forEach(({ subPath, color }) => {
            const prints = footprintsAlong(subPath, metersPerPixel, view.bounds, color);
            allPrints.push(...prints);
        });

        return allPrints;
    }, [routeCoordinates, locations, visited, activeIndex, view]);

    return segmentPrints.map(({ position, bearing, isLeft, color }, index) => (
        <Marker
            key={`${index}-${position[0]}-${position[1]}`}
            position={position}
            icon={footprintIcon(bearing, isLeft, color)}
            interactive={false}
            keyboard={false}
        />
    ));
}

function MapRouteBounds({ routeCoordinates }) {
    const map = useMap();

    useEffect(() => {
        if (routeCoordinates?.length > 1) {
            map.fitBounds(routeCoordinates, { padding: [36, 36] });
        }
    }, [map, routeCoordinates]);

    return null;
}

function stopMarkerIcon(number, status) {
    const paddedNum = String(Math.max(1, Math.min(10, number))).padStart(2, "0");
    const prefix = status === "found" ? "Found" : status === "near" || status === "active" ? "Current" : "Upcoming";
    const assetName = `${prefix}-${paddedNum}`;

    const size = [36, 44];
    return L.divIcon({
        className: "custom-stop-icon-wrap",
        html: `<div class="stop-pin stop-pin--${status}" style="width:${size[0]}px;height:${size[1]}px;display:grid;place-items:center;position:relative;">`
            + `<img src="${getMarkerUrl(assetName)}" alt="Stop ${number}" width="${size[0]}" height="${size[1]}" style="display:block;object-fit:contain;filter:drop-shadow(0 3px 6px rgba(20,22,26,0.35));" onerror="this.onerror=null;this.src='${getMarkerUrl(prefix)}';"/>`
            + `</div>`,
        iconSize: size,
        iconAnchor: [size[0] / 2, size[1]],
    });
}

function destinationIcon() {
    // Crisp Vibrant Red-Orange (#FF2E00) target/flag pin with a white border
    const size = [36, 44];
    return L.divIcon({
        className: "destination-icon-wrap",
        html: `<div class="destination-pin" style="display:flex;align-items:center;justify-content:center;width:34px;height:34px;border:3px solid #FFFFFF;border-radius:50% 50% 50% 5px;transform:rotate(-45deg);background:#FF2E00;box-shadow:0 2px 8px rgba(20,22,26,0.44);">`
            + `<span style="display:inline-block;transform:rotate(45deg);color:#FFFFFF;font:700 12px var(--mono);">★</span>`
            + `</div>`,
        iconSize: size,
        iconAnchor: [18, 40],
    });
}

function playerPersonIcon() {
    // Clean Person / walker silhouette SVG (L.divIcon inside a Deep Navy #004777 circle with a crisp white outline)
    const size = [32, 32];
    return L.divIcon({
        className: "player-person-icon-wrap",
        html: `<div class="player-person player-pulse" style="width:${size[0]}px;height:${size[1]}px;display:grid;place-items:center;background:#004777;border:3px solid #FFFFFF;border-radius:50%;box-shadow:0 3px 8px rgba(20,22,26,0.35);">`
            + `<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#FFFFFF" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">`
            + `<circle cx="12" cy="5" r="3" fill="#FFFFFF"/>`
            + `<path d="M12 8v8m-4-3l4 3 4-3m-8 3l-2 5m10-5l2 5"/>`
            + `</svg></div>`,
        iconSize: size,
        iconAnchor: [size[0] / 2, size[1] / 2],
    });
}

function searchZoneIcon(number, active) {
    return L.divIcon({
        className: "search-zone-marker",
        html: `<span class="search-zone-pin${active ? " search-zone-pin--active" : ""}">${number}</span>`,
        iconSize: [28, 28],
        iconAnchor: [14, 14],
    });
}

async function findWalkingRoute(origin, destination) {
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), API_TIMEOUT_MS);
    const coordinates = `${origin[1]},${origin[0]};${destination[1]},${destination[0]}`;

    try {
        const response = await fetch(
            `${WALKING_ROUTE_URL}/${coordinates}?overview=full&geometries=geojson&steps=false`,
            { signal: controller.signal }
        );
        if (!response.ok) throw new Error(`Walking route request failed (${response.status}).`);

        const result = await response.json();
        const route = result.routes?.[0];
        if (result.code !== "Ok" || !Array.isArray(route?.geometry?.coordinates)) {
            throw new Error("No walking route was found between those addresses.");
        }

        return {
            coordinates: route.geometry.coordinates.map(([longitude, latitude]) => [
                latitude,
                longitude,
            ]),
            distance: route.distance,
        };
    } catch (error) {
        if (error.name === "AbortError") {
            throw new Error("The walking route service took too long to respond.");
        }
        throw error;
    } finally {
        clearTimeout(timeoutId);
    }
}

function thinRouteCoordinates(coordinates, maxPoints = 250) {
    if (coordinates.length <= maxPoints) return coordinates;
    return Array.from({ length: maxPoints }, (_, index) =>
        coordinates[Math.round(index * (coordinates.length - 1) / (maxPoints - 1))]
    );
}

function formatDistance(meters, unit) {
    if (unit === "imperial") {
        const feet = meters * 3.28084;
        if (feet < 1056) return `${Math.max(1, Math.round(feet))} ft`;
        return `${(meters / 1609.344).toFixed(1)} mi`;
    }
    if (meters < 1000) return `${Math.max(1, Math.round(meters))} m`;
    return `${(meters / 1000).toFixed(1)} km`;
}

function offsetSearchZone(location, index) {
    const angle = (index * 137.508 + 32) * (Math.PI / 180);
    const eastMeters = Math.cos(angle) * 45;
    const northMeters = Math.sin(angle) * 45;
    const latitude = location.latitude + northMeters / 111320;
    const longitude = location.longitude
        + eastMeters / (111320 * Math.cos(location.latitude * Math.PI / 180));
    return [latitude, longitude];
}

function App() {
    const [phase, setPhase] = useState("setup");
    const [address, setAddress] = useState(DEFAULT_ORIGIN_ADDRESS);
    const [destinationAddress, setDestinationAddress] = useState("");
    const [startPosition, setStartPosition] = useState(DEFAULT_CENTER);
    const [destinationPosition, setDestinationPosition] = useState(null);
    const [routeCoordinates, setRouteCoordinates] = useState(null);
    const [playerPosition, setPlayerPosition] = useState(null);
    const [hasLiveFix, setHasLiveFix] = useState(false);
    const [locateTick, setLocateTick] = useState(0);
    const [gameType, setGameType] = useState(DEFAULT_THEME);
    const [themeChoice, setThemeChoice] = useState(CUSTOM_THEME);
    const [customTheme, setCustomTheme] = useState(DEFAULT_THEME);
    const [distance, setDistance] = useState(1);
    const [stopCount, setStopCount] = useState(4);
    const [locations, setLocations] = useState([]);
    const [activeIndex, setActiveIndex] = useState(0);
    const [visited, setVisited] = useState([]);
    const [score, setScore] = useState(0);
    const [savedClueLevel, setSavedClueLevel] = useState(1);
    const [huntId, setHuntId] = useState(null);
    const [busy, setBusy] = useState(false);
    const [restoring, setRestoring] = useState(() => readActiveHuntId() !== null);
    const [notice, setNotice] = useState("");
    const [showHowToPlay, setShowHowToPlay] = useState(false);
    const [unit, setUnit] = useState("imperial");
    const destinationPreviewRequest = useRef(0);

    const activeLocation = locations[activeIndex];
    const center = playerPosition || startPosition || DEFAULT_CENTER;
    const activeDistance = activeLocation && playerPosition
        ? distanceBetween(playerPosition, [
            activeLocation.latitude,
            activeLocation.longitude,
        ])
        : Number.POSITIVE_INFINITY;
    const isNear = activeDistance <= ARRIVAL_RADIUS_METERS;
    const isInGpsFallback = activeDistance <= GPS_FALLBACK_RADIUS_METERS && !isNear;
    const nearbyClues = activeDistance <= 120
        ? 3
        : activeDistance <= 400
            ? 2
            : activeDistance <= 1200
                ? 1
                : 0;
    const unlockedClues = Math.max(1, nearbyClues, savedClueLevel);
    const isComplete = phase === "hunt" && visited.length === locations.length;

    const saveProgress = async (id, changes) => {
        try {
            await apiRequest(`/hunts/${id}/progress`, {
                method: "PATCH",
                body: JSON.stringify(changes),
            });
        } catch {
            setNotice("Progress could not be saved. It may not survive a refresh.");
        }
    };

    useEffect(() => {
        const storedId = readActiveHuntId();
        if (storedId === null) return undefined;

        let cancelled = false;
        const restoreHunt = async () => {
            try {
                const payload = await apiRequest(`/hunts/${encodeURIComponent(storedId)}/progress`);
                if (cancelled) return;

                const { hunt, progress } = payload;
                const stops = normalizeLocations(payload.stops);
                if (progress.is_complete === true || !stops.length) {
                    clearActiveHuntId();
                    return;
                }

                const completedIds = new Set(progress.completed_stop_ids);
                const restoredVisited = stops
                    .map((stop, index) => (completedIds.has(stop.id) ? index : -1))
                    .filter((index) => index >= 0);
                if (restoredVisited.length === stops.length) {
                    clearActiveHuntId();
                    return;
                }
                const restoredStart = [Number(hunt.start_latitude), Number(hunt.start_longitude)];
                const hasStart = restoredStart.every(Number.isFinite);

                setHuntId(hunt.id);
                setLocations(stops);
                setVisited(restoredVisited);
                setActiveIndex(Math.min(Math.max(progress.current_stop_index, 0), stops.length - 1));
                setScore(progress.score);
                setSavedClueLevel(Math.max(1, progress.unlocked_clue_level || 1));
                setGameType(hunt.game_type);
                setDistance(Number(hunt.distance) || 1);
                setStopCount(Number(hunt.num_sites) || stops.length);
                if (hasStart) setStartPosition(restoredStart);
                setHasLiveFix(false);
                setPhase("hunt");
            } catch (error) {
                if (cancelled) return;
                if (/not found|\(404\)/i.test(error.message)) {
                    clearActiveHuntId();
                } else {
                    setNotice("Could not restore your hunt. Refresh to try again.");
                }
            } finally {
                if (!cancelled) setRestoring(false);
            }
        };
        void restoreHunt();

        return () => {
            cancelled = true;
        };
    }, []);

    useEffect(() => {
        if (phase !== "hunt" || huntId == null || !hasLiveFix || nearbyClues <= savedClueLevel) return;
        setSavedClueLevel(nearbyClues);
        void saveProgress(huntId, { unlocked_clue_level: nearbyClues });
    }, [phase, huntId, hasLiveFix, nearbyClues, savedClueLevel]);

    useEffect(() => {
        if (phase !== "hunt" || !navigator.geolocation) return undefined;

        let watchId;
        let fellBack = false;
        const startWatch = (highAccuracy) => {
            if (watchId != null) navigator.geolocation.clearWatch(watchId);
            watchId = navigator.geolocation.watchPosition(
                ({ coords }) => {
                    setPlayerPosition([coords.latitude, coords.longitude]);
                    setHasLiveFix(true);
                },
                (error) => {
                    if (!fellBack && error.code === 3) {
                        fellBack = true;
                        startWatch(false);
                        return;
                    }
                    setNotice(`Location unavailable: ${error.message}`);
                },
                { enableHighAccuracy: highAccuracy, maximumAge: 30000, timeout: 10000 }
            );
        };
        startWatch(true);

        return () => navigator.geolocation.clearWatch(watchId);
    }, [phase]);

    useEffect(() => {
        if (!showHowToPlay) return undefined;

        const closeOnEscape = (event) => {
            if (event.key === "Escape") setShowHowToPlay(false);
        };
        window.addEventListener("keydown", closeOnEscape);
        return () => window.removeEventListener("keydown", closeOnEscape);
    }, [showHowToPlay]);

    const locateMe = () => {
        setNotice("");
        if (!navigator.geolocation) {
            setNotice("This browser does not support location services.");
            return;
        }

        // The hunt's location watch already has a fix, so no new lookup is needed.
        if (phase === "hunt" && hasLiveFix && playerPosition) {
            setLocateTick((tick) => tick + 1);
            return;
        }

        let fellBack = false;
        const requestLocation = (highAccuracy) => {
            navigator.geolocation.getCurrentPosition(
                ({ coords }) => {
                    const position = [coords.latitude, coords.longitude];
                    setPlayerPosition(position);
                    setHasLiveFix(true);
                    setLocateTick((tick) => tick + 1);
                    if (phase !== "hunt") {
                        setStartPosition(position);
                        setAddress("Current location");
                    }
                },
                (error) => {
                    if (!fellBack && error.code === 3) {
                        fellBack = true;
                        requestLocation(false);
                        return;
                    }
                    setNotice(`Could not get your location: ${error.message}`);
                },
                highAccuracy
                    ? { enableHighAccuracy: true, maximumAge: 30000, timeout: 8000 }
                    : { enableHighAccuracy: false, maximumAge: 300000, timeout: 25000 }
            );
        };
        requestLocation(true);
    };

    const resolveAddress = async () => {
        const query = address.trim();
        if (!query) {
            throw new Error("Enter a starting address or use your current location.");
        }
        if (startPosition && (query === "Current location" || query === DEFAULT_ORIGIN_ADDRESS)) {
            return startPosition;
        }
        if (query === "Current location") {
            if (startPosition) return startPosition;
            throw new Error("Enter an address or use your current location.");
        }

        const result = await apiRequest(`/geocode?q=${encodeURIComponent(query)}`);
        return [Number(result.latitude), Number(result.longitude)];
    };

    const resolveGeocodedAddress = async (value, label) => {
        const query = value.trim();
        if (!query) throw new Error(`Enter a ${label} address.`);
        const result = await apiRequest(`/geocode?q=${encodeURIComponent(query)}`);
        const position = [Number(result.latitude), Number(result.longitude)];
        if (!position.every(Number.isFinite)) {
            throw new Error(`The ${label} address could not be located.`);
        }
        return position;
    };

    const previewDestination = async (value) => {
        const requestId = ++destinationPreviewRequest.current;
        const query = value.trim();
        if (!query) return;

        setNotice("");
        try {
            const [origin, destination] = await Promise.all([
                resolveAddress(),
                resolveGeocodedAddress(query, "destination"),
            ]);
            if (requestId !== destinationPreviewRequest.current) return;
            const route = await findWalkingRoute(origin, destination);
            if (requestId !== destinationPreviewRequest.current) return;
            setStartPosition(origin);
            setDestinationPosition(destination);
            setRouteCoordinates(route.coordinates);
        } catch (error) {
            if (requestId !== destinationPreviewRequest.current) return;
            setDestinationPosition(null);
            setRouteCoordinates(null);
            setNotice(error.error || error.message || "Unable to preview this destination.");
        }
    };

    const startHunt = async (event) => {
        event.preventDefault();
        destinationPreviewRequest.current += 1;
        clearActiveHuntId();
        setBusy(true);
        setNotice("");

        try {
            const selectedTheme = themeChoice === CUSTOM_THEME
                ? customTheme.trim()
                : themeChoice;
            if (!selectedTheme) {
                throw new Error("Enter a theme for your hunt.");
            }

            const position = await resolveAddress();
            setStartPosition(position);
            setPlayerPosition(position);
            setHasLiveFix(false);
            const destination = destinationAddress.trim()
                ? await resolveGeocodedAddress(destinationAddress, "destination")
                : null;
            const route = destination
                ? await findWalkingRoute(position, destination)
                : null;
            setDestinationPosition(destination);
            setRouteCoordinates(route?.coordinates || null);

            const hunt = await apiRequest("/hunts", {
                method: "POST",
                body: JSON.stringify({
                    start_latitude: String(position[0]),
                    start_longitude: String(position[1]),
                    distance: String(distance),
                    num_sites: String(stopCount),
                    game_type: selectedTheme,
                }),
            });
            if (!hunt?.id) throw new Error("The server did not return a hunt ID.");

            setHuntId(hunt.id);
            try {
                await apiRequest(`/hunts/${hunt.id}/generate_locations`, {
                    method: "POST",
                    timeoutMs: GENERATE_TIMEOUT_MS,
                    ...(route
                        ? {
                            body: JSON.stringify({
                                route_coordinates: thinRouteCoordinates(route.coordinates),
                            }),
                        }
                        : {}),
                });
            } catch (error) {
                setHuntId(null);
                apiRequest(`/hunts/${hunt.id}`, { method: "DELETE" }).catch(() => {});
                throw error;
            }
            const result = await apiRequest(`/hunts/${hunt.id}/locations`);
            const stops = normalizeLocations(result);
            if (!stops.length) {
                throw new Error("No valid stops were returned for this hunt.");
            }

            setLocations(stops);
            setGameType(selectedTheme);
            setActiveIndex(0);
            setVisited([]);
            setScore(0);
            setSavedClueLevel(1);
            setRouteCoordinates(route?.coordinates || null);
            setDestinationPosition(destination);
            setPhase("hunt");
            saveActiveHuntId(hunt.id);
        } catch (error) {
            setNotice(error.error || error.message || "Unable to start a hunt right now.");
        } finally {
            setBusy(false);
        }
    };

    const completeStop = (allowGpsFallback = false) => {
        if (!activeLocation || (!isNear && !allowGpsFallback)) return;
        if (visited.includes(activeIndex)) return;

        const nextVisited = [...visited, activeIndex];
        const nextScore = nextVisited.length * 100;
        const finished = nextVisited.length === locations.length;
        setVisited(nextVisited);
        setScore(nextScore);
        setSavedClueLevel(1);
        if (activeIndex < locations.length - 1) {
            setActiveIndex(activeIndex + 1);
        }

        if (finished) clearActiveHuntId();
        if (huntId != null) {
            void saveProgress(huntId, {
                discovered_stop_id: activeLocation.id,
                score: nextScore,
                unlocked_clue_level: 1,
                ...(finished ? { is_complete: true } : {}),
            });
        }
    };

    const confirmGpsStop = () => {
        if (!activeLocation || !isInGpsFallback) return;
        completeStop(true);
    };

    const resetHunt = () => {
        destinationPreviewRequest.current += 1;
        setPhase("setup");
        setLocations([]);
        clearActiveHuntId();
        setVisited([]);
        setScore(0);
        setSavedClueLevel(1);
        setActiveIndex(0);
        setHuntId(null);
        setRouteCoordinates(null);
        setDestinationPosition(null);
        setNotice("");
    };

    // Frame the player and the current stop so the map stays close to the action.
    const focusPoints = phase === "hunt" && activeLocation && (playerPosition || startPosition)
        ? [playerPosition || startPosition, offsetSearchZone(activeLocation, activeIndex)]
        : null;
    const focusKey = phase === "hunt" ? `${huntId}-${activeIndex}` : "setup";

    const markers = useMemo(() => locations.map((location, index) => {
        const meters = playerPosition
            ? distanceBetween(playerPosition, [location.latitude, location.longitude])
            : Number.POSITIVE_INFINITY;
        const status = visited.includes(index)
            ? "found"
            : index === activeIndex
                ? meters <= 120
                    ? "near"
                    : "active"
                : "waiting";
        return { location, index, status };
    }), [activeIndex, locations, playerPosition, visited]);

    return (
        <main className="app-shell">
            <header className="topbar">
                <a className="wordmark" href="/" aria-label="Games Afoot home">
                    <img src="/gamesafoot-logo.png" alt="Games Afoot" style={{ width: "230px" }} />
                </a>
            </header>

            <section className="workspace">
                <aside className="side-panel">
                    {phase === "setup" ? (
                        <div className="setup-content">
                            <div className="game-controls-header" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "20px" }}>
                                <button
                                    className="unit-toggle"
                                    type="button"
                                    aria-label={`Switch to ${unit === "imperial" ? "metric" : "imperial"} units`}
                                    onClick={() => setUnit((current) => current === "imperial" ? "metric" : "imperial")}
                                >
                                    <span className={unit === "imperial" ? "active" : ""}>MI</span>
                                    <i aria-hidden="true">/</i>
                                    <span className={unit === "metric" ? "active" : ""}>KM</span>
                                </button>
                                <button
                                    className="about-link"
                                    type="button"
                                    onClick={() => setShowHowToPlay(true)}
                                >
                                    HOW TO PLAY <span aria-hidden="true">↗</span>
                                </button>
                            </div>
                            <form className="setup-form" onSubmit={startHunt}>
                                <label className="field-label" htmlFor="start-point">START ADDRESS</label>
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
                                        required
                                    />
                                </div>
                                <button className="gps-link" type="button" onClick={locateMe}>
                                    <img src="/gamesafoot-icon.png" alt="" /> Use my current location
                                </button>

                                <label className="field-label destination-label" htmlFor="destination-point">
                                    DESTINATION <span>OPTIONAL</span>
                                </label>
                                <div className="location-field">
                                    <span className="field-icon" aria-hidden="true">●</span>
                                    <input
                                        id="destination-point"
                                        value={destinationAddress}
                                        onChange={(event) => {
                                            destinationPreviewRequest.current += 1;
                                            setDestinationAddress(event.target.value);
                                            setDestinationPosition(null);
                                            setRouteCoordinates(null);
                                            setNotice("");
                                        }}
                                        onBlur={(event) => {
                                            if (event.relatedTarget?.type !== "submit") {
                                                void previewDestination(event.currentTarget.value);
                                            }
                                        }}
                                        placeholder="Address or place name"
                                        autoComplete="street-address"
                                    />
                                </div>

                                <label className="field-label theme-label" htmlFor="theme">THEME</label>
                                <select
                                    id="theme"
                                    value={themeChoice}
                                    onChange={(event) => setThemeChoice(event.target.value)}
                                >
                                    <option>Hidden history</option>
                                    <option>Architecture &amp; design</option>
                                    <option>Art & culture</option>
                                    <option>Green spaces</option>
                                    <option>Local favorites</option>
                                    <option value={CUSTOM_THEME}>Custom theme</option>
                                </select>
                                {themeChoice === CUSTOM_THEME && (
                                    <div className="custom-theme-field">
                                        <label className="field-label" htmlFor="custom-theme">CUSTOM THEME</label>
                                        <input
                                            id="custom-theme"
                                            type="text"
                                            maxLength={80}
                                            value={customTheme}
                                            onChange={(event) => setCustomTheme(event.target.value)}
                                            placeholder="Enter a theme"
                                            required
                                        />
                                    </div>
                                )}

                                <div className="range-row">
                                    <label className="field-label" htmlFor="distance">WALKING DISTANCE</label>
                                    <output htmlFor="distance">
                                        {unit === "imperial" ? distance : (distance * 1.609344).toFixed(1)}
                                        <small>{unit === "imperial" ? "mi" : "km"}</small>
                                    </output>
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
                                <div className="range-ends">
                                    <span>{unit === "imperial" ? "1 mile" : "1.6 km"}</span>
                                    <span>{unit === "imperial" ? "8 miles" : "12.9 km"}</span>
                                </div>

                                <div className="range-row stop-row">
                                    <label className="field-label" htmlFor="stops">STOPS</label>
                                    <select id="stops" value={stopCount} onChange={(event) => setStopCount(event.target.value)}>
                                        {[3, 4, 5, 6].map((count) => (
                                            <option key={count} value={count}>{count} stops</option>
                                        ))}
                                    </select>
                                </div>

                                {notice && <p className="notice" role="alert">{notice}</p>}
                                <button className="primary-button" type="submit" disabled={busy || restoring}>
                                    {restoring ? "Restoring hunt…" : busy ? "Creating hunt…" : "Start Hunt"} <span aria-hidden="true">→</span>
                                </button>
                            </form>
                        </div>
                    ) : (
                        <div className="hunt-content">
                            <div className="game-controls-header" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "20px" }}>
                                <button
                                    className="unit-toggle"
                                    type="button"
                                    aria-label={`Switch to ${unit === "imperial" ? "metric" : "imperial"} units`}
                                    onClick={() => setUnit((current) => current === "imperial" ? "metric" : "imperial")}
                                >
                                    <span className={unit === "imperial" ? "active" : ""}>MI</span>
                                    <i aria-hidden="true">/</i>
                                    <span className={unit === "metric" ? "active" : ""}>KM</span>
                                </button>
                                <button
                                    className="about-link"
                                    type="button"
                                    onClick={() => setShowHowToPlay(true)}
                                >
                                    HOW TO PLAY <span aria-hidden="true">↗</span>
                                </button>
                            </div>
                            <p className="eyebrow">HUNT {huntId}</p>
                            {isComplete ? (
                                <>
                                    <h1>Hunt complete</h1>
                                    <div className="score-card">
                                        <span>SCORE</span>
                                        <strong>{score}</strong>
                                        <small>{visited.length} stops found</small>
                                    </div>
                                    <button className="primary-button" type="button" onClick={resetHunt}>
                                        New Hunt <span aria-hidden="true">→</span>
                                    </button>
                                </>
                            ) : activeLocation && (
                                <>
                                    <div className="hunt-summary">
                                        <span className="summary-tag">{gameType}</span>
                                        <span className="summary-tag">
                                            {unit === "imperial" ? `${distance} MILE LOOP` : `${(distance * 1.609344).toFixed(1)} KM LOOP`}
                                        </span>
                                    </div>
                                    <div
                                        className="step-progress"
                                        aria-label={`${visited.length + 1} of ${locations.length} stops`}
                                        style={{ "--steps": locations.length }}
                                    >
                                        {locations.map((location, index) => (
                                            <span
                                                key={location.id ?? index}
                                                className={visited.includes(index) ? "complete" : index === activeIndex ? "active" : ""}
                                            >
                                                {visited.includes(index) ? "✓" : index + 1}
                                            </span>
                                        ))}
                                    </div>
                                    <div className="progress-heading">
                                        <p className="eyebrow"><span>STOP {String(activeIndex + 1).padStart(2, "0")}</span> OF {String(locations.length).padStart(2, "0")}</p>
                                        <strong>{score}<small> PTS</small></strong>
                                    </div>
                                    <div className="progress-track" aria-label={`${visited.length} of ${locations.length} stops complete`}>
                                        <span style={{ width: `${(visited.length / locations.length) * 100}%` }} />
                                    </div>
                                    <h1 className="stop-title">
                                        {unlockedClues >= 3 ? activeLocation.name : "Next location"}
                                    </h1>
                                    <p className="distance-readout">
                                        <span className={`distance-dot ${isNear ? "distance-dot--near" : ""}`} />
                                        <strong className="distance-badge">
                                            {playerPosition ? `${formatDistance(activeDistance, unit)} from you` : "Waiting for your location"}
                                        </strong>
                                    </p>

                                    <section className="clue-card" aria-live="polite">
                                        <div className="card-kicker"><span>YOUR CLUES</span><span>{Math.min(unlockedClues, activeLocation.clues.length)} / {activeLocation.clues.length || 3} REVEALED</span></div>
                                        {Array.from({ length: 3 }, (_, index) => {
                                            const clue = activeLocation.clues[index];
                                            const isUnlocked = index < unlockedClues && Boolean(clue);
                                            const unlockDistances = [1200, 400, 120];
                                            return isUnlocked ? (
                                                <div className="revealed-clue" key={`${activeLocation.id}-${index}`}>
                                                    <span className="clue-number">{String(index + 1).padStart(2, "0")}</span>
                                                    <p><b>CLUE {index + 1}</b><br />{localizeClue(clue, unit)}</p>
                                                </div>
                                            ) : (
                                                <div className="locked-clue" key={`${activeLocation.id}-${index}`}>
                                                    <span className="clue-number">{String(index + 1).padStart(2, "0")}</span>
                                                    <p>
                                                        <b>CLUE {index + 1}</b><br />
                                                        Unlock within {formatDistance(unlockDistances[index], unit)}.
                                                    </p>
                                                    <span className="lock-symbol" aria-hidden="true">⌑</span>
                                                </div>
                                            );
                                        })}
                                        {unlockedClues > 0 && unlockedClues < activeLocation.clues.length && (
                                            <p className="next-clue-note">Get closer to uncover the next hint.</p>
                                        )}
                                    </section>

                                    <div className={`arrival-card ${isNear ? "arrival-card--ready" : ""}`}>
                                        <span className="arrival-symbol">{isNear ? "✳" : "↗"}</span>
                                        <p>{isNear ? "Within 50 feet." : "Approach the search zone."}<small>{isNear ? activeLocation.description : "The exact location appears when found."}</small></p>
                                    </div>
                                    <button className="primary-button" type="button" onClick={completeStop} disabled={!isNear}>
                                        {isNear
                                            ? "Mark this discovery"
                                            : unit === "imperial"
                                                ? "Get within 50 ft"
                                                : "Get within 15 m"} <span aria-hidden="true">→</span>
                                    </button>
                                    {isInGpsFallback && (
                                        <button className="gps-confirm-button" type="button" onClick={confirmGpsStop}>
                                            GPS drifting? Confirm I'm here
                                        </button>
                                    )}
                                </>
                            )}
                            {notice && <p className="notice" role="status">{notice}</p>}
                            <button className="quiet-button" type="button" onClick={resetHunt}>End Hunt</button>
                        </div>
                    )}
                </aside>

                <section className="map-panel" aria-label="Hunt map">
                    <MapContainer center={center} zoom={14} scrollWheelZoom>
                        <TileLayer
                            attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
                            url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
                        />
                        <MapRecenter
                            position={center}
                            routeCoordinates={routeCoordinates}
                            focusPoints={focusPoints}
                            focusKey={focusKey}
                        />
                        <MapLocate position={playerPosition} tick={locateTick} />
                        <MapRouteBounds routeCoordinates={routeCoordinates} />
                        {routeCoordinates && (
                            <FootprintTrail
                                routeCoordinates={routeCoordinates}
                                locations={locations}
                                visited={visited}
                                activeIndex={activeIndex}
                                playerPosition={playerPosition}
                            />
                        )}
                        {destinationPosition && (
                            <Marker position={destinationPosition} icon={destinationIcon()}>
                                <Tooltip>Destination</Tooltip>
                            </Marker>
                        )}
                        {playerPosition && (
                            <Marker position={playerPosition} icon={playerPersonIcon()}>
                                <Tooltip>You are here</Tooltip>
                            </Marker>
                        )}
                        {markers.map(({ location, index, status }) => {
                            if (visited.includes(index)) {
                                return (
                                    <Marker
                                        key={location.id ?? `${location.latitude}-${location.longitude}`}
                                        position={[location.latitude, location.longitude]}
                                        icon={lensPinIcon(index + 1, status)}
                                    >
                                        <Tooltip>{location.name}</Tooltip>
                                    </Marker>
                                );
                            }
                            const zoneCenter = offsetSearchZone(location, index);
                            return (
                                <Fragment key={`zone-${location.id ?? index}`}>
                                    <Circle
                                        center={zoneCenter}
                                        radius={120}
                                        pathOptions={{
                                            color: index === activeIndex ? "#2563FF" : "#14161A",
                                            weight: 2,
                                            fillColor: "#D3EBF0",
                                            fillOpacity: index === activeIndex ? 0.55 : 0.34,
                                            dashArray: index === activeIndex ? "8 7" : undefined,
                                        }}
                                    />
                                    <Marker
                                        position={zoneCenter}
                                        icon={lensPinIcon(index + 1, index === activeIndex ? "near" : status)}
                                    >
                                        <Tooltip direction="top">Search zone {index + 1}</Tooltip>
                                    </Marker>
                                </Fragment>
                            );
                        })}
                    </MapContainer>
                    <button className="locate-button" type="button" onClick={locateMe} aria-label="Locate me" title="Locate me">
                        <svg className="locate-pin" viewBox="0 0 24 32" aria-hidden="true">
                            <path
                                fill="#C23D20"
                                fillRule="evenodd"
                                d="M12 0C5.4 0 0 5.4 0 12c0 9 12 20 12 20s12-11 12-20C24 5.4 18.6 0 12 0zm0 17a5 5 0 1 1 0-10 5 5 0 0 1 0 10z"
                            />
                        </svg>
                    </button>
                    {phase === "hunt" && (
                        <div className="map-legend">
                            <span><i className="legend-dot legend-dot--active" /> SEARCH ZONE</span>
                            <span><i className="legend-dot legend-dot--found" /> FOUND</span>
                        </div>
                    )}
                </section>
            </section>

            {showHowToPlay && (
                <div
                    className="modal-backdrop"
                    onMouseDown={(event) => {
                        if (event.target === event.currentTarget) setShowHowToPlay(false);
                    }}
                >
                    <section
                        className="how-to-modal"
                        role="dialog"
                        aria-modal="true"
                        aria-labelledby="how-to-title"
                    >
                        <button
                            className="modal-close"
                            type="button"
                            aria-label="Close how to play"
                            onClick={() => setShowHowToPlay(false)}
                        >
                            ×
                        </button>
                        <h2 id="how-to-title">How to play</h2>
                        <ol>
                            <li>Enter a starting address or use your current location.</li>
                            <li>Optionally add a destination to play along a walking route.</li>
                            <li>Choose a theme, distance, and number of stops. Clues unlock as you approach.</li>
                            <li>Get within 50 feet to find a stop. If GPS drifts, confirm within 120 feet.</li>
                        </ol>
                    </section>
                </div>
            )}
        </main>
    );
}

export default App;
