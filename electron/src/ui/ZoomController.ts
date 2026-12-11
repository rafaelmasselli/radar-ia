import type { WebContents } from "electron";

import type { ZoomStore } from "../core/ports.js";
import { nextZoom, zoomShortcut, type ZoomAction } from "../core/zoom.js";
import { logger } from "../logger.js";

/**
 * Page zoom for the Radar window. Handles Ctrl+= / Ctrl+- / Ctrl+0 and Ctrl+wheel
 * itself (Electron does neither out of the box on US layouts) and remembers the
 * chosen level between launches.
 */
export class ZoomController {
  private factor: number;
  private page: WebContents | null = null;

  constructor(private readonly store: ZoomStore) {
    this.factor = store.load();
  }

  /** Starts handling zoom for a window's page; the saved level is applied on every load. */
  attach(page: WebContents): void {
    this.page = page;
    page.on("did-finish-load", () => {
      page.setZoomFactor(this.factor);
    });
    page.on("zoom-changed", (_event, direction) => {
      this.apply(direction);
    });
    page.on("before-input-event", (event, input) => {
      const action = zoomShortcut(input);
      if (!action) return;
      // Also stops the matching menu accelerator, so one key press is one step.
      event.preventDefault();
      this.apply(action);
    });
  }

  apply(action: ZoomAction): void {
    this.factor = nextZoom(this.factor, action);
    if (this.page && !this.page.isDestroyed()) this.page.setZoomFactor(this.factor);
    try {
      this.store.save(this.factor);
    } catch (error) {
      logger.warn("could not save the zoom level", error);
    }
  }
}
