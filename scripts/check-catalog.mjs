import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

const manifest = JSON.parse(readFileSync("app/data/places.json", "utf8"));
const catalog = readFileSync("app/data/places.sqlite3");
if (createHash("sha256").update(catalog).digest("hex") !== manifest.sha256 || !manifest.profiles) {
    throw new Error("Catalog verification failed. Rebuild the public catalog before deployment.");
}
const community = JSON.parse(readFileSync("app/data/community_places.json", "utf8"));
for (const place of community) {
    if (!place.name || !Number.isFinite(place.latitude) || Math.abs(place.latitude) > 90 ||
        !Number.isFinite(place.longitude) || Math.abs(place.longitude) > 180 ||
        !place.accounts?.length || !place.accounts.every(account =>
            account.summary?.trim() && new URL(account.url).protocol === "https:")) {
        throw new Error(`Invalid community catalog entry for ${place.name}`);
    }
}
console.log(`Verified bundled place catalog, historical profiles and ${community.length} community sites.`);
