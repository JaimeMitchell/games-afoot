import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
    MapContainer,
    Marker,
    Popup,
    TileLayer,
    Tooltip,
    useMap,
    useMapEvents,
} from "react-leaflet";
import L from "leaflet";
import { stopProximity } from "./proximity.mjs";
import { searchQuery } from "./placeSearch.mjs";
import AddressCombobox from "./AddressCombobox";

const API_BASE = (import.meta.env.VITE_API_URL || "/api").replace(/\/$/, "");
const GPS_OPTIONS = { enableHighAccuracy: true, maximumAge: 0, timeout: 10000 };
const API_TIMEOUT_MS = 15000;
const GENERATE_TIMEOUT_MS = 75000;
const WALKING_ROUTE_URL = "https://routing.openstreetmap.de/routed-foot/route/v1/driving";
const CUSTOM_THEME = "__custom__";
const DEFAULT_THEME = "Hidden History";
const ACTIVE_HUNT_KEY = "activeHuntId";
const ACTIVE_ROUTE_KEY = "activeHuntRoute";
const ACTIVE_TIMER_KEY = "activeHuntStartedAt";
function huntStartTime(id, fresh = false) {
    const now = Date.now();
    try {
        const saved = JSON.parse(localStorage.getItem(ACTIVE_TIMER_KEY));
        if (!fresh && saved?.id === String(id) && Number.isFinite(saved.at) && saved.at <= now) return saved.at;
        localStorage.setItem(ACTIVE_TIMER_KEY, JSON.stringify({id: String(id), at: now}));
    } catch { /* Timer still works without storage. */ }
    return now;
}

function bearingLabel([lat, lon], stop) {
    const radians = Math.PI / 180;
    const phi = lat * radians;
    const target = stop.latitude * radians;
    const delta = (stop.longitude - lon) * radians;
    const east = Math.sin(delta) * Math.cos(target);
    const north = Math.cos(phi) * Math.sin(target) - Math.sin(phi) * Math.cos(target) * Math.cos(delta);
    const index = Math.round(Math.atan2(east, north) * 4 / Math.PI);
    return ["north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"][(index + 8) % 8];
}

function readActiveHuntId() {
    try {
        return window.localStorage.getItem(ACTIVE_HUNT_KEY);
    } catch {
        return null;
    }
}

function readActiveRoute(huntId) {
    try {
        const route = JSON.parse(window.localStorage.getItem(ACTIVE_ROUTE_KEY));
        const validPoint = (point) => Array.isArray(point) && point.length === 2
            && point.every(Number.isFinite) && Math.abs(point[0]) <= 90 && Math.abs(point[1]) <= 180;
        if (route?.huntId === huntId && validPoint(route.destination)
            && (route.coordinates == null || (Array.isArray(route.coordinates) && route.coordinates.length > 1
            && route.coordinates.every(validPoint)))) return route;
    } catch {
        // A missing or unreadable route must not block restoring the stops.
    }
    return null;
}

function saveActiveHunt(huntId, coordinates, destination) {
    try {
        window.localStorage.setItem(ACTIVE_HUNT_KEY, String(huntId));
        if (coordinates || destination) {
            window.localStorage.setItem(ACTIVE_ROUTE_KEY, JSON.stringify({ huntId, coordinates, destination }));
        } else {
            window.localStorage.removeItem(ACTIVE_ROUTE_KEY);
        }
    } catch {
        // Storage can be unavailable (private mode); the hunt just won't survive a refresh.
    }
}

function clearActiveHuntId() {
    try {
        window.localStorage.removeItem(ACTIVE_HUNT_KEY);
        window.localStorage.removeItem(ACTIVE_TIMER_KEY);
        window.localStorage.removeItem(ACTIVE_ROUTE_KEY);
    } catch {
        // Nothing to clear if storage is unavailable.
    }
}

async function apiRequest(path, options = {}) {
    const controller = new AbortController();
    const { timeoutMs = API_TIMEOUT_MS, signal, ...fetchOptions } = options;
    const abort = () => controller.abort();
    if (signal?.aborted) abort();
    signal?.addEventListener("abort", abort, { once: true });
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

        if (response.status === 503 && body?.code === "walking_unavailable") {
            throw new Error("Walking routes are temporarily unavailable. Your settings are saved here. Please try again.");
        }
        if (response.status === 504 || response.status === 503) {
            throw new Error("The location service is busy. Your settings are still here. Please try again.");
        }
        if (response.status === 404 && options.method === "DELETE" && /^Hunt \d+ not found$/.test(body?.message)) return null;
        if (!response.ok) {
            const detail = body && typeof body === "object"
                ? body.error || body.message
                : typeof body === "string" && !/^\s*</.test(body)
                    ? body
                    : null;
            throw Object.assign(
                new Error(detail || `Request failed (${response.status})`),
                { status: response.status, coverageUnavailable: body?.status === "unavailable" }
            );
        }

        return body;
    } catch (error) {
        if (error.name === "AbortError") {
            throw new Error("The server took too long to respond. Please try again.");
        }
        throw error;
    } finally {
        clearTimeout(timeoutId);
        signal?.removeEventListener("abort", abort);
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

function StopStory({ location, found = false, onDismiss }) {
    // Legacy descriptions include raw citations and generated searches. Only
    // the separate, theme-checked field can become a link.
    const description = location.description.split(" · ").filter(part => !/^https?:\/\//i.test(part)).join(" · ").trim();
    const url = location.story_url;
    const host = url && new URL(url).hostname;
    const wiki = host === "en.wikipedia.org";
    const credit = wiki && description.match(/Adapted from Wikipedia contributors \(CC BY-SA 4\.0\)\.?$/)?.[0];
    const text = credit ? description.slice(0, -credit.length).trimEnd() : description;
    const link = { href: url, target: "_blank", rel: "noopener noreferrer" };
    return (
        <article className="stop-story">
            {url && <a className="story-link" {...link}
                aria-label={`Read the story of ${location.name} (opens in a new tab)`}>
                <img src={found ? "/brand/case/story.webp" : "/brand/case/file.webp"} alt="" width="56" height="56" />
            </a>}
            <div>
                <strong>{location.name}</strong>
                {text && <p>{text}</p>}
                {url && <a className="story-citation" {...link}>
                    {credit || (wiki ? "Read on Wikipedia" : `Read more at ${host}`)}
                </a>}
            </div>
            {onDismiss && <button type="button" aria-label="Dismiss stop details" onClick={onDismiss}>×</button>}
        </article>
    );
}

function RevealedClues({ location, unit }) {
    const clues = location.clues.filter(Boolean);
    if (!clues.length) return null;
    return (
        <section className="clue-card revealed-clues" aria-label={`Clues for ${location.name}`}>
            <strong>Clues for {location.name}</strong>
            <ol>{clues.map((clue, index) => <li key={index}>{localizeClue(clue, unit)}</li>)}</ol>
        </section>
    );
}

function RevealCard({ finalStop, onConfirm, onKeepLooking, onMapTap }) {
    const dialog = useRef(null);
    return (
        <>
            <button type="button" className="primary-button crack-case" aria-haspopup="dialog"
                onClick={() => dialog.current.showModal()}>
                <img src="/brand/case/cracked-lens.webp" alt="" width="64" height="64" />
                <img src="/brand/case/file.webp" alt="" width="56" height="56" />
                Crack the case
            </button>
            <dialog className="reveal-dialog" ref={dialog} aria-labelledby="reveal-title" aria-describedby="reveal-info"
                onClick={event => {
                    // A native modal receives taps on its backdrop instead of the map.
                    if (event.target !== event.currentTarget) return;
                    const { left, right, top, bottom } = event.currentTarget.getBoundingClientRect();
                    if (event.clientX < left || event.clientX > right || event.clientY < top || event.clientY > bottom) {
                        dialog.current.close();
                        onMapTap();
                    }
                }}>
                <h2 id="reveal-title">Reveal this stop and {finalStop ? "finish the hunt" : "move on"}?</h2>
                <p id="reveal-info">You’ll see the place’s details and skip this stop without earning points.</p>
                <button type="button" className="keep-looking" onClick={() => {
                    dialog.current.close();
                    onKeepLooking();
                }}>Keep Looking</button>
                <button type="button" className="primary-button" onClick={() => {
                    if (!dialog.current.open) return;
                    dialog.current.close();
                    onConfirm();
                }}>Reveal &amp; Move On</button>
            </dialog>
        </>
    );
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
        story_url: typeof row.story_url === "string" && /^https:\/\/(?:[a-z0-9-]+\.)+[a-z]{2,}(?:[/?#][^\s\\]*)?$/i.test(row.story_url)
            ? row.story_url : null,
        clues: Array.isArray(row.clues ?? row["location clues"])
            ? row.clues ?? row["location clues"]
            : [],
        final_nudge: typeof (row.final_nudge ?? row["final nudge"]) === "string" && (row.final_nudge ?? row["final nudge"]).trim()
            ? (row.final_nudge ?? row["final nudge"]).trim()
            : null,
    })).filter((location) =>
        Number.isFinite(location.latitude) && Number.isFinite(location.longitude)
    );
}

function MapRecenter({ position, routeCoordinates, focusPoints, focusKey }) {
    const map = useMap();
    const latestFocus = useRef(focusPoints);
    latestFocus.current = focusPoints;

    useEffect(() => {
        const observer = new ResizeObserver(() => map.invalidateSize());
        observer.observe(map.getContainer());
        return () => observer.disconnect();
    }, [map]);

    // Safari trackpads send gesture events instead of Leaflet's wheel/touch events.
    // Only handle pinches begun on the map. Keep browser zoom available elsewhere.
    useEffect(() => {
        const canvas = map.getContainer();
        let startZoom;
        let anchor;
        const start = event => {
            if (!window.matchMedia("(pointer: fine)").matches || event.target.closest?.(".leaflet-control")) return;
            event.preventDefault();
            startZoom = map.getZoom();
            anchor = Number.isFinite(event.clientX) && Number.isFinite(event.clientY)
                ? map.mouseEventToContainerPoint(event) : map.getSize().divideBy(2);
        };
        const change = event => {
            if (!anchor) return;
            event.preventDefault();
            if (!(event.scale > 0)) return;
            const zoom = Math.round(map.getScaleZoom(event.scale, startZoom));
            if (zoom !== map.getZoom()) map.setZoomAround(anchor, zoom, { animate: false });
        };
        const end = event => {
            if (anchor) event.preventDefault();
            anchor = null;
        };
        canvas.addEventListener("gesturestart", start, { passive: false });
        canvas.addEventListener("gesturechange", change, { passive: false });
        canvas.addEventListener("gestureend", end, { passive: false });
        return () => {
            canvas.removeEventListener("gesturestart", start);
            canvas.removeEventListener("gesturechange", change);
            canvas.removeEventListener("gestureend", end);
        };
    }, [map]);

    useEffect(() => {
        map.invalidateSize();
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

function MapTap({ handlers }) {
    useMapEvents(handlers);
    return null;
}

function MapLocate({ position, tick, onLocate }) {
    const map = useMap();
    const [container] = useState(() => L.DomUtil.create("div"));

    useEffect(() => {
        const control = L.control({ position: "bottomright" });
        control.onAdd = () => container;
        L.DomEvent.disableClickPropagation(container);
        L.DomEvent.disableScrollPropagation(container);
        control.addTo(map);
        // Bottom-corner controls are prepended: zoom stays above Locate me.
        map.zoomControl.setPosition("bottomright");
        return () => {
            control.remove();
            L.DomEvent.off(container);
        };
    }, [map, container]);
    const latestPosition = useRef(position);
    latestPosition.current = position;

    useEffect(() => {
        if (tick > 0 && latestPosition.current) {
            map.setView(latestPosition.current, Math.max(map.getZoom(), 16));
        }
    }, [map, tick]);

    return createPortal(
        <button className="locate-button" type="button" onClick={onLocate} aria-label="Locate me" title="Locate me">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                <circle cx="12" cy="12" r="7" />
                <circle cx="12" cy="12" r="2" fill="currentColor" />
                <path d="M12 1v4m0 14v4M1 12h4m14 0h4" />
            </svg>
        </button>,
        container
    );
}

const MOBILE_ICONS = "(max-width: 680px), (pointer: coarse)";
const mobileIcons = window.matchMedia(MOBILE_ICONS);
const MOBILE_STEP = { size: [18.2, 31.2], spacing: 30 };
const DESKTOP_STEP = { size: [18.2, 31.2], spacing: 34.5 };
const SCARLET = "#E62117";
const FOOTPRINT_STRIDE_OFFSET_PX = 5;

function mapIcon(asset, iconSize, iconAnchor, className = "") {
    const root = "/GamesAfoot-Map-Markers";
    return L.divIcon({
        className: `map-art ${className}`,
        html: `<picture>`
            + `<source media="${MOBILE_ICONS}" srcset="${root}/Mobile/${asset}.png">`
            + `<img src="${root}/Desktop/${asset}.png" alt=""></picture>`,
        iconSize,
        iconAnchor,
    });
}

// React Leaflet replaces the picture whenever the icon reference changes.
const playerIcon = mapIcon("Player", [52.8, 63.6], [27.6, 24], "player-icon");
const stopIcons = new Map();

function stopIcon(state, number) {
    const asset = number ? `${state}-${String(number).padStart(2, "0")}` : state;
    if (!stopIcons.has(asset)) {
        const [width, height] = state === "Current" ? [50, 67] : [38, 51];
        stopIcons.set(asset, mapIcon(asset, [width, height], [width / 2, height], state === "Current" ? "current-pin" : ""));
    }
    return stopIcons.get(asset);
}

function Footprint({ position, bearing, isLeft, completed, size }) {
    const marker = useRef(null);
    const icon = useMemo(() => mapIcon(
        isLeft ? "Sole-L" : "Sole-R",
        size,
        size.map(value => value / 2),
        completed ? "footprint passed" : "footprint"
    ), [isLeft, completed, size]);

    // GPS updates can change the heading without changing the shoe image.
    useEffect(() => {
        const layer = marker.current;
        function rotate() {
            const picture = layer.getElement()?.querySelector("picture");
            if (picture) picture.style.transform = `rotate(${bearing.toFixed(1)}deg)`;
        }
        rotate();
        layer.on("add", rotate);
        return () => layer.off("add", rotate);
    }, [bearing, icon]);

    return (
        <Marker ref={marker} position={position} icon={icon} zIndexOffset={-1000}
            interactive={false} keyboard={false} />
    );
}

// Places alternating left/right footprints along a path, pointing the way it runs.
function footprintsAlong(path, metersPerPixel, bounds, completed, step, prints) {
    const spacing = step.spacing * metersPerPixel;
    const offset = (step.strideOffset ?? FOOTPRINT_STRIDE_OFFSET_PX) * metersPerPixel;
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
                prints.push({ stride: prints.length, position: [latitude, longitude], bearing, isLeft, completed });
            } else {
                prints.push(null);
            }
            travelled += spacing;
        }
        untilNext = travelled - length;
    }
}

// Offset only the displayed line, in screen pixels, to separate opposing directions.
function offsetDisplayPath(map, path, zoom, pixels = 6, otherPaths = []) {
    const points = path.map(point => map.project(point, zoom));
    const normal = (a, b) => {
        const dx = b.x - a.x, dy = b.y - a.y;
        const length = Math.hypot(dx, dy);
        return length ? L.point(-dy / length, dx / length) : L.point(0, 0);
    };
    const others = otherPaths.map(route => route.map(point => map.project(point, zoom)));
    const near = (p, a, b) => {
        const dx = b.x - a.x, dy = b.y - a.y;
        const t = Math.max(0, Math.min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / (dx * dx + dy * dy || 1)));
        return Math.hypot(p.x - a.x - t * dx, p.y - a.y - t * dy) < 18;
    };
    return points.map((point, index) => {
        if (!others.some(route => route.some((b, i) => i > 0 && near(point, route[i - 1], b)))) return map.unproject(point, zoom);
        const before = index ? normal(points[index - 1], point) : null;
        const after = index < points.length - 1 ? normal(point, points[index + 1]) : null;
        const n = before && after ? before.add(after) : before || after || L.point(0, 0);
        const length = Math.hypot(n.x, n.y);
        const shifted = length > 0.01 ? point.add(n.multiplyBy(pixels / length)) : point.add((after || before || n).multiplyBy(pixels));
        return map.unproject(shifted, zoom);
    });
}

function FootprintTrail({ routeCoordinates, locations, visited, player, destination, start, activeIndex }) {
    const map = useMap();
    const [step, setStep] = useState(() => mobileIcons.matches ? MOBILE_STEP : DESKTOP_STEP);
    useEffect(() => {
        const resize = () => setStep(mobileIcons.matches ? MOBILE_STEP : DESKTOP_STEP);
        mobileIcons.addEventListener("change", resize);
        return () => mobileIcons.removeEventListener("change", resize);
    }, []);

    const [view, setView] = useState(() => ({ zoom: map.getZoom(), bounds: map.getBounds().pad(0.3) }));

    useMapEvents({
        zoomend: () => setView({ zoom: map.getZoom(), bounds: map.getBounds().pad(0.3) }),
        moveend: () => setView({ zoom: map.getZoom(), bounds: map.getBounds().pad(0.3) }),
    });

    const [walkingPath, setWalkingPath] = useState(null);
    const [pathError, setPathError] = useState(false);
    const nextIndex = locations.length && !visited.includes(activeIndex) ? activeIndex : -1;
    const zones = useMemo(() => locations.map(location => [location.latitude, location.longitude]), [locations]);
    const next = nextIndex >= 0 ? zones[nextIndex] : locations.length ? destination : null;
    // Keep a stable origin between GPS updates; refresh when the player moves substantially.
    const routeOrigin = useRef(null);
    if (!player) routeOrigin.current = null;
    else if (!routeOrigin.current || distanceBetween(routeOrigin.current, player) >= 50) routeOrigin.current = player;
    const waypointKey = JSON.stringify(routeOrigin.current && next ? [routeOrigin.current, next] : []);
    // Fetch static legs independently of GPS updates, preserving the existing stop order.
    const staticKey = JSON.stringify(start && zones.length ? [start, ...zones, ...(destination ? [destination] : [])] : []);
    const [staticRoutes, setStaticRoutes] = useState({ key: "", legs: [] });
    useEffect(() => {
        const points = JSON.parse(staticKey);
        const controller = new AbortController();
        const legs = [];
        setStaticRoutes({ key: staticKey, legs: [] });
        async function load() {
            for (let i = 1; i < points.length; i++) {
                if (controller.signal.aborted) return;
                try {
                    const route = await findWalkingRoute(points[i - 1], points[i], 0, controller.signal);
                    if (controller.signal.aborted) return;
                    legs.push({ index: i - 1, path: route.coordinates });
                    setStaticRoutes({ key: staticKey, legs: [...legs] });
                } catch { /* Never fabricate a missing pedestrian leg. */ }
            }
        }
        void load();
        return () => controller.abort();
    }, [staticKey]);
    const displayLegs = useMemo(() => staticRoutes.key === staticKey ? staticRoutes.legs
        .filter(leg => leg.index !== nextIndex && !(nextIndex < 0 && leg.index === locations.length))
        .map(leg => ({ ...leg, completed: visited.includes(leg.index), positions: offsetDisplayPath(map, leg.path, view.zoom, 20, [...staticRoutes.legs.filter(other => other.index !== leg.index).map(other => other.path), ...(walkingPath ? [walkingPath] : [])]) })) : [],
        [staticRoutes, staticKey, nextIndex, locations.length, visited, map, view.zoom, walkingPath]);
    useEffect(() => {
        const points = JSON.parse(waypointKey);
        setWalkingPath(null);
        setPathError(false);
        if (points.length < 2) return;
        const controller = new AbortController();
        findWalkingRoute(points[0], points.at(-1), 0, controller.signal, points.slice(1, -1))
            .then(route => { if (!controller.signal.aborted) setWalkingPath(route.coordinates); })
            .catch(() => { if (!controller.signal.aborted) setPathError(true); });
        return () => controller.abort();
    }, [waypointKey]);
    const segmentPrints = useMemo(() => {
        const center = view.bounds.getCenter();
        const metersPerPixel = 156543.03392 * Math.cos(center.lat * Math.PI / 180) / 2 ** view.zoom;
        const active = [];
        const future = [];
        const smaller = { size: step.size.map(value => value * 0.55), spacing: 24, strideOffset: 3 };
        if (!locations.length && routeCoordinates?.length) {
            footprintsAlong(routeCoordinates, metersPerPixel, view.bounds, false, step, active);
        } else if (walkingPath?.length) {
            footprintsAlong(walkingPath, metersPerPixel, view.bounds, false, step, active);
        }
        for (const leg of displayLegs) {
            footprintsAlong(leg.positions.map(({ lat, lng }) => [lat, lng]), metersPerPixel, view.bounds, leg.completed, smaller, future);
        }
        // Reserve space for the active boots first; suppress colliding future artwork.
        // Screen-space collision checks also cover repeated same-direction streets.
        const accepted = [];
        const cells = new Map();
        const cellSize = 40;
        function add(print, size) {
            if (!print) return;
            const p = map.project(print.position, view.zoom);
            const radius = Math.max(...size) / 2 + 1;
            const x = Math.floor(p.x / cellSize), y = Math.floor(p.y / cellSize);
            for (let dx = -1; dx <= 1; dx++) {
                for (let dy = -1; dy <= 1; dy++) {
                    for (const other of cells.get(`${x + dx}:${y + dy}`) || []) {
                        if (p.distanceTo(other.p) < radius + other.radius) return;
                    }
                }
            }
            const key = `${x}:${y}`;
            if (!cells.has(key)) cells.set(key, []);
            cells.get(key).push({ p, radius });
            accepted.push({ ...print, stride: accepted.length, size });
        }
        active.forEach(print => {
            if (!print) return;
            const p = map.project(print.position, view.zoom);
            const key = `${Math.floor(p.x / cellSize)}:${Math.floor(p.y / cellSize)}`;
            if (!cells.has(key)) cells.set(key, []);
            cells.get(key).push({ p, radius: Math.max(...step.size) / 2 + 1 });
            accepted.push({ ...print, stride: accepted.length, size: step.size });
        });
        future.forEach(print => add(print, smaller.size));
        return accepted;
    }, [routeCoordinates, locations, walkingPath, view, step, displayLegs, map]);

    return <>{pathError && player && <Marker position={player} opacity={0} interactive={false}><Tooltip permanent direction="top">Walking path unavailable; use marked pedestrian crossings.</Tooltip></Marker>}{segmentPrints.map(({ stride, ...print }) => (
        <Footprint key={stride} {...print} />
    ))}</>;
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

// Session-only cache: share identical in-flight requests and verified routes.
const walkingRoutes = new Map();
async function findWalkingRoute(origin, destination, variant, signal, via = []) {
    if (signal?.aborted) throw new Error("Walking route cancelled.");
    const key = JSON.stringify([origin, destination, variant, via]);
    let entry = walkingRoutes.get(key);
    if (!entry) {
        entry = requestWalkingRoute(origin, destination, variant, undefined, via);
        walkingRoutes.set(key, entry);
        entry.catch(() => { if (walkingRoutes.get(key) === entry) walkingRoutes.delete(key); });
        if (walkingRoutes.size > 128) walkingRoutes.delete(walkingRoutes.keys().next().value);
    }
    const route = await entry;
    if (signal?.aborted) throw new Error("Walking route cancelled.");
    return route;
}

async function requestWalkingRoute(origin, destination, variant, signal, via = []) {
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), API_TIMEOUT_MS);
    const abort = () => controller.abort();
    if (signal?.aborted) abort();
    signal?.addEventListener("abort", abort, { once: true });
    const coordinates = [origin, ...via, destination].map(([lat, lon]) => `${lon},${lat}`).join(";");

    try {
        const response = await fetch(
            `${WALKING_ROUTE_URL}/${coordinates}?overview=full&geometries=geojson&steps=false&alternatives=${via.length ? "false" : "true"}`,
            { signal: controller.signal, cache: "no-store" }
        );
        if (!response.ok) throw new Error(`Walking route request failed (${response.status}).`);

        const result = await response.json();
        const paths = (result.routes || []).filter(path => path.geometry?.coordinates?.length > 1);
        const route = paths[variant % paths.length];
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
        signal?.removeEventListener("abort", abort);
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

function offsetSearchZone(locations, index, routeCoordinates) {
    const location = locations[index];
    // Keep the hidden marker between the last stop and the next discovery.
    if (routeCoordinates?.length) {
        const previous = index ? [locations[index - 1].latitude, locations[index - 1].longitude] : routeCoordinates[0];
        const point = [location.latitude, location.longitude];
        const fraction = Math.min(0.25, 45 / distanceBetween(point, previous));
        const longitudeDelta = ((previous[1] - point[1] + 540) % 360) - 180;
        return [point[0] + (previous[0] - point[0]) * fraction, point[1] + longitudeDelta * fraction];
    }
    const angle = (index * 137.508 + 32) * (Math.PI / 180);
    const eastMeters = Math.cos(angle) * 45;
    const northMeters = Math.sin(angle) * 45;
    const latitude = location.latitude + northMeters / 111320;
    const longitude = location.longitude
        + eastMeters / (111320 * Math.cos(location.latitude * Math.PI / 180));
    return [latitude, longitude];
}

function SearchZones({ locations, visited, activeIndex, routeCoordinates }) {
    const map = useMap();
    useEffect(() => {
        const zones = locations.flatMap((_, index) => visited.includes(index) ? [] : [{
            index,
            center: offsetSearchZone(locations, index, routeCoordinates),
        }]);
        if (!zones.length) return;

        const layers = L.layerGroup().addTo(map);
        // Paint all translucent fills first so none can tint an earlier outline.
        for (const { index, center } of zones) {
            const current = index === activeIndex;
            L.circle(center, {
                radius: 120, stroke: false,
                fillColor: current ? SCARLET : "#D3EBF0",
                fillOpacity: current ? 0.1 : 0.34,
            }).addTo(layers);
        }

        const outlines = zones.map(({ center, index }) => L.circle(center, {
            radius: 120, fill: false, interactive: false,
            color: index === activeIndex ? SCARLET : "#013756",
            opacity: index === activeIndex ? 0.85 : 1,
            weight: 2, dashArray: "8 7",
        }).addTo(layers).getElement());

        const defs = L.SVG.create("defs");
        outlines[0].ownerSVGElement.prepend(defs);
        const observer = new MutationObserver(syncMasks);
        const copies = [];
        for (const [order, outline] of outlines.entries()) {
            if (!order) continue;
            const mask = L.SVG.create("mask");
            mask.id = `zone-mask-${L.stamp(outline)}`;
            // White reveals this stroke. Solid black cuts out every earlier disk,
            // including the gaps in its dashed border and a pixel of clearance.
            for (const source of [outline, ...outlines.slice(0, order)]) {
                const path = L.SVG.create("path");
                const color = source === outline ? "white" : "black";
                path.setAttribute("fill", color);
                path.setAttribute("stroke", color);
                path.setAttribute("stroke-width", "4");
                mask.append(path);
                copies.push({ source, path });
            }
            defs.append(mask);
            outline.setAttribute("mask", `url(#${mask.id})`);
        }

        // Leaflet rewrites projected paths when the map pans or zooms.
        function syncMasks() {
            for (const { source, path } of copies) path.setAttribute("d", source.getAttribute("d"));
        }
        syncMasks();
        for (const outline of outlines) observer.observe(outline, { attributeFilter: ["d"] });
        return () => {
            observer.disconnect();
            defs.remove();
            layers.remove();
        };
    }, [map, locations, visited, activeIndex, routeCoordinates]);
    return null;
}

function App() {
    const shell = useRef(null);
    const closeHelp = useRef(null);
    const [panelOpen, setPanelOpen] = useState(false);
    const [phase, setPhase] = useState("setup");
    const [startedAt, setStartedAt] = useState(null);
    const [elapsed, setElapsed] = useState(0);
    useEffect(() => {
        if (phase !== "hunt" || startedAt === null) return;
        const tick = () => setElapsed(Math.max(0, Math.floor((Date.now() - startedAt) / 1000)));
        tick();
        const timer = window.setInterval(tick, 1000);
        return () => window.clearInterval(timer);
    }, [phase, startedAt]);
    const timerLabel = `${elapsed >= 3600 ? `${String(Math.floor(elapsed / 3600)).padStart(2, "0")}:` : ""}${String(Math.floor(elapsed / 60) % 60).padStart(2, "0")}:${String(elapsed % 60).padStart(2, "0")}`;
    const [setupStep, setSetupStep] = useState(1);
    const [walkMode, setWalkMode] = useState(null);
    const [returnHome, setReturnHome] = useState(true);
    const [destinationAddress, setDestinationAddress] = useState("");
    const [startPosition, setStartPosition] = useState(null);
    const locationRequest = useRef(0);
    const needsInitialLocation = useRef(true);
    const [destinationPosition, setDestinationPosition] = useState(null);
    const [routeCoordinates, setRouteCoordinates] = useState(null);
    const [playerPosition, setPlayerPosition] = useState(null);
    const [accuracy, setAccuracy] = useState(null);
    const [hasLiveFix, setHasLiveFix] = useState(false);
    const [locateTick, setLocateTick] = useState(0);
    const [gameType, setGameType] = useState(DEFAULT_THEME);
    const [themeChoice, setThemeChoice] = useState(DEFAULT_THEME);
    const [customTheme, setCustomTheme] = useState("");
    const [distance, setDistance] = useState(1);
    const [stopCount, setStopCount] = useState(4);
    const [locations, setLocations] = useState([]);
    const [activeIndex, setActiveIndex] = useState(0);
    const [visited, setVisited] = useState([]);
    const [score, setScore] = useState(0);
    const [savedClueLevel, setSavedClueLevel] = useState(1);
    const [huntId, setHuntId] = useState(null);
    const [busy, setBusy] = useState(false);
    const creating = useRef(false);
    const [timerVisible, setTimerVisible] = useState(true);
    const [restoring, setRestoring] = useState(() => readActiveHuntId() !== null);
    const [notice, setNotice] = useState("");
    const panelNotice = useRef(null);
    useEffect(() => {
        const message = panelNotice.current;
        if (notice && message?.getClientRects().length) {
            message.scrollIntoView({ block: "nearest" });
        }
    }, [notice, panelOpen, phase]);
    const [showHowToPlay, setShowHowToPlay] = useState(false);
    const [unit, setUnit] = useState("imperial");
    const destinationPreviewRequest = useRef(0);
    const previewController = useRef(null);
    const cancelPreview = () => {
        destinationPreviewRequest.current += 1;
        previewController.current?.abort();
    };
    useEffect(() => () => previewController.current?.abort(), []);
    const [placeChoices, setPlaceChoices] = useState(null);
    const selectedPlaces = useRef({});

    const activeLocation = locations[activeIndex];
    const center = playerPosition || startPosition;
    const activeDistance = activeLocation && playerPosition
        ? distanceBetween(playerPosition, [
            activeLocation.latitude,
            activeLocation.longitude,
        ])
        : Number.POSITIVE_INFINITY;
    const { isNear, isInGpsFallback } = stopProximity(activeDistance, accuracy, hasLiveFix);
    const nearbyClues = activeDistance <= 120
        ? 3
        : activeDistance <= 400
            ? 2
            : activeDistance <= 1200
                ? 1
                : 0;
    const unlockedClues = Math.max(1, nearbyClues, savedClueLevel);
    const [cluePage, setCluePage] = useState(0);
    const [showNudge, setShowNudge] = useState(false);
    const [recentStop, setRecentStop] = useState(null);
    const swipeStart = useRef(null);
    useEffect(() => {
        setCluePage(0);
        setShowNudge(false);
    }, [activeIndex, huntId]);
    const totalHints = activeLocation?.clues.filter(Boolean).length ?? 0;
    const revealPage = cluePage === totalHints;
    const swipeClue = (event) => {
        const start = swipeStart.current;
        swipeStart.current = null;
        if (!start || event.touches.length) return;
        const end = event.changedTouches[0];
        const dx = end.clientX - start.clientX;
        if (Math.abs(dx) >= 40 && Math.abs(dx) > Math.abs(end.clientY - start.clientY)) {
            setCluePage(page => Math.max(0, Math.min(totalHints, page + (dx < 0 ? 1 : -1))));
        }
    };
    const visibleHints = activeLocation?.clues.slice(0, unlockedClues).filter(Boolean).length ?? 0;
    const isComplete = phase === "hunt" && visited.length === locations.length;
    const returnToClue = () => setCluePage(Math.max(0, visibleHints - 1));
    const closeHuntPanel = () => {
        if (revealPage) returnToClue();
        if (!isComplete) setRecentStop(null);
        setPanelOpen(false);
    };
    // Leaflet markers handle their own taps. Leave zoom, drag and popup behavior alone.
    const mapTapHandlers = phase === "hunt" && panelOpen && (!isComplete || recentStop?.skipped)
        ? { click: closeHuntPanel } : undefined;

    // Keep only the last public names in memory to vary the next selection.
    const previousNames = useRef([]);
    const [routeVariant, setRouteVariant] = useState(() => Math.floor(Math.random() * 65536));
    const deleting = useRef(false);
    const saveProgress = async (id, changes) => {
        try {
            await apiRequest(`/hunts/${id}/progress`, {
                method: "PATCH",
                keepalive: true,
                body: JSON.stringify(changes),
            });
        } catch {
            if (!deleting.current && String(id) === readActiveHuntId()) setNotice("Progress could not be saved. It may not survive a refresh.");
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
                if (!stops.length) {
                    clearActiveHuntId();
                    return;
                }

                const completedIds = new Set(progress.completed_stop_ids);
                const restoredVisited = stops
                    .map((stop, index) => (completedIds.has(stop.id) ? index : -1))
                    .filter((index) => index >= 0);
                const restoredStart = [Number(hunt.start_latitude), Number(hunt.start_longitude)];
                const hasStart = restoredStart.every(Number.isFinite);
                const route = readActiveRoute(hunt.id);

                setHuntId(hunt.id);
                setRouteCoordinates(route?.coordinates ?? null);
                setDestinationPosition(route?.destination ?? null);
                previousNames.current = [...new Set([...stops.map(stop => stop.name), ...previousNames.current])].slice(0, 60);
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
                setNotice("");
                setStartedAt(huntStartTime(hunt.id));
                setPhase("hunt");
            } catch (error) {
                if (cancelled) return;
                if (error.status === 404 || /not found|\(404\)/i.test(error.message)) {
                    clearActiveHuntId();
                    setHuntId(null);
                    setLocations([]);
                    setNotice("");
                    setPhase("setup");
                    setSetupStep(1);
                    setPanelOpen(true);
                } else {
                    setNotice("Saved hunt temporarily unavailable. You can start a new hunt or retry when connected.");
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
        if (isComplete || deleting.current || phase !== "hunt" || huntId == null || !hasLiveFix || nearbyClues <= savedClueLevel) return;
        setSavedClueLevel(nearbyClues);
        void saveProgress(huntId, { unlocked_clue_level: nearbyClues });
    }, [phase, huntId, hasLiveFix, nearbyClues, savedClueLevel, isComplete]);

    useEffect(() => {
        if (phase !== "hunt" || !navigator.geolocation) return undefined;

        let watchId;
        let fellBack = false;
        const startWatch = (timeout) => {
            if (watchId != null) navigator.geolocation.clearWatch(watchId);
            watchId = navigator.geolocation.watchPosition(
                ({ coords }) => {
                    const position = [coords.latitude, coords.longitude];
                    setPlayerPosition(position);
                    setNotice(previous => previous.startsWith("Location unavailable:") ? "" : previous);
                    if (needsInitialLocation.current) {
                        needsInitialLocation.current = false;
                        setStartPosition(position);
                        setLocateTick((tick) => tick + 1);
                    }
                    setAccuracy(coords.accuracy);
                    setHasLiveFix(true);
                },
                (error) => {
                    setHasLiveFix(false);
                    if (!fellBack && error.code === 3) {
                        fellBack = true;
                        startWatch(25000);
                        return;
                    }
                    setNotice(`Location unavailable: ${error.message}`);
                },
                { ...GPS_OPTIONS, timeout }
            );
        };
        startWatch(GPS_OPTIONS.timeout);

        return () => navigator.geolocation.clearWatch(watchId);
    }, [phase]);

    useEffect(() => {
        if (!showHowToPlay) return undefined;

        const trigger = document.activeElement;
        closeHelp.current?.focus();
        const closeOnEscape = (event) => {
            if (event.key === "Escape") setShowHowToPlay(false);
        };
        window.addEventListener("keydown", closeOnEscape);
        return () => {
            window.removeEventListener("keydown", closeOnEscape);
            if (trigger instanceof HTMLElement) trigger.focus();
        };
    }, [showHowToPlay]);

    const locateMe = (automatic = false) => {
        if (placeChoices?.label === "start") setPlaceChoices(null);
        const request = ++locationRequest.current;
        if (!automatic) setNotice("");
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
                    if (request !== locationRequest.current) return;
                    const position = [coords.latitude, coords.longitude];
                    setPlayerPosition(position);
                    setAccuracy(coords.accuracy);
                    setHasLiveFix(true);
                    setLocateTick((tick) => tick + 1);
                    if (phase !== "hunt") {
                        setStartPosition(position);
                        selectedPlaces.current.start = null;
                        if (selectedPlaces.current.destination) {
                            void previewDestination(selectedPlaces.current.destination.label, position);
                        }
                    }
                },
                (error) => {
                    if (request !== locationRequest.current) return;
                    if (!fellBack && error.code === 3) {
                        fellBack = true;
                        requestLocation(false);
                        return;
                    }
                    setNotice(`Could not get your location: ${error.message}`);
                },
                highAccuracy
                    ? GPS_OPTIONS
                    : { ...GPS_OPTIONS, enableHighAccuracy: phase === "hunt", timeout: 25000 }
            );
        };
        requestLocation(true);
    };

    useEffect(() => {
        // Restored hunts get their initial position from the live watch.
        if (restoring || phase !== "setup" || !needsInitialLocation.current) return;
        needsInitialLocation.current = false;
        locateMe(true);
    }, [restoring, phase]);

    const resolveAddress = async () => {
        if (!navigator.geolocation) throw new Error("Location services are required to start a hunt.");
        return new Promise((resolve, reject) => {
            const success = ({ coords }) => resolve([coords.latitude, coords.longitude]);
            const failure = error => reject(new Error(`Could not get your current location: ${error.message}`));
            navigator.geolocation.getCurrentPosition(success, error => {
                if (error.code === 3) navigator.geolocation.getCurrentPosition(success, failure, { ...GPS_OPTIONS, enableHighAccuracy: false, timeout: 25000 });
                else failure(error);
            }, GPS_OPTIONS);
        });
    };

    const resolveGeocodedAddress = async (value, label, signal) => {
        const query = value.trim();
        if (!query) throw new Error(`Enter a ${label} address.`);
        const selected = selectedPlaces.current[label];
        if (selected?.label === query) return [selected.latitude, selected.longitude];
        const result = await apiRequest(`/geocode?q=${encodeURIComponent(searchQuery(query))}`, { signal });
        if (result.matches) {
            const error = new Error(`Choose a suggestion in the ${label} field. If it’s missing, enter a street address or paste coordinates (latitude, longitude).`);
            Object.assign(error, { choices: { label, matches: result.matches } });
            throw error;
        }
        const position = [Number(result.latitude), Number(result.longitude)];
        if (!position.every(Number.isFinite)) {
            throw new Error(`The ${label} address could not be located.`);
        }
        return position;
    };

    const previewDestination = async (value, selectedOrigin) => {
        cancelPreview();
        const requestId = destinationPreviewRequest.current;
        previewController.current = new AbortController();
        const { signal } = previewController.current;
        const query = value.trim();
        if (!query) return;

        setNotice("");
        try {
            const origin = selectedOrigin ?? await resolveAddress(signal);
            if (requestId !== destinationPreviewRequest.current) return;
            const destination = await resolveGeocodedAddress(query, "destination", signal);
            if (requestId !== destinationPreviewRequest.current) return;
            const route = await findWalkingRoute(origin, destination, routeVariant, signal);
            if (requestId !== destinationPreviewRequest.current) return;
            setStartPosition(origin);
            setDestinationPosition(destination);
            setRouteCoordinates(route.coordinates);
        } catch (error) {
            if (requestId !== destinationPreviewRequest.current) return;
            setDestinationPosition(null);
            setRouteCoordinates(null);
            setPlaceChoices(error.choices || null);
            setNotice(error.error || error.message || "Unable to preview this destination.");
        }
    };

    const choosePlace = (label, place) => {
        cancelPreview();
        selectedPlaces.current[label] = place;
        setPlaceChoices(null);
        setNotice("");
        if (label === "start") {
            const origin = [place.latitude, place.longitude];
            setStartPosition(origin);
            if (destinationAddress.trim()) void previewDestination(destinationAddress, origin);
        } else {
            setDestinationAddress(place.label);
            void previewDestination(place.label);
        }
    };

    const [offer, setOffer] = useState(null);
    const [expansionMiles, setExpansionMiles] = useState(null);
    const mileageLabel = miles => unit === "imperial"
        ? `${miles} ${Number(miles) === 1 ? "mile" : "miles"}`
        : `${(Number(miles) * 1.609344).toFixed(1)} km`;
    const playRound = ({ hunt, stops, selectedTheme, route, destination, miles }) => {
        if (!hunt?.id || !stops?.length) return;
        if (miles != null) setDistance(Number(miles));
        setOffer(null);
        setNotice("");
        setPanelOpen(true);
        setLocations(stops);
        setGameType(selectedTheme);
        setActiveIndex(0);
        setVisited([]);
        setScore(0);
        setSavedClueLevel(1);
        setRouteCoordinates(route?.coordinates || null);
        setDestinationPosition(destination);
        setElapsed(0);
        setStartedAt(huntStartTime(hunt.id, true));
        setPhase("hunt");
        saveActiveHunt(hunt.id, route?.coordinates, destination);
    };

    const retryOffer = async (expand) => {
        if (!offer || busy || creating.current || restoring) return;
        if (!expand || walkMode === "destination") {
            setSetupStep(expand ? 3 : 1);
            if (!expand) {
                previousNames.current = [];
                setWalkMode(null);
                setDestinationAddress("");
                selectedPlaces.current.destination = null;
                setDistance(1);
                setReturnHome(true);
            }
            setPanelOpen(true);
            setOffer(null);
            setHuntId(null);
            setNotice("");
            if (offer.hunt?.id) apiRequest(`/hunts/${offer.hunt.id}`, { method: "DELETE" }).catch(() => {});
            return;
        }
        const miles = Number(distance);
        if (expand && miles >= 10) {
            setNotice("You have reached the 10-mile limit.");
            return;
        }
        const nextMiles = expand ? Math.min(10, miles + 1) : miles;
        await startHunt(null, nextMiles, expand || offer.expanded, offer);
    };

    const startHunt = async (event, miles = distance, expanded = false, previousOffer = null) => {
        event?.preventDefault();
        if (creating.current || restoring) return;
        creating.current = true;
        setExpansionMiles(previousOffer && expanded && walkMode !== "destination" ? Number(miles) : null);
        if (walkMode !== "destination") setDistance(Number(miles));
        if (previousOffer) setOffer(null);
        setPanelOpen(false);
        cancelPreview();
        clearActiveHuntId();
        setPlaceChoices(null);
        setBusy(true);
        setNotice("");

        try {
            const selectedTheme = themeChoice === CUSTOM_THEME
                ? customTheme.trim()
                : themeChoice;
            if (!selectedTheme) {
                throw new Error("Enter a theme for your hunt.");
            }

            const [start, end] = await Promise.allSettled([
                resolveAddress(),
                walkMode === "destination" && destinationAddress.trim() ? resolveGeocodedAddress(destinationAddress, "destination") : null,
            ]);
            if (start.status === "rejected") throw start.reason;
            if (end.status === "rejected") throw end.reason;
            const position = start.value;
            const totalDistance = walkMode === "loop";
            const roundTrip = totalDistance && returnHome;
            const destination = roundTrip ? position : end.value;
            setStartPosition(position);
            setPlayerPosition(position);
            setHasLiveFix(false);
            let route = destination && !roundTrip
                ? await findWalkingRoute(position, destination, routeVariant)
                : null;
            setDestinationPosition(destination);
            setRouteCoordinates(route?.coordinates || null);

            const hunt = await apiRequest("/hunts", {
                method: "POST",
                body: JSON.stringify({
                    start_latitude: String(position[0]),
                    start_longitude: String(position[1]),
                    distance: String(route ? Math.min(20, Math.max(0.1, route.distance / 1609.344)) : miles),
                    num_sites: String(stopCount),
                    game_type: selectedTheme,
                }),
            });
            if (!hunt?.id) throw new Error("The server did not return a hunt ID.");

            setRouteVariant(value => value + 1);
            setHuntId(hunt.id);
            try {
                const generation = await apiRequest(`/hunts/${hunt.id}/generate_locations`, {
                    method: "POST",
                    timeoutMs: GENERATE_TIMEOUT_MS,
                    body: JSON.stringify({
                        expanded,
                        round_trip: roundTrip,
                        total_distance: totalDistance,
                        previous_names: previousNames.current,
                        route_coordinates: route ? thinRouteCoordinates(route.coordinates) : undefined,
                    }),
                });
                if (generation?.status === "unavailable" || generation?.available === 0) {
                    throw Object.assign(new Error(generation.reason || "No verified stops found."),
                        { coverageUnavailable: true });
                }
                const stops = normalizeLocations(await apiRequest(`/hunts/${hunt.id}/locations`));
                if (!stops.length) throw new Error("No valid stops were returned for this hunt.");
                if (totalDistance) {
                    // The server verifies the final ordered walk including any return leg.
                    // Map directions load separately and cannot discard an approved hunt.
                    const total = generation.walking_distance_m;
                    if (!Number.isFinite(total) || total < 0 || total > Number(miles) * 1609.344) {
                        throw new Error("This route exceeds your total walking distance. Try fewer stops or a longer distance.");
                    }
                }
                if (previousOffer && stops.length < previousOffer.stops.length) {
                    throw new Error("The new search found fewer stops. Your previous game is still available.");
                }
                if (previousOffer?.hunt?.id) {
                    await apiRequest(`/hunts/${previousOffer.hunt.id}`, { method: "DELETE" });
                    setDistance(Number(miles));
                }
                previousNames.current = [...new Set([...stops.map(stop => stop.name), ...previousNames.current])].slice(0, 60);
                const round = { hunt, stops, selectedTheme, route, destination, expanded, origin: position, miles: Number(miles) };
                if (generation?.status === "short" || stops.length < Number(stopCount)) {
                    setOffer(round);
                    setPanelOpen(true);
                } else {
                    playRound(round);
                }
            } catch (error) {
                setHuntId(null);
                apiRequest(`/hunts/${hunt.id}`, { method: "DELETE" }).catch(() => {});
                throw error;
            }
        } catch (error) {
            if (previousOffer) {
                setOffer(previousOffer);
                setHuntId(previousOffer.hunt?.id ?? null);
                setStartPosition(previousOffer.origin || startPosition);
                setDestinationPosition(previousOffer.destination);
                setRouteCoordinates(previousOffer.route?.coordinates || null);
            }
            if (!previousOffer && (error.coverageUnavailable || error.status === 422)) {
                setOffer({ hunt: null, stops: [], miles: Number(miles), expanded, origin: startPosition });
                setNotice("");
                setPanelOpen(true);
                return;
            }
            setPlaceChoices(error.choices || null);
            if (error.choices && !previousOffer) setSetupStep(3);
            const message = error.error || error.message || "Unable to start a hunt right now.";
            setNotice(previousOffer ? "" : message);
            setPanelOpen(true);
        } finally {
            creating.current = false;
            setExpansionMiles(null);
            setBusy(false);
        }
    };

    const completeStop = ({ skip = false, confirmDrift = false } = {}) => {
        if (deleting.current || !activeLocation) return;
        if (!skip && !(confirmDrift ? isInGpsFallback : isNear)) return;
        if (visited.includes(activeIndex)) return;

        const nextVisited = [...visited, activeIndex];
        const nextScore = score + (skip ? 0 : 100);
        const finished = nextVisited.length === locations.length;
        setVisited(nextVisited);
        setRecentStop({ location: activeLocation, skipped: skip });
        setCluePage(0);
        setScore(nextScore);
        setSavedClueLevel(1);
        if (activeIndex < locations.length - 1) {
            setActiveIndex(activeIndex + 1);
        }

        if (huntId != null) {
            void saveProgress(huntId, {
                discovered_stop_id: activeLocation.id,
                score: nextScore,
                is_complete: finished,
                unlocked_clue_level: 1,
            });
        }
    };

    const deleteActiveHunt = async () => {
        if (deleting.current) return false;
        if (huntId == null) return true;
        deleting.current = true;
        setBusy(true);
        try {
            await apiRequest(`/hunts/${huntId}`, { method: "DELETE", keepalive: true });
            clearActiveHuntId();
            setHuntId(null);
            setNotice("");
            return true;
        } catch {
            setNotice("Couldn't delete this hunt. Check your connection and tap Close case to retry.");
            return false;
        } finally {
            deleting.current = false;
            setBusy(false);
        }
    };

    const resetHunt = async () => {
        if (!await deleteActiveHunt()) return;
        cancelPreview();
        setPhase("setup");
        setStartedAt(null);
        setElapsed(0);
        setSetupStep(1);
        setWalkMode(null);
        setReturnHome(true);
        setDestinationAddress("");
        selectedPlaces.current.destination = null;
        setPlaceChoices(null);
        setOffer(null);
        setLocations([]);
        setRecentStop(null);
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
        ? [playerPosition || startPosition, offsetSearchZone(locations, activeIndex, routeCoordinates)]
        : null;
    const focusKey = phase === "hunt" ? `${huntId}-${activeIndex}` : "setup";

    useEffect(() => {
        if (phase === "hunt" || offer || notice) setPanelOpen(true);
    }, [phase, isComplete, activeIndex, huntId, offer, notice]);

    // Keep controls within the visible area during pinch zoom and keyboard use.
    useLayoutEffect(() => {
        const viewport = window.visualViewport;
        if (!viewport) return;
        const style = shell.current.style;
        let frame;
        const update = () => {
            // WebKit can briefly report a zero-sized viewport while restoring a tab.
            if (viewport.width <= 0 || viewport.height <= 0) return;
            style.setProperty("--view-width", `${viewport.width}px`);
            style.setProperty("--view-height", `${viewport.height}px`);
            style.setProperty("--view-left", `${viewport.offsetLeft}px`);
            style.setProperty("--view-top", `${viewport.offsetTop}px`);
        };
        const schedule = () => {
            cancelAnimationFrame(frame);
            frame = requestAnimationFrame(update);
        };
        update();
        viewport.addEventListener("resize", schedule);
        viewport.addEventListener("scroll", schedule);
        window.addEventListener("resize", schedule);
        window.addEventListener("pageshow", schedule);
        document.addEventListener("visibilitychange", schedule);
        return () => {
            cancelAnimationFrame(frame);
            viewport.removeEventListener("resize", schedule);
            viewport.removeEventListener("scroll", schedule);
            window.removeEventListener("resize", schedule);
            window.removeEventListener("pageshow", schedule);
            document.removeEventListener("visibilitychange", schedule);
        };
    }, []);

    return (
        <main className="app-shell" ref={shell}>
            {/* Shift painted midtones while leaving neutral whites and transparency intact. */}
            <svg width="0" height="0" aria-hidden="true" style={{ position: "absolute" }}>
                <defs>
                    {/* RGB transform anchored at navy #003B5C, white and scarlet #E62117. */}
                    <filter id="scarlet-pin" colorInterpolationFilters="sRGB">
                        <feColorMatrix values=".8599 .3906 -.2505 0 0
                                               -.1106 1.3084 -.1978 0 0
                                               .0885 -.2467 1.1582 0 0
                                               0 0 0 1 0" />
                    </filter>
                </defs>
            </svg>
            <section className="workspace" {...(showHowToPlay ? { inert: "" } : {})}>
                <aside className={`side-panel${phase === "setup" ? " setup-panel" : ` active-hunt-panel${panelOpen ? "" : " hunt-collapsed"}`}`}>
                    <header className="topbar">
                        <a className="wordmark" href="/" aria-label="Games Afoot home">
                            <img src="/GamesAfoot.svg" alt="Games Afoot" />
                        </a>
                        <span className="tagline">Made for Meandering</span>
                    </header>
                    <div className="topbar-actions">
                        <button
                            className="panel-toggle"
                            type="button"
                            aria-expanded={panelOpen}
                            aria-controls="hunt-controls"
                            disabled={phase === "setup" && busy}
                            onClick={() => setPanelOpen(open => !open)}
                        >
                            {panelOpen ? "Map" : phase === "setup" ? "Setup" : isComplete ? "Score" : "Clues"}
                        </button>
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
                        {phase === "hunt" && <div className="hunt-toolbar-end">
                            <button type="button" className="hunt-timer timer-toggle" aria-label={timerVisible ? `Elapsed time ${timerLabel}. Hide timer` : "Show timer"} aria-pressed={timerVisible} onClick={() => setTimerVisible(v => !v)}><span aria-hidden="true">⏱</span>{timerVisible && ` ${timerLabel}`}</button>
                            <button className="clock-out" type="button" disabled={busy} onClick={resetHunt}>Close case</button>
                        </div>}
                    </div>
                    {phase === "setup" ? (
                        <div id="hunt-controls" key={focusKey} hidden={busy} className={`setup-content control-body${panelOpen ? " expanded" : ""}`}>
                            {offer ? (
                                <section className="setup-form partial-offer" role="alert">
                                    <p>{offer.stops.length ? `I found only ${offer.stops.length} ${offer.stops.length === 1 ? "stop" : "stops"}` : "I couldn’t find any verified stops"} {walkMode === "loop" ? `within ${mileageLabel(offer.miles ?? distance)}` : walkMode === "destination" ? "on this route" : `within a ${mileageLabel(offer.miles ?? distance)} radius`}.</p>

                                    {offer.stops.length > 0 && <button type="button" className="primary-button" disabled={busy}
                                        onClick={() => playRound(offer)}>
                                        Start with {offer.stops.length} {offer.stops.length === 1 ? "stop" : "stops"}
                                    </button>}
                                    <button type="button" className="quiet-button expand-offer" disabled={busy || (walkMode !== "destination" && Number(distance) >= 10)}
                                        onClick={() => retryOffer(true)}>
                                        {walkMode === "destination" ? "Change destination" : Number(distance) >= 10 ? "10-mile limit reached" : `Expand walking distance (${mileageLabel(Math.min(10, Number(distance) + 1))})`}
                                    </button>
                                    <button type="button" className="quiet-button search-offer" disabled={busy}
                                        onClick={() => retryOffer(false)}>Search again</button>
                                </section>
                            ) : (
                            <form className="setup-form setup-wizard" onSubmit={event => {
                                event.preventDefault();
                                if (busy || restoring) return;
                                if (setupStep === 1 && (themeChoice !== CUSTOM_THEME || customTheme.trim())) setSetupStep(2);
                                else if (setupStep === 2 && walkMode) setSetupStep(3);
                                else if (setupStep === 3 && (walkMode !== "destination" || destinationAddress.trim())) setSetupStep(4);
                                else if (setupStep === 4) void startHunt(event);
                            }}>
                                {setupStep > 1 && <div className="wizard-nav">
                                    <button type="button" disabled={busy} onClick={() => { setNotice(""); setSetupStep(step => step - 1); }}>← Back</button>
                                    <p className="field-label wizard-step">STEP {setupStep} OF 4</p>

                                </div>}
                                {setupStep === 1 && <p className="field-label wizard-step">STEP 1 OF 4</p>}
                                {setupStep === 1 && <>
                                    <h2>Choose a theme</h2>
                                <select
                                    id="theme" aria-label="Choose a theme"
                                    value={themeChoice}
                                    onChange={(event) => setThemeChoice(event.target.value)}
                                >
                                    <option>{DEFAULT_THEME}</option>
                                    <option>Architecture &amp; design</option>
                                    <option>Art & culture</option>
                                    <option>Green spaces</option>
                                    <option>Local favorites</option>
                                    <option>LGBTQI History</option>
                                    <option>Women's History</option>
                                    <option>Black History</option>
                                    <option>Riots &amp; Protests</option>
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

                                </>}
                                {setupStep === 2 && <>
                                    <h2>Walking style?</h2>
                                    <div className="wizard-options">
                                        {[["distance", "Aimlessly"], ["destination", "On a mission"], ["loop", "Going the distance"]].map(([mode, label]) => <button
                                            key={mode} type="button" aria-pressed={walkMode === mode} disabled={busy}
                                            onClick={() => {
                                                setWalkMode(mode);
                                                setSetupStep(3);
                                                setNotice("");
                                                if (mode !== "destination") {
                                                    cancelPreview();
                                                    setDestinationAddress("");
                                                    selectedPlaces.current.destination = null;
                                                    setDestinationPosition(null);
                                                    setRouteCoordinates(null);
                                                    setPlaceChoices(null);
                                                }
                                            }}>{label}</button>)}
                                    </div>

                                </>}
                                {setupStep === 3 && <>
                                    <h2>{walkMode === "destination" ? "Where are you walking to?" : walkMode === "loop" ? "How far are you walking?" : "Where does the sidewalk end?"}</h2>
                                    {walkMode === "destination" ? <>
                                <div className="location-field">
                                    <span className="field-icon" aria-hidden="true">●</span>
                                    <AddressCombobox
                                        apiBase={API_BASE}
                                        disabled={busy}
                                        id="destination-point"
                                        distanceFrom={startPosition && (place => distanceBetween(startPosition, [place.latitude, place.longitude]))}
                                        formatDistance={meters => formatDistance(meters, unit)}
                                        matches={placeChoices?.label === "destination" ? placeChoices.matches : null}
                                        onSelect={place => choosePlace("destination", place)}
                                        value={destinationAddress}
                                        onChange={(event) => {
                                            cancelPreview();
                                            selectedPlaces.current.destination = null;
                                            setPlaceChoices(null);
                                            setDestinationAddress(event.target.value);
                                            setDestinationPosition(null);
                                            setRouteCoordinates(null);
                                            setNotice("");
                                        }}
                                        onBlur={(event) => {
                                            if (event.relatedTarget?.type !== "submit" && !selectedPlaces.current.destination && !placeChoices) {
                                                void previewDestination(event.currentTarget.value);
                                            }
                                        }}
                                        placeholder="Address or place name"
                                    />
                                </div>

                                    </> : <>
                                <div className="range-row">
                                    <label className="field-label" htmlFor="distance">{walkMode === "loop" ? "TOTAL WALKING DISTANCE" : "ROAM RADIUS"}</label>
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
                                    max="10"
                                    value={distance}
                                    onChange={(event) => setDistance(event.target.value)}
                                />
                                {walkMode === "loop" && <>
                                    <div className="wizard-options" role="group" aria-label="Trip type">
                                        <button type="button" aria-pressed={!returnHome} onClick={() => setReturnHome(false)} disabled={busy}>One-way</button>
                                        <button type="button" aria-pressed={returnHome} onClick={() => setReturnHome(true)} disabled={busy}>Round-trip</button>
                                    </div>

                                </>}
                                <div className="range-ends">
                                    <span>{unit === "imperial" ? "1 mile" : "1.6 km"}</span>
                                    <span>{unit === "imperial" ? "10 miles" : "16.1 km"}</span>
                                </div>

                                    </>}
                                </>}
                                {setupStep === 4 && <>
                                    <h2>How many spots, stops, and plots?</h2>
                                    <select id="stops" aria-label="Number of stops" value={stopCount} onChange={(event) => setStopCount(event.target.value)}>
                                        {[1, 2, 3, 4, 5, 6].map((count) => (
                                            <option key={count} value={count}>{count}</option>
                                        ))}
                                    </select>
                                </>}
                                {notice && <p ref={panelNotice} className="notice" role="alert">{notice}</p>}
                                {setupStep !== 2 && <button className="primary-button" type="submit" disabled={busy || restoring ||
                                    (setupStep === 3 && walkMode === "destination" && !destinationAddress.trim()) ||
                                    (setupStep === 1 && themeChoice === CUSTOM_THEME && !customTheme.trim())}>
                                    {restoring ? "Restoring hunt…" : busy ? "Creating game…" : setupStep < 4 ? "Next" : "Start hunt"} <span aria-hidden="true">→</span>
                                </button>}
                            </form>
                            )}
                        </div>
                    ) : (
                        <div id="hunt-controls" key={focusKey} className={`hunt-content control-body${panelOpen ? " expanded" : ""}`}>
                            {isComplete ? (
                                <>
                                    <h1>Hunt complete</h1>
                                    <div className="score-card">
                                        <span>SCORE</span>
                                        <strong>{score}</strong>
                                        <small>{visited.length} stops {score === visited.length * 100 ? "found" : "resolved"}</small>
                                    </div>
                                    {activeLocation && <StopStory location={activeLocation} />}
                                    {recentStop?.skipped && <RevealedClues location={recentStop.location} unit={unit} />}
                                    {locations.filter(location => location !== activeLocation).map(location =>
                                        <StopStory key={location.id} location={location} />)}
                                    <button className="primary-button" type="button" disabled={busy} onClick={resetHunt}>
                                        New Hunt <span aria-hidden="true">→</span>
                                    </button>
                                </>
                            ) : recentStop?.skipped ? (
                                <>
                                    <StopStory location={recentStop.location} onDismiss={() => setRecentStop(null)} />
                                    <RevealedClues location={recentStop.location} unit={unit} />
                                    <button className="primary-button" type="button" onClick={() => setRecentStop(null)}>
                                        Continue to location {activeIndex + 1} <span aria-hidden="true">→</span>
                                    </button>
                                </>
                            ) : activeLocation && (
                                <>
                                    {recentStop && <StopStory location={recentStop.location} found onDismiss={() => setRecentStop(null)} />}
                                    <p className="distance-readout live-proximity" aria-live="off" style={{color: !playerPosition ? "inherit" : activeDistance * 3.28084 <= 50 ? "#24834b" : activeDistance * 3.28084 <= 200 ? "#9b7500" : "#c43c35"}}>
                                        {playerPosition ? `Location ${activeIndex + 1} is ${formatDistance(activeDistance, unit)} ${activeDistance > 0 ? bearingLabel(playerPosition, activeLocation) + " " : ""}from you` : "Waiting for your location"}
                                    </p>
                                    <section className="clue-card single-clue" aria-label="Your clues"
                                        onTouchStart={event => {
                                            swipeStart.current = event.touches.length === 1 && !event.target.closest("dialog")
                                                ? event.touches[0] : null;
                                        }}
                                        onTouchCancel={() => { swipeStart.current = null; }} onTouchEnd={swipeClue}>
                                        <div className="card-kicker"><span>YOUR CLUES</span><div className="clue-nav">
                                            <button type="button" aria-label="Previous clue" disabled={cluePage === 0} onClick={() => setCluePage(p => p - 1)}>‹</button>
                                            <span>{revealPage ? "Reveal" : `Clue ${cluePage + 1} of ${totalHints}`}</span>
                                            <button type="button" aria-label="Next clue" disabled={revealPage} onClick={() => setCluePage(p => p + 1)}>›</button>
                                        </div></div>
                                        <div className="clue-dots" aria-hidden="true">{Array.from({length: totalHints + 1}, (_, i) => <span key={i} className={i === cluePage ? "active" : ""} />)}</div>
                                        {!totalHints && <p>No clues available for this stop.</p>}
                                        {revealPage ? <RevealCard finalStop={activeIndex === locations.length - 1}
                                            onKeepLooking={returnToClue} onMapTap={closeHuntPanel}
                                            onConfirm={() => completeStop({ skip: true })} /> :
                                            <p>{cluePage < visibleHints ? localizeClue(activeLocation.clues.filter(Boolean)[cluePage], unit) : `Unlock within ${formatDistance([1200, 400, 120][cluePage] ?? 120, unit)}.`}</p>}
                                        {activeLocation.final_nudge && cluePage + 1 === totalHints && visibleHints >= totalHints && (
                                            <div className="final-nudge">
                                                <button type="button" className="nudge-toggle" onClick={() => setShowNudge(v => !v)}>
                                                    {showNudge ? "Hide final nudge" : "Need a final nudge?"}
                                                </button>
                                                {showNudge && <p className="nudge-text">{localizeClue(activeLocation.final_nudge, unit)}</p>}
                                            </div>
                                        )}
                                        {isNear && (!revealPage || !totalHints) && <button className="primary-button" type="button" onClick={() => completeStop()}>Press to reveal location details</button>}
                                    </section>

                                </>
                            )}
                            {notice && <p ref={panelNotice} className="notice" role="status">{notice}</p>}
                        </div>
                    )}
                </aside>

                <section className="map-panel" aria-label="Hunt map">
                    <MapContainer center={center ?? [0, 0]} zoom={center ? 14 : 1} scrollWheelZoom>
                        {mapTapHandlers && <MapTap handlers={mapTapHandlers} />}
                        <TileLayer
                            attribution={'&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
                                + ' | <a href="https://docs.google.com/presentation/d/17tfWwRug8U32i0TLUFIHNbNAzagNj_vN9t6MdwvAA4s/edit?slide=id.p#slide=id.p" target="_blank" rel="noopener noreferrer">Origin Story</a>'
                                + ' | <a href="https://adadevelopersacademy.org" target="_blank" rel="noopener noreferrer">Designed at ADA</a>'}
                            url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
                        />
                        <MapRecenter
                            position={center}
                            routeCoordinates={routeCoordinates}
                            focusPoints={focusPoints}
                            focusKey={focusKey}
                        />
                        <MapLocate position={playerPosition} tick={locateTick} onLocate={() => locateMe()} />
                        <MapRouteBounds routeCoordinates={routeCoordinates} />
                        {(routeCoordinates || locations.length > 0) && (
                            <FootprintTrail
                                player={playerPosition || startPosition}
                                destination={destinationPosition}
                                routeCoordinates={routeCoordinates}
                                locations={locations}
                                visited={visited}
                                start={startPosition}
                                activeIndex={activeIndex}
                            />
                        )}
                        {destinationPosition && (
                            <Marker eventHandlers={mapTapHandlers} position={destinationPosition} icon={stopIcon(locations.length > visited.length ? "Upcoming" : "Current")}>
                                <Tooltip>Destination</Tooltip>
                            </Marker>
                        )}
                        {playerPosition && (
                            <Marker eventHandlers={mapTapHandlers} position={playerPosition} icon={playerIcon} zIndexOffset={1000}>
                                <Tooltip>You are here</Tooltip>
                            </Marker>
                        )}
                        <SearchZones locations={locations} visited={visited} activeIndex={activeIndex} routeCoordinates={routeCoordinates} />
                        {locations.map((location, index) => {
                            if (visited.includes(index)) {
                                return (
                                    <Marker
                                        eventHandlers={mapTapHandlers}
                                        key={location.id ?? `${location.latitude}-${location.longitude}`}
                                        position={[location.latitude, location.longitude]}
                                        icon={stopIcon("Found", index + 1)}
                                    >
                                        <Tooltip>{location.name}</Tooltip>
                                        <Popup><StopStory location={location} /></Popup>
                                    </Marker>
                                );
                            }
                            const zoneCenter = offsetSearchZone(locations, index, routeCoordinates);
                            return (
                                <Marker
                                    eventHandlers={mapTapHandlers}
                                    key={`zone-${location.id ?? index}`}
                                    position={zoneCenter}
                                    icon={stopIcon(index === activeIndex ? "Current" : "Upcoming", index + 1)}
                                >
                                    <Tooltip direction="top">Search zone {index + 1}</Tooltip>
                                </Marker>
                            );
                        })}
                    </MapContainer>
                    {notice && !panelOpen && <p className="map-notice notice" role="status">{notice}</p>}

                </section>
            </section>

            {phase === "setup" && (busy || restoring) && (
                <div className="hunt-loading-pill" role="status" aria-live="polite">
                    {restoring ? "Restoring hunt…" : expansionMiles == null ? "Creating game…" : `Creating ${expansionMiles} mile game…`}
                </div>
            )}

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
                            ref={closeHelp}
                            className="modal-close"
                            type="button"
                            aria-label="Close how to play"
                            onClick={() => setShowHowToPlay(false)}
                        >
                            ×
                        </button>
                        <h2 id="how-to-title">How to play</h2>
                        <ol>
                            <li>Your hunt starts at your current location.</li>
                            <li>Optionally add a destination to play along a walking route.</li>
                            <li>Choose a theme, roam radius or destination, and number of stops. Clues unlock as you approach.</li>
                            <li>Get within 25 feet to find a stop. If GPS drifts, confirm within 50 feet.</li>
                        </ol>
                    </section>
                </div>
            )}
        </main>
    );
}

export default App;
