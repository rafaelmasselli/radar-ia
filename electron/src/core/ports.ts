/**
 * Contracts between the app and the outside world. UI classes (ui/) depend on
 * these abstractions, never on the concrete implementations (infra/).
 */

/** The local Radar server (radar_app.py). */
export interface RadarBackend {
  /** Whether the server is up and answering. */
  isAlive(): Promise<boolean>;
  /** Makes sure the server is up, starting its service if needed. Resolves to success. */
  ensureRunning(): Promise<boolean>;
  /** Asks the server to poll every news source right now. */
  triggerFetch(): Promise<void>;
}

/** System service manager (e.g. the systemd user instance). */
export interface ServiceManager {
  start(unit: string): Promise<void>;
}

/** Launching the app together with the user session. */
export interface Autostart {
  isEnabled(): boolean;
  enable(): void;
  disable(): void;
}

/** Window position and size, persisted between runs. */
export interface WindowBounds {
  readonly x?: number;
  readonly y?: number;
  readonly width: number;
  readonly height: number;
  readonly maximized: boolean;
}

export interface WindowStateStore {
  load(): WindowBounds;
  save(bounds: WindowBounds): void;
}

/** Page zoom factor (1 = 100%), persisted between runs. */
export interface ZoomStore {
  load(): number;
  save(factor: number): void;
}

/** Anything that displays the unread count (tray tooltip, taskbar badge). */
export interface UnreadSink {
  setUnread(count: number): void;
}

/** Opens a URL outside the app, in the default browser. */
export type ExternalOpener = (url: string) => void | Promise<void>;
