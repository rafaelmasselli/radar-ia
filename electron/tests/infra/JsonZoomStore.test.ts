import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { after, describe, it } from "node:test";

import { DEFAULT_ZOOM, MAX_ZOOM } from "../../src/core/zoom.js";
import { JsonZoomStore } from "../../src/infra/JsonZoomStore.js";

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "radar-zoom-"));
after(() => {
  fs.rmSync(tmp, { recursive: true, force: true });
});

describe("JsonZoomStore", () => {
  it("round-trips the factor through disk", () => {
    const store = new JsonZoomStore(path.join(tmp, "nested", "zoom.json"));
    store.save(1.5);
    assert.equal(store.load(), 1.5);
  });

  it("returns the default for a missing, corrupt or malformed file", () => {
    assert.equal(new JsonZoomStore(path.join(tmp, "missing.json")).load(), DEFAULT_ZOOM);
    const corrupt = path.join(tmp, "corrupt.json");
    fs.writeFileSync(corrupt, "{not json");
    assert.equal(new JsonZoomStore(corrupt).load(), DEFAULT_ZOOM);
    const wrongType = path.join(tmp, "wrong-type.json");
    fs.writeFileSync(wrongType, JSON.stringify({ factor: "big" }));
    assert.equal(new JsonZoomStore(wrongType).load(), DEFAULT_ZOOM);
  });

  it("clamps a factor edited out of range by hand", () => {
    const file = path.join(tmp, "huge.json");
    fs.writeFileSync(file, JSON.stringify({ factor: 40 }));
    assert.equal(new JsonZoomStore(file).load(), MAX_ZOOM);
  });
});
