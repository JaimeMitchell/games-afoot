import test from "node:test";
import assert from "node:assert/strict";
import { rankPlaces, searchQuery } from "../src/placeSearch.mjs";

test("full community center query matches abbreviated names and rejects generic matches", () => {
    const query = "lesbian gay bisexual center new york, ny";
    assert.equal(searchQuery(query), "LGBT center new york, ny");
    const center = { label: "NYC LGBT Community Center, Manhattan, New York" };
    const garden = { label: "Charles Gay Center, Sunken Garden Loop, New York" };
    assert.deepEqual(rankPlaces(query, [garden, center]), [center]);
});

test("nearer matches win ties without removing distant results or distinct branches", () => {
    const far = { label: "Dance Academy", latitude: 52 };
    const near = { label: "Dance Academy", latitude: 41 };
    assert.deepEqual(rankPlaces("dance academy", [far, near, near], p => p.latitude - 40), [near, far]);
});

test("an explicit city outweighs proximity and accents do not hide matches", () => {
    const far = { label: "Café Central, Paris" };
    const near = { label: "Cafe Central, Miami" };
    assert.deepEqual(rankPlaces("Cafe Central Paris", [near, far], p => p === near ? 1 : 9000), [far, near]);
});

test("street addresses still work with abbreviated street types", () => {
    const address = { label: "10 W Main Rd, London" };
    assert.deepEqual(rankPlaces("10 West Main Road London", [address]), [address]);
});

test("an obsolete response cannot overwrite newer suggestions even if JSON finishes late", async t => {
    const { suggestions } = await import("../src/placeSearch.mjs");
    let finish;
    const delayed = new Promise(resolve => { finish = resolve; });
    t.mock.method(globalThis, "fetch", async (url, {signal}) => {
        assert.ok(url.startsWith("/api/geocode?"));
        assert.ok(signal instanceof AbortSignal);
        return {ok: true, json: () => url.includes("old") ? delayed : {matches: ["new"]}};
    });
    const controller = new AbortController();
    const old = suggestions("/api", "old", controller.signal);
    controller.abort();
    const current = await suggestions("/api", "new", new AbortController().signal);
    finish({matches: ["old"]});
    assert.equal(await old, null);
    assert.deepEqual(current, ["new"]);
});
