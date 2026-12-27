import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { parseCli } from "../../src/core/cli.js";

describe("parseCli", () => {
  it("defaults to a visible window and no self-test", () => {
    assert.deepEqual(parseCli([]), { hidden: false, selftestOutput: null });
  });

  it("reads --hidden and --selftest=<file>", () => {
    assert.deepEqual(parseCli([".", "--hidden", "--selftest=shot.png"]), {
      hidden: true,
      selftestOutput: "shot.png",
    });
  });

  it("ignores an empty self-test path", () => {
    assert.equal(parseCli(["--selftest="]).selftestOutput, null);
  });
});
