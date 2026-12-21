// Expand common differences between typed names and map labels.
export function searchQuery(value) {
    return value.trim().replace(/\s+/g, " ")
        .replace(/\blesbian[\s,]+gay[\s,]+bisexual(?:[\s,]+(?:and\s+)?transgender)?\b/gi, "LGBT");
}

function tokens(text) {
    return searchQuery(text).normalize("NFD").replace(/\p{M}/gu, "")
        .toLowerCase().match(/[\p{L}\p{N}]+/gu) || [];
}

export function rankPlaces(query, places, distanceFrom) {
    const terms = tokens(query).filter(word => word.length > 2);
    const isStreetAddress = /\d/.test(query);
    const seen = new Set();
    const ranked = [];
    for (const place of places) {
        const key = JSON.stringify([place.label, place.latitude, place.longitude]);
        if (seen.has(key)) continue;
        seen.add(key);
        const words = tokens(place.label);
        const matches = term => words.some(word => word.startsWith(term));
        const hits = terms.filter(matches).length;
        // Avoid suggesting places that match only the city or generic category.
        if (!isStreetAddress && terms.length >= 3 && !matches(terms[0]) && terms[0] !== "the") continue;
        if (!isStreetAddress && terms.length >= 3 && hits < terms.length * 2 / 3) continue;
        const distance = distanceFrom?.(place);
        ranked.push({ place, hits, distance });
    }
    return ranked.sort((a, b) => b.hits - a.hits || (a.distance ?? 0) - (b.distance ?? 0))
        .slice(0, 5).map(item => item.place);
}

// An aborted response can still finish parsing after the next keystroke.
export async function suggestions(base, query, signal) {
    const params = new URLSearchParams({ q: searchQuery(query), suggest: "1" });
    const response = await fetch(base + "/geocode?" + params, { signal });
    if (!response.ok) throw new Error("Suggestions unavailable");
    const data = await response.json();
    if (signal.aborted) return null;
    return data.matches;
}
