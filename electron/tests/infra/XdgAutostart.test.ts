import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { after, describe, it } from "node:test";

import { XdgAutostart, autostartEntry, quoteExecArg } from "../../src/infra/XdgAutostart.js";

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "radar-autostart-"));
after(() => {
  fs.rmSync(tmp, { recursive: true, force: true });
});

describe("quoteExecArg", () => {
  it("leaves simple arguments untouched", () => {
    assert.equal(quoteExecArg("/opt/radar-ia/radar-ia"), "/opt/radar-ia/radar-ia");
  });

  it("quotes spaces and escapes reserved characters", () => {
    assert.equal(quoteExecArg("/home/me/My Apps/radar"), '"/home/me/My Apps/radar"');
    assert.equal(quoteExecArg('a"b$c'), '"a\\"b\\$c"');
  });
});

describe("autostartEntry", () => {
  it("builds the Exec line from the command", () => {
    const entry = autostartEntry(["/opt/My App/radar-ia", "--hidden"]);
    assert.match(entry, /^Exec="\/opt\/My App\/radar-ia" --hidden$/m);
  });
});

describe("XdgAutostart", () => {
  it("creates and removes the desktop file", () => {
    const file = path.join(tmp, "autostart", "radar-ia.desktop");
    const autostart = new XdgAutostart(file, ["/usr/bin/radar-ia", "--hidden"]);
    assert.equal(autostart.isEnabled(), false);

    autostart.enable();
    assert.equal(autostart.isEnabled(), true);
    assert.match(fs.readFileSync(file, "utf8"), /Exec=\/usr\/bin\/radar-ia --hidden/);

    autostart.disable();
    assert.equal(autostart.isEnabled(), false);
  });
});
