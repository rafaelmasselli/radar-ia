import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  DEFAULT_ZOOM,
  MAX_ZOOM,
  MIN_ZOOM,
  nextZoom,
  sanitizeZoom,
  zoomShortcut,
  type KeyInput,
} from "../../src/core/zoom.js";

function key(overrides: Partial<KeyInput>): KeyInput {
  return { type: "keyDown", key: "", code: "", control: true, alt: false, ...overrides };
}

describe("nextZoom", () => {
  it("steps through the preset levels", () => {
    assert.equal(nextZoom(1, "in"), 1.1);
    assert.equal(nextZoom(1.1, "in"), 1.25);
    assert.equal(nextZoom(1.25, "out"), 1.1);
  });

  it("snaps an off-grid factor to the neighbouring level", () => {
    assert.equal(nextZoom(1.3, "in"), 1.5);
    assert.equal(nextZoom(1.3, "out"), 1.25);
  });

  it("tolerates floating point noise from storage", () => {
    assert.equal(nextZoom(1.2500000001, "in"), 1.5);
    assert.equal(nextZoom(1.2499999999, "out"), 1.1);
  });

  it("stays put at either end", () => {
    assert.equal(nextZoom(MAX_ZOOM, "in"), MAX_ZOOM);
    assert.equal(nextZoom(MIN_ZOOM, "out"), MIN_ZOOM);
  });

  it("resets to the default", () => {
    assert.equal(nextZoom(2, "reset"), DEFAULT_ZOOM);
  });
});

describe("sanitizeZoom", () => {
  it("keeps a valid factor", () => {
    assert.equal(sanitizeZoom(1.25), 1.25);
  });

  it("clamps out-of-range factors", () => {
    assert.equal(sanitizeZoom(10), MAX_ZOOM);
    assert.equal(sanitizeZoom(0.1), MIN_ZOOM);
  });

  it("falls back to the default for anything that is not a finite number", () => {
    for (const value of [undefined, null, "1.5", Number.NaN, Infinity, {}]) {
      assert.equal(sanitizeZoom(value), DEFAULT_ZOOM);
    }
  });
});

describe("zoomShortcut", () => {
  it("zooms in with Ctrl+=, Ctrl++ and the numpad plus", () => {
    assert.equal(zoomShortcut(key({ key: "=", code: "Equal" })), "in");
    assert.equal(zoomShortcut(key({ key: "+", code: "Equal" })), "in");
    assert.equal(zoomShortcut(key({ key: "+", code: "NumpadAdd" })), "in");
  });

  it("zooms out with Ctrl+- and the numpad minus", () => {
    assert.equal(zoomShortcut(key({ key: "-", code: "Minus" })), "out");
    assert.equal(zoomShortcut(key({ key: "-", code: "NumpadSubtract" })), "out");
  });

  it("resets with Ctrl+0", () => {
    assert.equal(zoomShortcut(key({ key: "0", code: "Digit0" })), "reset");
  });

  it("ignores key releases, other keys and other modifier combinations", () => {
    assert.equal(zoomShortcut(key({ type: "keyUp", key: "=" })), null);
    assert.equal(zoomShortcut(key({ key: "=", control: false })), null);
    assert.equal(zoomShortcut(key({ key: "=", alt: true })), null);
    assert.equal(zoomShortcut(key({ key: "r", code: "KeyR" })), null);
  });
});
