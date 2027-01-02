import { authFetch } from "@/features/auth";
import { isTauri } from "@/lib/api-base";
import { useEffect } from "react";
import { create } from "zustand";

type Action = "check" | "queue" | "rollback" | "cancel";
type Status = {
  channel: "main" | "development";
  current: string;
  latest: string | null;
  checked: string | null;
  previous: string | null;
  error?: string;
  pending: { target: string; rollback: boolean; frontend: boolean } | null;
  last: { message: string; failed: boolean; time: string } | null;
};
type State = {
  status: Status | null;
  error: string | null;
  busy: Action | null;
  request: (action?: Action, target?: string) => Promise<void>;
};

export function localNyx() {
  return !isTauri && ["localhost", "127.0.0.1", "[::1]"].includes(window.location.hostname);
}

export const useNyxUpdates = create<State>((set, get) => ({
  status: null,
  error: null,
  busy: null,
  async request(action, target) {
    if (!localNyx() || get().busy) return;
    const current = get().status?.current;
    set({ busy: action ?? "check", error: null });
    try {
      const change = action && action !== "check";
      const suffix = change ? `/${action}` : action ? "?refresh=true" : "";
      const response = await authFetch(
        `/api/nyx/updates${suffix}`,
        change
          ? { method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ current, target }) }
          : { cache: "no-store" },
        { retryNetworkErrors: false },
      );
      const data = await response.json();
      if (!response.ok) {
        throw new Error(typeof data.detail === "string" ? data.detail : "Could not check NYX updates.");
      }
      set({ status: data, error: data.error ?? null });
    } catch (error) {
      set({ error: error instanceof Error ? error.message : "Could not reach NYX." });
    } finally {
      set({ busy: null });
    }
  },
}));

export function useNyxUpdateNotice(owner: boolean) {
  const request = useNyxUpdates((s) => s.request);
  const enabled = owner && localNyx();
  useEffect(() => {
    if (!enabled) return;
    const check = () => { if (!document.hidden) void request(); };
    const timer = window.setTimeout(check, 5000);
    const repeat = window.setInterval(check, 4 * 60 * 60 * 1000);
    document.addEventListener("visibilitychange", check);
    return () => {
      window.clearTimeout(timer);
      window.clearInterval(repeat);
      document.removeEventListener("visibilitychange", check);
    };
  }, [enabled, request]);
  return useNyxUpdates((s) => {
    if (!enabled || !s.status) return null;
    if (s.status.pending) return "NYX update scheduled";
    if (s.status.last?.failed) return "Review the last NYX update";
    if (s.status.latest && s.status.latest !== s.status.current) return "NYX update available";
    return null;
  });
}
