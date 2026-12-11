import os from "node:os";
import path from "node:path";

export interface AppConfig {
  /** Base URL of the local Radar server. */
  readonly origin: string;
  /** systemd user unit that runs the server. */
  readonly serviceName: string;
  readonly iconPath: string;
  readonly offlinePagePath: string;
  readonly autostartFile: string;
  readonly windowStateFile: string;
  readonly zoomFile: string;
}

/**
 * Builds the app configuration.
 * @param appRoot packaged app folder (app.getAppPath())
 * @param userDataDir per-user data folder (app.getPath("userData"))
 */
export function createConfig(appRoot: string, userDataDir: string): AppConfig {
  return Object.freeze({
    origin: "http://127.0.0.1:18795",
    serviceName: "radar-ia.service",
    iconPath: path.join(appRoot, "assets", "radar-ia.png"),
    offlinePagePath: path.join(appRoot, "assets", "offline.html"),
    autostartFile: path.join(os.homedir(), ".config", "autostart", "radar-ia.desktop"),
    windowStateFile: path.join(userDataDir, "window-state.json"),
    zoomFile: path.join(userDataDir, "zoom.json"),
  });
}
