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

async function checkReveal(page) {
    const changes = [];
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    const wiki = "https://en.wikipedia.org/wiki/Meeting_House";
    const credit = "Adapted from Wikipedia contributors (CC BY-SA 4.0)";
    const hall = "https://en.wikipedia.org/?curid=123";
    const places = [
        { ...stops[1], id: 1, description: "A meeting house for local organizers. " + credit, story_url: wiki,
            clues: ["Whose meetings happened here?", "Look for the stone steps.", "Count the arched windows."] },
        { ...stops[0], id: 2, description: "An early concert hall. " + credit, story_url: hall },
        { ...stops[1], id: 3, name: "Hall 3", latitude: 41.95, description: "An old courthouse.",
            story_url: "https://archive.example.org/courthouse" },
    ];
    const progress = { completed_stop_ids: [], current_stop_index: 0, score: 0, unlocked_clue_level: 1 };
    await page.route("**/progress", route => {
        if (route.request().method() === "PATCH") {
            const change = route.request().postDataJSON();
            changes.push(change);
            Object.assign(progress, change);
            if (change.discovered_stop_id) {
                progress.completed_stop_ids.push(change.discovered_stop_id);
                progress.current_stop_index++;
            }
        }
        return route.fulfill({ json: { hunt: { ...hunt, num_sites: 3 }, stops: places, progress } });
    });
    await page.reload();
    const next = page.getByRole("button", { name: "Next clue" });
    const crack = page.getByRole("button", { name: "Crack the case" });
    const dialog = page.getByRole("dialog");
    const confirm = dialog.getByRole("button", { name: "Reveal & Move On" });
    const story = page.locator(".hunt-content .stop-story");
    const citation = story.locator(".story-citation");
    const icon = story.locator(".story-link img");
    const review = page.locator(".revealed-clues li");
    const panel = page.locator(".panel-toggle");
    const current = n => page.locator(`.current-pin img[src$="Current-0${n}.png"]`);
    await current(1).waitFor();
    for (let n = 1; n <= 3; n++) {
        await page.getByText(`Clue ${n} of 3`).waitFor();
        if (n > 1) assert.match(await page.locator(".single-clue p").innerText(), /Unlock within/);
        await next.click();
    }
    assert.equal(await page.locator(".clue-dots span").count(), 4);
    assert.ok(await page.locator(".clue-dots span:last-child.active").isVisible());
    assert.ok(await next.isDisabled());
    assert.equal(await story.count(), 0);
    assert.equal(await crack.locator("img").count(), 2);
    await crack.tap();
    await dialog.getByRole("button", { name: "Keep Looking" }).tap();
    await page.getByText("Clue 1 of 3").waitFor();
    assert.equal(await page.locator(".single-clue p").innerText(), places[0].clues[0]);
    assert.ok(await current(1).isVisible());
    assert.equal(await story.count(), 0);
    assert.deepEqual(changes, []);
    for (let n = 0; n < 3; n++) await next.click();
    await crack.tap();
    await page.touchscreen.tap(50, 760);
    await dialog.waitFor({ state: "hidden" });
    assert.equal(await panel.getAttribute("aria-expanded"), "false");
    await panel.tap();
    await page.getByText("Clue 1 of 3").waitFor();
    assert.deepEqual(changes, []);
    for (let n = 0; n < 3; n++) await next.click();
    await crack.tap();
    await page.keyboard.press("Escape");
    await dialog.waitFor({ state: "hidden" });
    await page.getByRole("button", { name: "Previous clue" }).tap();
    await page.getByText("Clue 3 of 3").waitFor();
    await page.locator(".single-clue").evaluate(card => {
        for (const [type, x] of [["touchstart", 220], ["touchend", 30]]) {
            const event = new Event(type, { bubbles: true });
            const point = { clientX: x, clientY: 100 };
            Object.assign(event, { touches: type === "touchstart" ? [point] : [], changedTouches: [point] });
            card.dispatchEvent(event);
        }
    });
    await crack.tap();
    await confirm.tap();
    await current(2).waitFor();
    assert.deepEqual(await review.allTextContents(), places[0].clues);
    assert.equal(await page.locator(".single-clue, .crack-case, .reveal-dialog").count(), 0);
    assert.equal(await story.locator("p").innerText(), "A meeting house for local organizers.");
    assert.equal(await icon.getAttribute("src"), "/brand/case/file.webp");
    assert.equal(await citation.innerText(), credit);
    assert.equal(await citation.getAttribute("href"), wiki);
    assert.equal(await citation.getAttribute("rel"), "noopener noreferrer");
    assert.equal(await citation.getAttribute("target"), "_blank");
    assert.equal(await citation.evaluate(a => getComputedStyle(a).textDecorationLine), "underline");
    await page.context().route(wiki, route => route.fulfill({ body: "Story" }));
    const popup = page.waitForEvent("popup");
    await citation.click();
    const tab = await popup;
    assert.equal(await tab.evaluate(() => window.opener), null);
    await tab.close();
    assert.ok(await current(2).isVisible());
    await page.touchscreen.tap(50, 760);
    await page.locator(".hunt-collapsed").waitFor();
    await panel.tap();
    await page.getByText("Clue 1 of 3").waitFor();
    assert.equal(await review.count(), 0);
    assert.equal(await story.count(), 0);
    assert.equal(changes.filter(c => c.discovered_stop_id).length, 1);
    await page.getByRole("button", { name: "Press to reveal location details" }).tap();
    await current(3).waitFor();
    assert.equal(await icon.getAttribute("src"), "/brand/case/story.webp");
    assert.equal(await story.locator(".story-link").getAttribute("href"), hall);
    assert.equal(await citation.innerText(), credit);
    assert.equal(await citation.getAttribute("href"), hall);
    await page.context().route(hall, route => route.fulfill({ body: "Hall story" }));
    const giftTab = page.waitForEvent("popup");
    await icon.tap();
    const article = await giftTab;
    await article.waitForURL(hall);
    assert.equal(await article.evaluate(() => window.opener), null);
    await article.close();
    assert.ok(await current(3).isVisible());
    assert.ok(await page.getByText("Clue 1 of 3").isVisible());
    for (let n = 0; n < 3; n++) await next.click();
    await crack.tap();
    await dialog.getByText(/finish the hunt/).waitFor();
    await confirm.tap();
    await page.getByText("Hunt complete").waitFor();
    assert.equal(await page.locator(".current-pin").count(), 0);
    assert.match(await story.first().innerText(), /old courthouse/);
    assert.equal(await citation.first().getAttribute("href"), places[2].story_url);
    assert.deepEqual(await review.allTextContents(), places[2].clues);
    assert.equal(await page.locator(".crack-case, .reveal-dialog").count(), 0);
    assert.equal(await story.locator("p").count(), 3);
    assert.deepEqual(await icon.evaluateAll(images => images.map(img => img.getAttribute("src"))),
        Array(3).fill("/brand/case/file.webp"));
    assert.equal(await page.locator(".score-card strong").innerText(), "100");
    await page.touchscreen.tap(50, 760);
    await page.locator(".hunt-collapsed").waitFor();
    await panel.tap();
    await page.getByText("Hunt complete").waitFor();
    assert.deepEqual(await review.allTextContents(), places[2].clues);
    await page.reload();
    await page.getByText("Hunt complete").waitFor();
    assert.equal(await citation.count(), 3);
    assert.equal(await icon.count(), 3);
    assert.deepEqual(changes.filter(c => c.discovered_stop_id), [
        { discovered_stop_id: 1, score: 0, unlocked_clue_level: 1, is_complete: false },
        { discovered_stop_id: 2, score: 100, unlocked_clue_level: 1, is_complete: false },
        { discovered_stop_id: 3, score: 100, unlocked_clue_level: 1, is_complete: true },
    ]);
    assert.deepEqual(errors, []);
}

for (const [engine, executablePath] of [[webkit, process.env.WEBKIT_PATH], [chromium, process.env.CHROME_PATH]]) {
    const browser = await engine.launch({executablePath, timeout: 12000});
    try {
        const desktop = await loadHunt(browser, false);
        await visibleControls(desktop, [...toolbar, ...mapButtons]);
        await desktop.locator(".leaflet-control-zoom-in").click();
        assert.equal(await desktop.locator(".panel-toggle").getAttribute("aria-expanded"), "true");
        await desktop.mouse.click(1400, 500);
        await desktop.locator(".hunt-collapsed").waitFor();
        await desktop.locator(".panel-toggle").click();
        await desktop.getByText("Clue 1 of 3").waitFor();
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
        await phone.getByRole("button", { name: "Next clue" }).tap();
        assert.equal(await phone.locator(".nudge-toggle").count(), 0);
        await phone.getByRole("button", { name: "Crack the case" }).tap();
        await phone.getByRole("button", { name: "Keep Looking" }).tap();
        await phone.getByText("Clue 3 of 3").waitFor();
        await phone.touchscreen.tap(50, 760);
        await phone.locator(".hunt-collapsed").waitFor();
        await phone.locator(".panel-toggle").tap();
        assert.equal(await phone.locator(".nudge-text").innerText(), stops[0].final_nudge);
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
        await phone.getByRole("button", { name: "Next clue" }).tap();
        await phone.getByRole("button", { name: "Crack the case" }).tap();
        await phone.getByRole("button", { name: "Reveal & Move On" }).tap();
        assert.deepEqual(await phone.locator(".revealed-clues li").allTextContents(), stops[0].clues);
        assert.equal(await phone.locator(".stop-story a, .stop-story img").count(), 0);
        await phone.getByRole("button", { name: "Continue to location 2" }).tap();
        await phone.getByText("Clue 1 of 3").waitFor();
        assert.equal(await phone.locator(".revealed-clues, .crack-case, .nudge-text").count(), 0);
        await phone.getByRole("button", { name: "Next clue" }).tap();
        assert.match(await phone.locator(".single-clue p").innerText(), /Unlock within/);
        await checkReveal(phone);
        await phone.route("**/progress", route => route.fulfill({ json: {
            hunt, stops: [
                { ...stops[0], story_url: "https://en.wikipedia.org/?curid=123" },
                { ...stops[1], description: "Old story · https://en.wikipedia.org/?curid=555", story_url: "javascript:alert(1)" },
            ],
            progress: { completed_stop_ids: [0, 1], current_stop_index: 1, score: 200, unlocked_clue_level: 3 },
        } }));
        await phone.reload();
        await phone.locator(".score-card").waitFor();
        assert.equal(await phone.locator(".stop-story").first().locator("a, img").count(), 0);
        assert.deepEqual(await phone.locator(".hunt-content .story-citation").evaluateAll(nodes => nodes.map(a => a.href)), [
            "https://en.wikipedia.org/?curid=123",
        ]);
        await phone.close();
        console.log(engine.name(), "passed");
    } finally {
        await browser.close();
    }
}
