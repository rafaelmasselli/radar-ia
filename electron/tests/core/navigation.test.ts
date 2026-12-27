import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { NavigationPolicy } from "../../src/core/navigation.js";

const policy = new NavigationPolicy("http://127.0.0.1:18795");

describe("NavigationPolicy", () => {
  it("keeps Radar pages inside the window", () => {
    assert.deepEqual(policy.decide("http://127.0.0.1:18795/?view=ia"), { kind: "stay" });
  });

  it("sends web links to the default browser", () => {
    assert.deepEqual(policy.decide("https://example.com/news"), {
      kind: "open-external",
      url: "https://example.com/news",
    });
  });

  it("treats another port on the same host as external", () => {
    assert.equal(policy.isInternal("http://127.0.0.1:9999/"), false);
  });

  it("blocks non-web schemes and garbage", () => {
    assert.deepEqual(policy.decide("file:///etc/passwd"), { kind: "block" });
    assert.deepEqual(policy.decide("javascript:alert(1)"), { kind: "block" });
    assert.deepEqual(policy.decide("not a url"), { kind: "block" });
  });

  it("rejects an invalid origin", () => {
    assert.throws(() => new NavigationPolicy("nope"), /Invalid origin/);
  });
});
