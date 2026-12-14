import { useEffect, useRef, useState } from "react";

import { hasBridge, jade } from "../bridge";
import { getPrefs, subscribePrefs } from "./prefs";
import { applyDocumentTheme } from "./themeTransition";

const DARK_QUERY = "(prefers-color-scheme: dark)";
const USE_NATIVE_COLOR_SCHEME = /^Win/i.test(navigator.platform);

function watchNativeColorScheme(): () => void {
  const media = window.matchMedia(DARK_QUERY);
  const sync = () => applyDocumentTheme(media.matches ? "dark" : "light");
  sync();
  media.addEventListener("change", sync);
  return () => media.removeEventListener("change", sync);
}

export function resolveHostTheme(theme: string | null | undefined): "dark" | "light" {
  const normalized = theme?.toLowerCase();
  if (normalized === "dark" || normalized === "light") return normalized;
  return window.matchMedia?.(DARK_QUERY).matches ? "dark" : "light";
}

export function startSkinSync(): void {
  const root = document.documentElement;
  const sync = () => {
    if (getPrefs().skin === "clay") root.dataset.skin = "clay";
    else delete root.dataset.skin;
  };
  sync();
  subscribePrefs(sync);
}

/**
 * 窗口和子 WebView 监听宿主主题：
 * - 首帧读取 URL 参数 `?theme=`
 * - 运行期订阅宿主 `playground.theme` IPC（零延迟即时同步，跨独立 Profile 也有效）
 * - 快照里的 `windowTheme` 发生变化时同步兜底，并处理 `"System"` 跟随系统变化
 */
export function useHostWindowTheme(
  windowId: number | undefined,
  snapshotTheme: string | undefined,
  refresh?: () => Promise<void>,
): string {
  const [hostTheme, setHostTheme] = useState<string>(() => {
    const theme = new URLSearchParams(window.location.search).get("theme")?.toLowerCase();
    return theme === "dark" ? "Dark" : theme === "light" ? "Light" : "System";
  });
  const lastSnapshotTheme = useRef<string | undefined>(undefined);

  useEffect(() => {
    if (!snapshotTheme) return;
    if (snapshotTheme !== lastSnapshotTheme.current) {
      lastSnapshotTheme.current = snapshotTheme;
      setHostTheme(snapshotTheme);
    }
  }, [snapshotTheme]);

  useEffect(() => {
    if (!hasBridge()) return;
    return jade().on("playground.theme", (payload) => {
      if (!payload || typeof payload !== "object") return;
      const data = payload as { windowId?: number; theme?: string };
      if (typeof data.theme !== "string") return;
      if (windowId !== undefined && data.windowId !== undefined && data.windowId !== windowId) return;
      lastSnapshotTheme.current = data.theme;
      setHostTheme(data.theme);
      if (refresh) void refresh();
    });
  }, [windowId, refresh]);

  // WebView2 reports the effective per-window theme, even when the native API
  // changes it directly. Host IPC still supplies the selected mode for controls.
  useEffect(() => {
    if (USE_NATIVE_COLOR_SCHEME) return watchNativeColorScheme();
  }, []);

  useEffect(() => {
    if (USE_NATIVE_COLOR_SCHEME) return;
    if (hostTheme.toLowerCase() === "system") return watchNativeColorScheme();
    applyDocumentTheme(resolveHostTheme(hostTheme));
  }, [hostTheme]);

  return hostTheme;
}
