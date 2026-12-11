/**
 * User-facing copy. The Radar web UI is in Brazilian Portuguese, so the desktop
 * shell matches it. Keep every visible string here, never inline in the UI code.
 */
export const strings = {
  appName: "Radar IA",
  tray: {
    open: "Abrir Radar",
    fetchNow: "Buscar agora",
    autostart: "Iniciar com o sistema",
    quit: "Sair",
  },
  menu: {
    root: "Radar",
    reload: "Recarregar",
    devTools: "Ferramentas de desenvolvedor",
    resetZoom: "Zoom original",
    zoomIn: "Aumentar zoom",
    zoomOut: "Diminuir zoom",
    fullscreen: "Tela cheia",
    quit: "Sair",
  },
} as const;

/** Tray tooltip for a given unread count. */
export function unreadTooltip(count: number): string {
  if (count <= 0) return strings.appName;
  return `${strings.appName} · ${count} ${count === 1 ? "não lida" : "não lidas"}`;
}
