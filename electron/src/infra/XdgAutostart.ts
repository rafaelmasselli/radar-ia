import fs from "node:fs";
import path from "node:path";

import type { Autostart } from "../core/ports.js";

/** Quotes one argument for the Exec= key of a .desktop file (XDG Desktop Entry spec). */
export function quoteExecArg(arg: string): string {
  if (!/[\s"'\\`$]/.test(arg)) return arg;
  return `"${arg.replace(/["`$\\]/g, (char) => `\\${char}`)}"`;
}

/** Contents of the autostart .desktop file. */
export function autostartEntry(command: readonly string[]): string {
  return [
    "[Desktop Entry]",
    "Type=Application",
    "Name=Radar IA",
    `Exec=${command.map(quoteExecArg).join(" ")}`,
    "Icon=radar-ia",
    "X-GNOME-Autostart-enabled=true",
    "",
  ].join("\n");
}

/** Autostart through ~/.config/autostart (KDE, GNOME and friends). */
export class XdgAutostart implements Autostart {
  constructor(
    private readonly file: string,
    private readonly command: readonly string[],
  ) {}

  isEnabled(): boolean {
    return fs.existsSync(this.file);
  }

  enable(): void {
    fs.mkdirSync(path.dirname(this.file), { recursive: true });
    fs.writeFileSync(this.file, autostartEntry(this.command));
  }

  disable(): void {
    fs.rmSync(this.file, { force: true });
  }
}
