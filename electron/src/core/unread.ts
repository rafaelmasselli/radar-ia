import type { UnreadSink } from "./ports.js";

const UNREAD_PREFIX = /^\((\d+)\)/;

/** Extracts the unread count from the page title: "(12) Radar IA" → 12. */
export function parseUnreadCount(title: string): number {
  const match = UNREAD_PREFIX.exec(title);
  return match?.[1] ? Number(match[1]) : 0;
}

/** Fans one unread count out to every registered sink (composite). */
export class UnreadBroadcaster implements UnreadSink {
  private readonly sinks = new Set<UnreadSink>();

  add(sink: UnreadSink): void {
    this.sinks.add(sink);
  }

  setUnread(count: number): void {
    for (const sink of this.sinks) sink.setUnread(count);
  }
}
