import { execFile } from "node:child_process";
import { promisify } from "node:util";

import type { ServiceManager } from "../core/ports.js";

const execFileAsync = promisify(execFile);

/** Starts systemd user units (`systemctl --user start`). */
export class SystemdUserService implements ServiceManager {
  async start(unit: string): Promise<void> {
    await execFileAsync("systemctl", ["--user", "start", unit]);
  }
}
