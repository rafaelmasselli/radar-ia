import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { after, describe, it } from "node:test";

import {
  DEFAULT_BOUNDS,
  JsonWindowStateStore,
  sanitizeBounds,
} from "../../src/infra/JsonWindowStateStore.js";

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "radar-window-"));
after(() => {
  fs.rmSync(tmp, { recursive: true, force: true });
});

describe("sanitizeBounds", () => {
  it("keeps valid values", () => {
    const bounds = { x: 10, y: 20, width: 1200, height: 800, maximized: true };
    assert.deepEqual(sanitizeBounds(bounds), bounds);
  });

  it("drops a partial position and replaces tiny or invalid sizes", () => {
    assert.deepEqual(sanitizeBounds({ x: 10, width: 50, height: "big", maximized: "yes" }), {
      width: DEFAULT_BOUNDS.width,
      height: DEFAULT_BOUNDS.height,
      maximized: false,
    });
  });

  it("falls back to the default for non-objects", () => {
    assert.equal(sanitizeBounds(null), DEFAULT_BOUNDS);
    assert.equal(sanitizeBounds("oops"), DEFAULT_BOUNDS);
  });
});

describe("JsonWindowStateStore", () => {
  it("round-trips the bounds through disk", () => {
    const store = new JsonWindowStateStore(path.join(tmp, "nested", "state.json"));
    const bounds = { x: 0, y: 0, width: 1500, height: 900, maximized: false };
    store.save(bounds);
    assert.deepEqual(store.load(), bounds);
  });

  it("returns the default for a missing or corrupt file", () => {
    assert.equal(new JsonWindowStateStore(path.join(tmp, "missing.json")).load(), DEFAULT_BOUNDS);
    const corrupt = path.join(tmp, "corrupt.json");
    fs.writeFileSync(corrupt, "{not json");
    assert.equal(new JsonWindowStateStore(corrupt).load(), DEFAULT_BOUNDS);
  });
});
