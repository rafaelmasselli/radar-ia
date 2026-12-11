import { Menu } from "electron";

import type { ZoomAction } from "../core/zoom.js";
import { strings } from "./strings.js";

export interface ApplicationMenuActions {
  zoom(action: ZoomAction): void;
  quit(): void;
}

/**
 * Hidden menu bar (Alt reveals it). It exists for its keyboard shortcuts:
 * reload, zoom, fullscreen and quit. The zoom keys are handled by ZoomController
 * before they reach the menu; the items here list them and work by mouse.
 */
export function buildApplicationMenu(actions: ApplicationMenuActions): Electron.Menu {
  return Menu.buildFromTemplate([
    {
      label: strings.menu.root,
      submenu: [
        { role: "reload", label: strings.menu.reload },
        { role: "toggleDevTools", label: strings.menu.devTools },
        { type: "separator" },
        {
          label: strings.menu.zoomIn,
          accelerator: "CmdOrCtrl+=",
          click: () => {
            actions.zoom("in");
          },
        },
        {
          label: strings.menu.zoomOut,
          accelerator: "CmdOrCtrl+-",
          click: () => {
            actions.zoom("out");
          },
        },
        {
          label: strings.menu.resetZoom,
          accelerator: "CmdOrCtrl+0",
          click: () => {
            actions.zoom("reset");
          },
        },
        { role: "togglefullscreen", label: strings.menu.fullscreen },
        { type: "separator" },
        {
          label: strings.menu.quit,
          accelerator: "CmdOrCtrl+Q",
          click: () => {
            actions.quit();
          },
        },
      ],
    },
  ]);
}
