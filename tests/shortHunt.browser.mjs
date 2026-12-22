import assert from "node:assert/strict";
import { chromium } from "playwright-core";

const browser = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : { channel: "chrome" });
try {
    for (const choice of ["Start with 5 stops", "Expand walking distance", "Search again"]) {
        const page = await browser.newPage({
            permissions: ["geolocation"],
            geolocation: { latitude: 10, longitude: 20 },
            viewport: { width: choice === "Search again" ? 1200 : 390, height: 840 },
        });
        page.setDefaultTimeout(5000);
        const requests = [];
        const searches = [];
        const deleted = [];
        let completed = false;
        await page.route("**/api/**", async route => {
            const request = route.request();
            if (request.method() === "DELETE") {
                deleted.push(request.url().split("/").pop());
                return route.fulfill({ json: {} });
            }
            if (request.url().endsWith("/hunts")) {
                requests.push(request.postDataJSON());
                return route.fulfill({ json: { id: requests.length } });
            }
            const count = requests.length === 1 ? 5 : 6;
            if (request.url().endsWith("/generate_locations")) {
                searches.push(request.postDataJSON());
                return route.fulfill({ json: { status: count === 5 ? "short" : "ready", available: count, requested: 6 } });
            }
            const stops = Array.from({ length: count }, (_, id) => ({
                id, name: "Test " + id, latitude: 10.001 + id / 1000, longitude: 20, clues: ["a", "b", "c"],
            }));
            if (request.url().endsWith("/locations")) return route.fulfill({ json: stops });
            if (request.url().endsWith("/progress") && request.method() === "GET") {
                return route.fulfill({ json: {
                    hunt: { ...requests.at(-1), id: requests.length }, stops,
                    progress: completed ? {
                        current_stop_index: count, completed_stop_ids: stops.map(stop => stop.id),
                        is_complete: true, score: count * 100, unlocked_clue_level: 1,
                    } : { current_stop_index: 1, completed_stop_ids: [0], score: 100, unlocked_clue_level: 2 },
                } });
            }
            return route.fulfill({ json: {} });
        });
        await page.goto(process.env.TEST_URL || "http://127.0.0.1:5173", {waitUntil: "domcontentloaded"});
        const toggle = page.locator(".panel-toggle");
        await toggle.waitFor({state:"attached"});
        if (await toggle.isVisible()) await toggle.click();
        await page.locator("#stops").selectOption("6");
        await page.locator('button[type="submit"]').click();
        await page.getByText("We found 5 great stops for your theme.").waitFor();
        assert.equal(await page.evaluate(() => localStorage.getItem("activeHuntId")), null);
        await page.getByRole("button", {name: choice}).click();
        await page.waitForFunction(() => localStorage.getItem("activeHuntId"));
        const accepted = choice.startsWith("Start");
        assert.deepEqual(deleted, accepted ? [] : ["1"]);
        assert.equal(requests.length, accepted ? 1 : 2);
        assert.equal(requests.at(-1).distance, choice.startsWith("Expand") ? "2" : "1");
        assert.equal(searches.at(-1).expanded, choice.startsWith("Expand"));
        if (!accepted) assert.equal(searches.at(-1).previous_names.length, 5);
        await page.reload({ waitUntil: "domcontentloaded" });
        await page.locator('[aria-label="1 of ' + (accepted ? 5 : 6) + ' stops complete"]').waitFor({ state: "attached" });
        assert.equal(searches.length, requests.length);
        if (accepted) {
            completed = true;
            await page.reload({ waitUntil: "domcontentloaded" });
            await page.getByText("Hunt complete").waitFor();
            assert.equal(await page.locator(".score-card strong").textContent(), "500");
        } else if (await toggle.isVisible()) await toggle.click();
        await page.getByRole("button", {name: "End Hunt"}).click();
        await page.waitForFunction(() => !localStorage.getItem("activeHuntId"));
        assert.equal(deleted.at(-1), String(requests.length));
        assert.equal(await page.evaluate(() => localStorage.getItem("activeHuntRoute")), null);
        console.log("Passed", choice);
        await page.close();
    }
} finally {
    await browser.close();
}
