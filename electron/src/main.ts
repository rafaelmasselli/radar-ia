/**
 * Composition root: builds the object graph and wires it to Electron's lifecycle.
 * All behaviour lives in the classes; this file only connects them.
 */
import os from "node:os";
import path from "node:path";

import { Menu, app, session, shell } from "electron";

import { parseCli } from "./core/cli.js";
import { NavigationPolicy } from "./core/navigation.js";
import { UnreadBroadcaster, parseUnreadCount } from "./core/unread.js";
import { createConfig, type AppConfig } from "./config.js";
import { HttpRadarBackend } from "./infra/HttpRadarBackend.js";
import { JsonWindowStateStore } from "./infra/JsonWindowStateStore.js";
import { JsonZoomStore } from "./infra/JsonZoomStore.js";
import { SystemdUserService } from "./infra/SystemdUserService.js";
import { XdgAutostart } from "./infra/XdgAutostart.js";
import { logger } from "./logger.js";
import { runSelftest } from "./selftest.js";
import { AppBadge } from "./ui/AppBadge.js";
import { MainWindow } from "./ui/MainWindow.js";
import { RadarApp } from "./ui/RadarApp.js";
import { TrayController } from "./ui/TrayController.js";
import { ZoomController } from "./ui/ZoomController.js";
import { buildApplicationMenu } from "./ui/applicationMenu.js";

const cli = parseCli(process.argv.slice(1));

function denyAllPermissions(): void {
  // The Radar page needs no camera, notifications, geolocation, etc.
  session.defaultSession.setPermissionRequestHandler((_contents, _permission, callback) => {
    callback(false);
  });
}

/** The command autostart should run: the AppImage when packaged as one, else this binary. */
function launchCommand(): string[] {
  return [process.env.APPIMAGE ?? process.execPath, "--hidden"];
}

function startDesktopApp(config: AppConfig): void {
  const backend = new HttpRadarBackend({
    origin: config.origin,
    serviceName: config.serviceName,
    services: new SystemdUserService(),
  });
  const unread = new UnreadBroadcaster();
  unread.add(new AppBadge());
  const zoom = new ZoomController(new JsonZoomStore(config.zoomFile));

  const window = new MainWindow({
    homeUrl: `${config.origin}/`,
    iconPath: config.iconPath,
    offlinePagePath: config.offlinePagePath,
    backend,
    navigation: new NavigationPolicy(config.origin),
    stateStore: new JsonWindowStateStore(config.windowStateFile),
    openExternal: (url) => shell.openExternal(url),
    onTitleChange: (title) => {
      unread.setUnread(parseUnreadCount(title));
    },
    zoom,
  });
  const radar = new RadarApp(window, backend, () => {
    app.quit();
  });

  const tray = new TrayController(
    config.iconPath,
    radar,
    new XdgAutostart(config.autostartFile, launchCommand()),
  );
  const hasTray = tray.create();
  if (hasTray) unread.add(tray);
  window.setHideOnClose(hasTray);

  Menu.setApplicationMenu(
    buildApplicationMenu({
      zoom: (action) => {
        zoom.apply(action);
      },
      quit: () => {
        radar.quit();
      },
    }),
  );
  app.on("second-instance", () => {
    radar.showWindow();
  });
  app.on("before-quit", () => {
    window.prepareToQuit();
  });
  app.on("window-all-closed", () => {
    if (!hasTray) app.quit();
  });

  radar.start({ hidden: cli.hidden });
}

function main(): void {
  if (cli.selftestOutput) {
    const outputFile = path.resolve(cli.selftestOutput);
    // Isolated profile, so the self-test never touches the running app's data.
    app.setPath("userData", path.join(os.tmpdir(), `radar-ia-selftest-${process.pid}`));
    void app.whenReady().then(async () => {
      denyAllPermissions();
      const config = createConfig(app.getAppPath(), app.getPath("userData"));
      const report = await runSelftest(config, outputFile);
      console.info(JSON.stringify(report, null, 2));
      app.exit(report.backendAlive && report.cards > 0 ? 0 : 1);
    });
    return;
  }

  if (!app.requestSingleInstanceLock()) {
    // Another instance is running; it receives "second-instance" and shows its window.
    app.quit();
    return;
  }
  void app.whenReady().then(() => {
    denyAllPermissions();
    startDesktopApp(createConfig(app.getAppPath(), app.getPath("userData")));
    logger.info(`started (electron ${process.versions.electron})`);
  });
}

main();
