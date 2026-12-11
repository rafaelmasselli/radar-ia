import { app } from "electron";

import type { UnreadSink } from "../core/ports.js";

/** Unread count on the taskbar icon (Unity LauncherEntry API, supported by KDE Plasma). */
export class AppBadge implements UnreadSink {
  setUnread(count: number): void {
    app.setBadgeCount(count);
  }
}
