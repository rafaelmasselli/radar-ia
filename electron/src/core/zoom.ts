/**
 * Page zoom rules: the preset levels, how a shortcut maps to a zoom action,
 * and validation of a stored zoom factor. Pure functions, no Electron here.
 */

/** Same preset levels as Chromium's own zoom menu. */
export const ZOOM_STEPS: readonly number[] = Object.freeze([
  0.5, 0.67, 0.75, 0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2, 2.5, 3,
]);
export const MIN_ZOOM = 0.5;
export const MAX_ZOOM = 3;
export const DEFAULT_ZOOM = 1;

/** Tolerance for comparing factors that went through floating point and JSON. */
const EPSILON = 0.001;

export type ZoomAction = "in" | "out" | "reset";

/** The fields of a keyboard event that matter here (a subset of Electron's Input). */
export interface KeyInput {
  readonly type: string;
  readonly key: string;
  readonly code: string;
  readonly control: boolean;
  readonly alt: boolean;
}

export function clampZoom(factor: number): number {
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, factor));
}

/** The factor after applying an action. Stepping snaps to the next preset level. */
export function nextZoom(current: number, action: ZoomAction): number {
  if (action === "reset") return DEFAULT_ZOOM;
  const next =
    action === "in"
      ? ZOOM_STEPS.find((step) => step > current + EPSILON)
      : ZOOM_STEPS.findLast((step) => step < current - EPSILON);
  return next ?? clampZoom(current);
}

/** A stored factor, if it is a usable number; anything else means the default. */
export function sanitizeZoom(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? clampZoom(value) : DEFAULT_ZOOM;
}

/**
 * Maps Ctrl+= / Ctrl++ / Ctrl+- / Ctrl+0 (main keys or numpad) to a zoom action.
 * Ctrl+= is the one that matters on US layouts, where "+" needs Shift.
 */
export function zoomShortcut(input: KeyInput): ZoomAction | null {
  if (input.type !== "keyDown" || !input.control || input.alt) return null;
  if (input.key === "=" || input.key === "+" || input.code === "NumpadAdd") return "in";
  if (input.key === "-" || input.key === "_" || input.code === "NumpadSubtract") return "out";
  if (input.key === "0" || input.code === "Numpad0") return "reset";
  return null;
}
