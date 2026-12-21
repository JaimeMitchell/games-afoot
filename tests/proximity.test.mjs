import test from "node:test";
import assert from "node:assert/strict";
import { stopProximity } from "../src/proximity.mjs";

const ready = { isNear: true, isInGpsFallback: false };
const manual = { isNear: false, isInGpsFallback: true };
const locked = { isNear: false, isInGpsFallback: false };

test("arrival and ordinary confirmation include their outer boundaries", () => {
    assert.deepEqual(stopProximity(7.62, 4, true), ready);
    assert.deepEqual(stopProximity(7.621, 4, true), manual);
    assert.deepEqual(stopProximity(15.24, 4, true), manual);
    assert.deepEqual(stopProximity(15.241, 4, true), locked);
});

test("only poor accuracy extends confirmation, never automatic arrival", () => {
    assert.deepEqual(stopProximity(16, 12.19, true), locked);
    assert.deepEqual(stopProximity(16, 12.191, true), manual);
    assert.deepEqual(stopProximity(22.86, 30, true), manual);
    assert.deepEqual(stopProximity(22.861, 30, true), locked);
    assert.deepEqual(stopProximity(7.62, 30, true), ready);
});

test("a missing fix or invalid accuracy cannot unlock extra distance", () => {
    assert.deepEqual(stopProximity(0, 20, false), locked);
    assert.deepEqual(stopProximity(14, 20, false), locked);
    assert.deepEqual(stopProximity(Infinity, 20, true), locked);
    for (const accuracy of [undefined, null, NaN, Infinity]) {
        assert.deepEqual(stopProximity(18, accuracy, true), locked);
        assert.deepEqual(stopProximity(14, accuracy, true), manual);
    }
});
