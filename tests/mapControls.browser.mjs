// Run after npm run build. Use WEBKIT_PATH or CHROME_PATH for a local browser binary.
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { chromium, webkit } from "playwright-core";

const origin = "https://hunt.test";
const hunt = { id: 23, start_latitude: 41.93, start_longitude: -74, game_type: "Hidden History", distance: 1, num_sites: 2 };
const stops = [0, 1].map(id => ({
    id, name: "Hall " + id, latitude: 41.93 + id / 100, longitude: -74,
    clues: ["Where did the traveling musicians perform?", "Look for a clock.", "For years my walls held paintings and my floors held sculptures. Now a curtain rises where the pictures hung, and musicians tune their instruments beneath a painted ceiling. Which building in the heart of town traded its galleries for applause?"],
    final_nudge: "Look closely at the clock over the courtyard.",
}));

async function loadHunt(browser, mobile) {
    const page = await browser.newPage({
        viewport: mobile ? { width: 390, height: 844 } : { width: 1728, height: 980 },
        isMobile: mobile, hasTouch: mobile,
    });
    page.setDefaultTimeout(4000);
    await page.route("**/*", route => {
        const url = new URL(route.request().url());
        if (url.origin !== origin) return route.abort();
        if (url.pathname.startsWith("/api/")) return route.fulfill({
            json: { hunt, stops, progress: { completed_stop_ids: [], current_stop_index: 0, score: 0, unlocked_clue_level: 3 } },
        });
        const path = "dist" + (url.pathname === "/" ? "/index.html" : url.pathname);
        return existsSync(path) ? route.fulfill({ path }) : route.abort();
    });
    await page.addInitScript(() => {
        if (location.search === "?setup") localStorage.removeItem("activeHuntId");
        else localStorage.setItem("activeHuntId", "23");
        localStorage.setItem("activeHuntStartedAt", JSON.stringify({id: "23", at: Date.now() - 3700000}));
        Object.defineProperty(navigator, "geolocation", {value: {
            getCurrentPosition(callback) {
                callback({ coords: { latitude: 41.93, longitude: -74, accuracy: 5 } });
            },
            watchPosition(callback) {
                this.getCurrentPosition(callback);
                return 1;
            },
            clearWatch() {},
        }});
    });
    await page.goto(origin);
    await page.locator(".active-hunt-panel .expanded").waitFor();
    await page.evaluate(() => document.fonts.ready);
    return page;
}

async function visibleControls(page, selectors) {
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const issues = await page.evaluate(selectors => {
        const { offsetLeft: x, offsetTop: y, width, height } = visualViewport;
        const issues = [];
        for (const selector of selectors) {
            const node = document.querySelector(selector);
            const box = node.getBoundingClientRect();
            const { left, top, right, bottom } = box;
            if (left < x - 1 || right > x + width + 1 || top < y - 1 || bottom > y + height + 1 || !box.width || !box.height)
                issues.push([selector, [left, top, right, bottom], [x, y, width, height]]);
            else if (!node.contains(document.elementFromPoint((left + right) / 2, (top + bottom) / 2)))
                issues.push([selector, "covered"]);
        }
        return issues;
    }, selectors);
    assert.deepEqual(issues, []);
}

const toolbar = [".panel-toggle", ".unit-toggle", ".timer-toggle", ".clock-out"];
const mapButtons = [".leaflet-control-zoom-in", ".leaflet-control-zoom-out", ".locate-button"];
for (const [engine, executablePath] of [[webkit, process.env.WEBKIT_PATH], [chromium, process.env.CHROME_PATH]]) {
    const browser = await engine.launch({executablePath, timeout: 12000});
    try {
        const desktop = await loadHunt(browser, false);
        await visibleControls(desktop, [...toolbar, ...mapButtons]);
        const gesture = await desktop.evaluate(() => {
            function pinch(target, type, scale) {
                const e = new MouseEvent(type, { bubbles: true, cancelable: true, clientX: 880, clientY: 430 });
                Object.defineProperty(e, "scale", { value: scale });
                target.dispatchEvent(e);
                return e.defaultPrevented;
            }
            const canvas = document.querySelector(".leaflet-container");
            return [
                pinch(document.querySelector(".panel-toggle"), "gesturestart", 1),
                pinch(canvas, "gesturestart", 1),
                pinch(canvas, "gesturechange", 0.5),
                pinch(canvas, "gestureend", 0.5),
            ];
        });
        assert.deepEqual(gesture, [false, true, true, true]);
        // Reproduce a panned Safari visual viewport without changing the layout viewport.
        await desktop.evaluate(() => {
            for (const [key, value] of Object.entries({width: 560, height: 310, offsetLeft: 620, offsetTop: 230, scale: 3})) {
                Object.defineProperty(visualViewport, key, {value, configurable: true});
            }
            visualViewport.dispatchEvent(new Event("resize"));
            visualViewport.dispatchEvent(new Event("scroll"));
        });
        await visibleControls(desktop, [...toolbar, ...mapButtons]);
        await desktop.evaluate(() => {
            for (const key of ["width", "height", "offsetLeft", "offsetTop", "scale"]) delete visualViewport[key];
            window.dispatchEvent(new Event("pageshow"));
        });
        await visibleControls(desktop, [...toolbar, ...mapButtons]);
        assert.equal((await desktop.locator(".app-shell").boundingBox()).width, 1728);
        await desktop.reload();
        await desktop.locator(".active-hunt-panel .expanded").waitFor();
        await visibleControls(desktop, [...toolbar, ...mapButtons]);
        await desktop.setViewportSize({width: 3456, height: 1960});
        await visibleControls(desktop, [...toolbar, ...mapButtons]);
        assert.ok((await desktop.locator(".panel-toggle").boundingBox()).height >= 60);
        await desktop.goto(origin + "/?setup");
        await desktop.locator('.setup-wizard button[type="submit"]').click();
        await desktop.locator(".wizard-options button").first().waitFor();
        await visibleControls(desktop, [".unit-toggle", ".wizard-options button", ...mapButtons]);
        assert.ok((await desktop.locator(".wizard-options button").first().boundingBox()).height >= 75);
        // All external requests, including map directions, are blocked here.
        // A verified distance must still permit starting the saved game.
        await desktop.route("**/api/hunts", r => r.fulfill({ json: hunt }));
        await desktop.route("**/generate_locations", r => r.fulfill({ json: {
            status: "ready", requested: 2, available: 2, walking_distance_m: 1100,
        }}));
        await desktop.route("**/locations", r => r.fulfill({ json: stops }));
        await desktop.getByRole("button", { name: "Going the distance" }).click();
        await desktop.locator('.setup-wizard button[type="submit"]').click();
        await desktop.locator("#stops").selectOption("2");
        const generation = desktop.waitForRequest("**/generate_locations");
        await desktop.getByRole("button", { name: "Start hunt" }).click();
        const setup = (await generation).postDataJSON();
        assert.equal(setup.total_distance, true);
        assert.equal(setup.round_trip, true);
        await desktop.locator(".active-hunt-panel").waitFor();
        await desktop.close();
        const phone = await loadHunt(browser, true);
        assert.equal(await phone.locator('a[href*="wikipedia.org"]').count(), 0);
        await phone.locator('[aria-label="Next clue"]').click();
        await phone.locator('[aria-label="Next clue"]').click();
        await phone.locator(".nudge-toggle").click();
        for (const [width, height] of [[390,844], [844,390], [320,568], [568,320], [375,720], [390,844]]) {
            await phone.setViewportSize({width, height});
            await visibleControls(phone, [...toolbar, ...mapButtons]);
            await phone.locator(".single-clue .primary-button").scrollIntoViewIfNeeded();
            await visibleControls(phone, [...toolbar, ".single-clue .primary-button"]);
            await phone.locator(".panel-toggle").tap();
            await visibleControls(phone, [...toolbar, ...mapButtons]);
            await phone.locator(".leaflet-control-zoom-out").tap();
            await phone.locator(".panel-toggle").tap();
        }
        await phone.route("**/progress", route => route.fulfill({ json: {
            hunt, stops: [
                { ...stops[0], description: "Public account · https://en.wikipedia.org/?curid=123" },
                { ...stops[1], description: "https://example.net/?curid=555" },
            ],
            progress: { completed_stop_ids: [0, 1], current_stop_index: 1, score: 200, unlocked_clue_level: 3 },
        } }));
        await phone.reload();
        await phone.locator(".score-card").waitFor();
        assert.deepEqual(await phone.locator(".hunt-content a").evaluateAll(nodes => nodes.map(a => a.href)), [
            "https://en.wikipedia.org/?curid=123", "https://en.wikipedia.org/w/index.php?search=Hall%201",
        ]);
        await phone.close();
        console.log(engine.name(), "passed");
    } finally {
        await browser.close();
    }
}
