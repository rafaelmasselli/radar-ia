import type { RadarBackend, ServiceManager } from "../core/ports.js";
import { logger as defaultLogger, type Logger } from "../logger.js";

export type Delay = (ms: number) => Promise<void>;

export interface HttpRadarBackendOptions {
  readonly origin: string;
  readonly serviceName: string;
  readonly services: ServiceManager;
  readonly fetch?: typeof globalThis.fetch;
  readonly delay?: Delay;
  readonly logger?: Pick<Logger, "warn">;
  /** How many health checks to run after starting the service. */
  readonly startupAttempts?: number;
  readonly startupIntervalMs?: number;
  readonly pingTimeoutMs?: number;
}

const sleep: Delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** Talks to radar_app.py through its local HTTP API. */
export class HttpRadarBackend implements RadarBackend {
  private readonly fetch: typeof globalThis.fetch;
  private readonly delay: Delay;
  private readonly logger: Pick<Logger, "warn">;
  private readonly startupAttempts: number;
  private readonly startupIntervalMs: number;
  private readonly pingTimeoutMs: number;

  constructor(private readonly options: HttpRadarBackendOptions) {
    this.fetch = options.fetch ?? globalThis.fetch;
    this.delay = options.delay ?? sleep;
    this.logger = options.logger ?? defaultLogger;
    this.startupAttempts = options.startupAttempts ?? 40;
    this.startupIntervalMs = options.startupIntervalMs ?? 250;
    this.pingTimeoutMs = options.pingTimeoutMs ?? 1500;
  }

  async isAlive(): Promise<boolean> {
    try {
      const response = await this.fetch(this.url("/api/ping"), {
        signal: AbortSignal.timeout(this.pingTimeoutMs),
      });
      return response.ok;
    } catch {
      return false;
    }
  }

  async ensureRunning(): Promise<boolean> {
    if (await this.isAlive()) return true;
    try {
      await this.options.services.start(this.options.serviceName);
    } catch (error) {
      this.logger.warn(`could not start ${this.options.serviceName}`, error);
    }
    for (let attempt = 0; attempt < this.startupAttempts; attempt++) {
      if (await this.isAlive()) return true;
      await this.delay(this.startupIntervalMs);
    }
    return false;
  }

  async triggerFetch(): Promise<void> {
    const response = await this.fetch(this.url("/api/fetch"), {
      method: "POST",
      // The server only accepts POSTs carrying this header (CSRF protection).
      headers: { "Content-Type": "application/json", "X-Radar": "1" },
      body: "{}",
    });
    if (!response.ok) throw new Error(`Server rejected the fetch request: HTTP ${response.status}`);
  }

  private url(pathname: string): string {
    return new URL(pathname, this.options.origin).toString();
  }
}
