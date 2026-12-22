import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

const manifest = JSON.parse(readFileSync("app/data/places.json", "utf8"));
const catalog = readFileSync("app/data/places.sqlite3");
if (createHash("sha256").update(catalog).digest("hex") !== manifest.sha256 || !manifest.profiles) {
    throw new Error("Catalog verification failed. Rebuild the public catalog before deployment.");
}
console.log("Verified bundled place catalog and historical profiles.");
