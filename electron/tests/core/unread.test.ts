import assert from "node:assert/strict";
import { describe, it } from "node:test";

import type { UnreadSink } from "../../src/core/ports.js";
import { UnreadBroadcaster, parseUnreadCount } from "../../src/core/unread.js";

describe("parseUnreadCount", () => {
  it("reads the count prefixed to the title", () => {
    assert.equal(parseUnreadCount("(12) Radar IA"), 12);
  });

  it("returns zero when there is no prefix", () => {
    assert.equal(parseUnreadCount("Radar IA"), 0);
  });

  it("ignores numbers that are not a leading prefix", () => {
    assert.equal(parseUnreadCount("Radar IA (3)"), 0);
  });
});

describe("UnreadBroadcaster", () => {
  it("forwards the count to every sink", () => {
    const received: number[] = [];
    const sink: UnreadSink = { setUnread: (count) => received.push(count) };
    const broadcaster = new UnreadBroadcaster();
    broadcaster.add(sink);
    broadcaster.add({ setUnread: (count) => received.push(count * 10) });

    broadcaster.setUnread(4);

    assert.deepEqual(received, [4, 40]);
  });
});
