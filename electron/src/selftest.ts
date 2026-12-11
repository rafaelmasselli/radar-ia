import fs from "node:fs";
import { setTimeout as delay } from "node:timers/promises";

import type { AppConfig } from "./config.js";
import { NavigationPolicy } from "./core/navigation.js";
import { HttpRadarBackend } from "./infra/HttpRadarBackend.js";
import { SystemdUserService } from "./infra/SystemdUserService.js";
import { MainWindow } from "./ui/MainWindow.js";

export interface SelftestReport {
  readonly backendAlive: boolean;
  readonly title: string;
  readonly url: string;
  readonly cards: number;
  /** Links the window routed to the default browser instead of opening itself. */
  readonly externalUrls: readonly string[];
  readonly electron: string;
}

const RENDER_WAIT_MS = 2500;
const NAVIGATION_WAIT_MS = 800;

/** Clicks a target=_blank link and tries a top-level navigation away from the Radar. */
const PROBE_EXTERNAL_LINKS = `(() => {
  const link = document.createElement("a");
  link.href = "https://example.com/new-tab";
  link.target = "_blank";
  document.body.append(link);
  link.click();
  link.remove();
  location.href = "https://example.com/same-tab";
})()`;

const COUNT_CARDS = `document.querySelectorAll("[data-id]").length`;

/**
 * Loads the Radar offscreen, saves a screenshot and checks that external links
 * are routed to the browser. Nothing is opened for real.
 */
export async function runSelftest(config: AppConfig, outputFile: string): Promise<SelftestReport> {
  const backend = new HttpRadarBackend({
    origin: config.origin,
    serviceName: config.serviceName,
    services: new SystemdUserService(),
  });
  const externalUrls: string[] = [];
  const window = new MainWindow({
    homeUrl: `${config.origin}/`,
    iconPath: config.iconPath,
    offlinePagePath: config.offlinePagePath,
    backend,
    navigation: new NavigationPolicy(config.origin),
    stateStore: {
      load: () => ({ width: 1600, height: 1000, maximized: false }),
      save: () => undefined,
    },
    openExternal: (url) => {
      externalUrls.push(url);
    },
    onTitleChange: () => undefined,
    offscreen: true,
  });

  await window.open();
  await delay(RENDER_WAIT_MS);
  const contents = window.contents;
  const screenshot = await contents.capturePage();
  fs.writeFileSync(outputFile, screenshot.toPNG());
  const cards = Number(await contents.executeJavaScript(COUNT_CARDS));
  const title = contents.getTitle();

  await contents.executeJavaScript(PROBE_EXTERNAL_LINKS).catch(() => undefined);
  await delay(NAVIGATION_WAIT_MS);

  return {
    backendAlive: await backend.isAlive(),
    title,
    url: contents.getURL(),
    cards,
    externalUrls,
    electron: process.versions.electron,
  };
}
