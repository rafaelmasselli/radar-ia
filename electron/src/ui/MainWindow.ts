import { BrowserWindow, type WebContents } from "electron";

import type { NavigationPolicy } from "../core/navigation.js";
import type { ExternalOpener, RadarBackend, WindowStateStore } from "../core/ports.js";
import { logger } from "../logger.js";
import { strings } from "./strings.js";
import type { ZoomController } from "./ZoomController.js";

export interface MainWindowOptions {
  readonly homeUrl: string;
  readonly iconPath: string;
  readonly offlinePagePath: string;
  readonly backend: RadarBackend;
  readonly navigation: NavigationPolicy;
  readonly stateStore: WindowStateStore;
  readonly openExternal: ExternalOpener;
  readonly onTitleChange: (title: string) => void;
  /** Page zoom handling; omitted, the page keeps Electron's defaults. */
  readonly zoom?: Pick<ZoomController, "attach">;
  /** Render without a visible window (used by the self-test). */
  readonly offscreen?: boolean;
  readonly retryDelayMs?: number;
}

/** Chromium's ERR_ABORTED: a navigation superseded by another one, not a real failure. */
const ERR_ABORTED = -3;
const BACKGROUND_COLOR = "#0e1116";

/**
 * Owns the Radar BrowserWindow: creation, persisted bounds, link routing,
 * and the offline fallback page that keeps retrying until the server is back.
 */
export class MainWindow {
  private window: BrowserWindow | null = null;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private restoreMaximized = false;
  private hideOnClose = false;
  private quitting = false;

  constructor(private readonly options: MainWindowOptions) {}

  /** In tray mode, closing the window hides it instead of destroying it. */
  setHideOnClose(hide: boolean): void {
    this.hideOnClose = hide;
  }

  /** Lets the next close event really close the window (the app is quitting). */
  prepareToQuit(): void {
    this.quitting = true;
    this.clearRetry();
  }

  get contents(): WebContents {
    return this.requireWindow().webContents;
  }

  /** Creates the window (hidden) and loads the Radar. Resolves when that first load settles. */
  open(): Promise<void> {
    if (this.window && !this.window.isDestroyed()) return Promise.resolve();
    this.create();
    return this.loadRadar();
  }

  show(): void {
    void this.open();
    const window = this.requireWindow();
    if (this.restoreMaximized) {
      this.restoreMaximized = false;
      window.maximize();
    }
    if (window.isMinimized()) window.restore();
    window.show();
    window.focus();
  }

  toggle(): void {
    const window = this.window;
    if (window && !window.isDestroyed() && window.isVisible() && window.isFocused()) window.hide();
    else this.show();
  }

  /** Loads the Radar, or the offline page when the server cannot be brought up. */
  async loadRadar(): Promise<void> {
    this.clearRetry();
    const window = this.requireWindow();
    if (!(await this.options.backend.ensureRunning())) {
      await this.showOffline();
      return;
    }
    try {
      await window.loadURL(this.options.homeUrl);
    } catch {
      // Already handled by the did-fail-load listener.
    }
  }

  private create(): BrowserWindow {
    const bounds = this.options.stateStore.load();
    const position =
      bounds.x !== undefined && bounds.y !== undefined ? { x: bounds.x, y: bounds.y } : {};
    const window = new BrowserWindow({
      ...position,
      width: bounds.width,
      height: bounds.height,
      minWidth: 720,
      minHeight: 480,
      show: false,
      title: strings.appName,
      icon: this.options.iconPath,
      backgroundColor: BACKGROUND_COLOR,
      autoHideMenuBar: true,
      webPreferences: {
        contextIsolation: true,
        nodeIntegration: false,
        sandbox: true,
        spellcheck: false,
        offscreen: this.options.offscreen ?? false,
      },
    });
    this.restoreMaximized = bounds.maximized;
    this.attachNavigationPolicy(window.webContents);
    this.options.zoom?.attach(window.webContents);
    this.attachLifecycle(window);
    this.window = window;
    return window;
  }

  /** News links open in the default browser; the window itself never leaves the Radar. */
  private attachNavigationPolicy(contents: WebContents): void {
    contents.setWindowOpenHandler(({ url }) => {
      this.routeOutside(url);
      return { action: "deny" };
    });
    contents.on("will-navigate", (event, url) => {
      if (this.options.navigation.isInternal(url)) return;
      event.preventDefault();
      this.routeOutside(url);
    });
    contents.on("did-fail-load", (_event, errorCode, _description, url, isMainFrame) => {
      if (!isMainFrame || errorCode === ERR_ABORTED || !this.options.navigation.isInternal(url)) {
        return;
      }
      logger.warn(`failed to load ${url} (error ${errorCode})`);
      void this.showOffline();
    });
  }

  private attachLifecycle(window: BrowserWindow): void {
    window.on("page-title-updated", (_event, title) => {
      this.options.onTitleChange(title);
    });
    window.on("close", (event) => {
      this.persistBounds(window);
      if (this.hideOnClose && !this.quitting) {
        event.preventDefault();
        window.hide();
      }
    });
    window.on("closed", () => {
      this.clearRetry();
      this.window = null;
    });
  }

  private routeOutside(url: string): void {
    const decision = this.options.navigation.decide(url);
    if (decision.kind !== "open-external") return;
    Promise.resolve(this.options.openExternal(decision.url)).catch((error: unknown) => {
      logger.warn(`could not open ${decision.url}`, error);
    });
  }

  private async showOffline(): Promise<void> {
    const window = this.window;
    if (!window || window.isDestroyed()) return;
    try {
      await window.loadFile(this.options.offlinePagePath);
    } catch (error) {
      logger.error("could not load the offline page", error);
    }
    this.scheduleRetry();
  }

  private scheduleRetry(): void {
    this.clearRetry();
    if (this.quitting) return;
    this.retryTimer = setTimeout(() => void this.loadRadar(), this.options.retryDelayMs ?? 3000);
  }

  private clearRetry(): void {
    if (this.retryTimer) clearTimeout(this.retryTimer);
    this.retryTimer = null;
  }

  private persistBounds(window: BrowserWindow): void {
    const { x, y, width, height } = window.getNormalBounds();
    try {
      this.options.stateStore.save({ x, y, width, height, maximized: window.isMaximized() });
    } catch (error) {
      logger.warn("could not save the window state", error);
    }
  }

  private requireWindow(): BrowserWindow {
    if (!this.window || this.window.isDestroyed()) throw new Error("Main window was not created");
    return this.window;
  }
}
