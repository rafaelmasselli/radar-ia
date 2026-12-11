import fs from "node:fs";
import path from "node:path";

import type { ZoomStore } from "../core/ports.js";
import { DEFAULT_ZOOM, sanitizeZoom } from "../core/zoom.js";

/** Persists the page zoom factor as JSON (`{"factor": 1.25}`) in the app's data folder. */
export class JsonZoomStore implements ZoomStore {
  constructor(private readonly file: string) {}

  load(): number {
    try {
      const raw: unknown = JSON.parse(fs.readFileSync(this.file, "utf8"));
      return sanitizeZoom(
        typeof raw === "object" && raw !== null ? Reflect.get(raw, "factor") : raw,
      );
    } catch {
      return DEFAULT_ZOOM;
    }
  }

  save(factor: number): void {
    fs.mkdirSync(path.dirname(this.file), { recursive: true });
    fs.writeFileSync(this.file, JSON.stringify({ factor }));
  }
}
