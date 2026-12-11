import { Menu } from "electron";

import { strings } from "./strings.js";

/**
 * Hidden menu bar (Alt reveals it). It exists for its keyboard shortcuts:
 * reload, zoom, fullscreen and quit.
 */
export function buildApplicationMenu(onQuit: () => void): Electron.Menu {
  return Menu.buildFromTemplate([
    {
      label: strings.menu.root,
      submenu: [
        { role: "reload", label: strings.menu.reload },
        { role: "toggleDevTools", label: strings.menu.devTools },
        { type: "separator" },
        { role: "resetZoom", label: strings.menu.resetZoom },
        { role: "zoomIn", label: strings.menu.zoomIn },
        { role: "zoomOut", label: strings.menu.zoomOut },
        { role: "togglefullscreen", label: strings.menu.fullscreen },
        { type: "separator" },
        { label: strings.menu.quit, accelerator: "CmdOrCtrl+Q", click: onQuit },
      ],
    },
  ]);
}
