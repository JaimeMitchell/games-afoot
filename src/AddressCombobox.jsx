import { useEffect, useRef, useState } from "react";

import { rankPlaces, searchQuery } from "./placeSearch.mjs";

function toPlace({ properties: p, geometry }) {
    const [longitude, latitude] = geometry.coordinates;
    const street = [p.housenumber, p.street].filter(Boolean).join(" ");
    const parts = [p.name, street, p.district, p.city, p.state, p.postcode, p.country];
    return { label: [...new Set(parts.filter(Boolean))].join(", "), latitude, longitude };
}

export default function AddressCombobox({ id, value, onChange, onSelect, matches, onBlur, distanceFrom, formatDistance, ...props }) {
    const input = useRef(null);
    const distanceRef = useRef(distanceFrom);
    distanceRef.current = distanceFrom;
    const [search, setSearch] = useState("");
    const [options, setOptions] = useState([]);
    const [active, setActive] = useState(-1);
    const [status, setStatus] = useState("");
    const listId = id + "-suggestions";
    const open = options.length > 0;

    function close() {
        setSearch("");
        setOptions([]);
        setActive(-1);
        setStatus("");
    }

    useEffect(() => {
        if (!matches) return;
        close();
        setOptions(matches);
        input.current.focus();
    }, [matches]);

    useEffect(() => {
        if (search.length < 3 || search !== value.trim() || /^[\d+.,\s-]+$/.test(search)) return;
        const controller = new AbortController();
        const { signal } = controller;
        let deadline;
        const timer = setTimeout(async () => {
            setStatus("Searching…");
            deadline = setTimeout(() => {
                controller.abort();
                setStatus("Search timed out. Try a street address or coordinates.");
            }, 6000);
            try {
                const params = new URLSearchParams({ q: searchQuery(search), limit: 12 });
                const response = await fetch("https://photon.komoot.io/api/?" + params, { signal });
                if (!response.ok) throw new Error();
                const data = await response.json();
                if (signal.aborted) return;
                const places = data.features.map(toPlace).filter(p => p.label && Number.isFinite(p.latitude) && Number.isFinite(p.longitude));
                const ranked = rankPlaces(search, places, distanceRef.current);
                setOptions(ranked);
                setStatus(ranked.length ? "" : "No close matches. Try a street address or coordinates.");
            } catch {
                if (!signal.aborted) setStatus("Suggestions unavailable. You can still enter an address.");
            } finally {
                clearTimeout(deadline);
            }
        }, 300);
        return () => {
            clearTimeout(timer);
            clearTimeout(deadline);
            controller.abort();
        };
    }, [search, value]);

    useEffect(() => {
        if (active >= 0) document.getElementById(listId + active)?.scrollIntoView({ block: "nearest" });
    }, [active, listId]);

    function select(place) {
        close();
        onSelect(place);
    }

    function handleKey(event) {
        if (event.nativeEvent.isComposing) return;
        if (event.key === "Escape") {
            close();
        } else if (open && ["ArrowDown", "ArrowUp"].includes(event.key)) {
            event.preventDefault();
            const step = event.key === "ArrowDown" ? 1 : -1;
            setActive(index => index < 0 && step < 0 ? options.length - 1 : (index + step + options.length) % options.length);
        } else if (open && active >= 0 && event.key === "Enter") {
            event.preventDefault();
            select(options[active]);
        }
    }

    return <>
        <input {...props} id={id} ref={input} value={value} autoComplete="off"
            role="combobox" aria-autocomplete="list" aria-expanded={open}
            aria-controls={open ? listId : undefined}
            aria-activedescendant={active >= 0 ? listId + active : undefined}
            onKeyDown={handleKey}
            onChange={event => {
                close();
                setSearch(event.target.value.trim());
                onChange(event);
            }}
            onBlur={event => {
                close();
                onBlur?.(event);
            }}
        />
        {(open || status) && <div className="address-popup">
            {status && <div role="status">{status}</div>}
            {open && <ul id={listId} role="listbox" aria-label="Address suggestions">
                {options.map((place, index) => (
                    <li id={listId + index} key={index} role="option" aria-selected={index === active}
                        onMouseDown={event => event.preventDefault()} onClick={() => select(place)}>
                        {place.label}
                        {distanceFrom && <small style={{display: "block", color: "var(--signal)"}}>
                            {formatDistance(distanceFrom(place))} from start
                        </small>}
                    </li>
                ))}
            </ul>}
        </div>}
    </>;
}
