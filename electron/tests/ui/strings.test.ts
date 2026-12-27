import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { unreadTooltip } from "../../src/ui/strings.js";

describe("unreadTooltip", () => {
  it("shows only the app name when everything is read", () => {
    assert.equal(unreadTooltip(0), "Radar IA");
  });

  it("uses singular and plural forms", () => {
    assert.equal(unreadTooltip(1), "Radar IA · 1 não lida");
    assert.equal(unreadTooltip(7), "Radar IA · 7 não lidas");
  });
});
