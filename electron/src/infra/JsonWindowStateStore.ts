import fs from "node:fs";
import path from "node:path";

import type { WindowBounds, WindowStateStore } from "../core/ports.js";

export const DEFAULT_BOUNDS: WindowBounds = Object.freeze({
  width: 1440,
  height: 920,
  maximized: false,
});

const MIN_SIZE = 200;

function isCoordinate(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function isSize(value: unknown): value is number {
  return isCoordinate(value) && value >= MIN_SIZE;
}

/** Validates bounds read from disk; any malformed field falls back to the default. */
export function sanitizeBounds(raw: unknown): WindowBounds {
  if (typeof raw !== "object" || raw === null) return DEFAULT_BOUNDS;
  const { x, y, width, height, maximized } = raw as Record<string, unknown>;
  const position = isCoordinate(x) && isCoordinate(y) ? { x, y } : {};
  return {
    ...position,
    width: isSize(width) ? width : DEFAULT_BOUNDS.width,
    height: isSize(height) ? height : DEFAULT_BOUNDS.height,
    maximized: maximized === true,
  };
}

/** Persists window position and size as JSON in the app's data folder. */
export class JsonWindowStateStore implements WindowStateStore {
  constructor(private readonly file: string) {}

  load(): WindowBounds {
    try {
      return sanitizeBounds(JSON.parse(fs.readFileSync(this.file, "utf8")));
    } catch {
      return DEFAULT_BOUNDS;
    }
  }

  save(bounds: WindowBounds): void {
    fs.mkdirSync(path.dirname(this.file), { recursive: true });
    fs.writeFileSync(this.file, JSON.stringify(bounds));
  }
}
