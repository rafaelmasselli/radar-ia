import { Menu, Tray, nativeImage } from "electron";

import type { Autostart, UnreadSink } from "../core/ports.js";
import { logger } from "../logger.js";
import { strings, unreadTooltip } from "./strings.js";

/** What the tray can ask the app to do. */
export interface TrayActions {
  showWindow(): void;
  toggleWindow(): void;
  fetchNow(): void;
  quit(): void;
}

const TRAY_ICON_SIZE = 64;

/** System tray icon: click toggles the window, the menu holds the app-level actions. */
export class TrayController implements UnreadSink {
  private tray: Tray | null = null;

  constructor(
    private readonly iconPath: string,
    private readonly actions: TrayActions,
    private readonly autostart: Autostart,
  ) {}

  /** Creates the tray icon. Returns false when the desktop has no tray support. */
  create(): boolean {
    try {
      const icon = nativeImage
        .createFromPath(this.iconPath)
        .resize({ width: TRAY_ICON_SIZE, height: TRAY_ICON_SIZE });
      this.tray = new Tray(icon);
      this.tray.setToolTip(unreadTooltip(0));
      this.tray.on("click", () => {
        this.actions.toggleWindow();
      });
      this.refreshMenu();
      return true;
    } catch (error) {
      logger.warn("system tray unavailable", error);
      return false;
    }
  }

  setUnread(count: number): void {
    this.tray?.setToolTip(unreadTooltip(count));
  }

  private refreshMenu(): void {
    this.tray?.setContextMenu(
      Menu.buildFromTemplate([
        {
          label: strings.tray.open,
          click: () => {
            this.actions.showWindow();
          },
        },
        {
          label: strings.tray.fetchNow,
          click: () => {
            this.actions.fetchNow();
          },
        },
        { type: "separator" },
        {
          label: strings.tray.autostart,
          type: "checkbox",
          checked: this.autostart.isEnabled(),
          click: (item) => {
            this.setAutostart(item.checked);
          },
        },
        { type: "separator" },
        {
          label: strings.tray.quit,
          click: () => {
            this.actions.quit();
          },
        },
      ]),
    );
  }

  private setAutostart(enabled: boolean): void {
    try {
      if (enabled) this.autostart.enable();
      else this.autostart.disable();
    } catch (error) {
      logger.error("could not change autostart", error);
    }
    this.refreshMenu(); // reflects the real state if the change failed
  }
}
