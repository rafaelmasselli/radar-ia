import type { RadarBackend } from "../core/ports.js";
import { logger } from "../logger.js";
import type { MainWindow } from "./MainWindow.js";
import type { TrayActions } from "./TrayController.js";

export interface StartOptions {
  /** Start minimized to the tray. */
  readonly hidden: boolean;
}

/** Application use cases, shared by the tray, the menu and the single-instance handler. */
export class RadarApp implements TrayActions {
  constructor(
    private readonly window: MainWindow,
    private readonly backend: RadarBackend,
    private readonly exit: () => void,
  ) {}

  start({ hidden }: StartOptions): void {
    if (hidden) void this.window.open();
    else this.window.show();
  }

  showWindow(): void {
    this.window.show();
  }

  toggleWindow(): void {
    this.window.toggle();
  }

  fetchNow(): void {
    this.backend.triggerFetch().catch((error: unknown) => {
      logger.error("manual fetch failed", error);
    });
  }

  quit(): void {
    this.window.prepareToQuit();
    this.exit();
  }
}
