export type NavigationDecision =
  | { readonly kind: "stay" }
  | { readonly kind: "open-external"; readonly url: string }
  | { readonly kind: "block" };

const WEB_PROTOCOLS = new Set(["http:", "https:"]);

function parseUrl(url: string): URL | null {
  return URL.canParse(url) ? new URL(url) : null;
}

/**
 * Decides where each navigation goes: Radar pages stay in the window, web links
 * open in the default browser, and anything else (file:, javascript:, ...) is blocked.
 */
export class NavigationPolicy {
  private readonly origin: string;

  constructor(origin: string) {
    const parsed = parseUrl(origin);
    if (!parsed) throw new Error(`Invalid origin: ${origin}`);
    this.origin = parsed.origin;
  }

  isInternal(url: string): boolean {
    return parseUrl(url)?.origin === this.origin;
  }

  decide(url: string): NavigationDecision {
    if (this.isInternal(url)) return { kind: "stay" };
    const parsed = parseUrl(url);
    if (parsed && WEB_PROTOCOLS.has(parsed.protocol)) return { kind: "open-external", url };
    return { kind: "block" };
  }
}
