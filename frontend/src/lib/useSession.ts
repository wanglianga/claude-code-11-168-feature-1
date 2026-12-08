import { useCallback, useEffect, useRef, useState } from "react";
import type { Snapshot } from "../types";
import { api } from "./api";

export interface LiveState {
  snapshot: Snapshot | null;
  connection: "connecting" | "live" | "reconnecting" | "offline";
  error: string | null;
  lastEventAt: number;
  eventLog: { at: number; type: string }[];
}

/**
 * Snapshot + SSE with strict re-alignment:
 *  - on any (re)connect the server sends a fresh `snapshot` event first, which
 *    becomes the authoritative state (loading the granted share state);
 *  - missed events never replay old pages; the client only applies the newest
 *    snapshot, so a stale tab cannot push its old page back to the host.
 */
export function useLiveSession(active: boolean) {
  const [state, setState] = useState<LiveState>({
    snapshot: null,
    connection: "offline",
    error: null,
    lastEventAt: 0,
    eventLog: [],
  });
  const esRef = useRef<EventSource | null>(null);
  const retryRef = useRef<number | null>(null);
  const attemptsRef = useRef(0);

  const refresh = useCallback(async () => {
    try {
      const snap = await api.me();
      setState((s) => ({ ...s, snapshot: snap }));
      return snap as Snapshot;
    } catch (e: any) {
      if (e?.status === 401) {
        setState((s) => ({ ...s, connection: "offline", error: "会话已失效" }));
        throw e;
      }
      setState((s) => ({ ...s, error: e?.message || "状态同步失败" }));
      throw e;
    }
  }, []);

  const connect = useCallback(() => {
    if (esRef.current) {
      esRef.current.close();
      esRef.current = null;
    }
    setState((s) => ({ ...s, connection: s.snapshot ? "reconnecting" : "connecting" }));
    const es = new EventSource("/api/events", { withCredentials: true });
    esRef.current = es;
    // Safety net: if the SSE snapshot is delayed, fetch authoritative state.
    const guard = window.setTimeout(() => {
      if (!esRef.current) return;
      refresh().then((snap) => {
        setState((s) => (s.snapshot ? s : { ...s, snapshot: snap, connection: "live" }));
      }).catch(() => undefined);
    }, 1500);
    (es as any).__guard = guard;

    es.addEventListener("snapshot", (ev: MessageEvent) => {
      try {
        const data = JSON.parse(ev.data);
        const snap: Snapshot = data.payload;
        attemptsRef.current = 0;
        setState((s) => ({
          ...s,
          snapshot: snap,
          connection: "live",
          error: null,
          lastEventAt: Date.now(),
          eventLog: [{ at: Date.now(), type: "snapshot" }, ...s.eventLog].slice(0, 30),
        }));
      } catch {
        /* ignore malformed */
      }
    });

    let refreshTimer: number | null = null;
    es.addEventListener("message", (ev: MessageEvent) => {
      let payload: any = null;
      try {
        payload = JSON.parse(ev.data);
      } catch {
        return;
      }
      setState((s) => ({
        ...s,
        lastEventAt: Date.now(),
        eventLog: [{ at: Date.now(), type: payload?.type || "event" }, ...s.eventLog].slice(0, 30),
      }));
      // Every domain event means server state moved: re-read the authoritative
      // snapshot (debounced). This is how a reconnect / missed event heals.
      if (refreshTimer) window.clearTimeout(refreshTimer);
      refreshTimer = window.setTimeout(() => {
        refresh()
          .then((snap) => setState((s) => ({ ...s, snapshot: snap })))
          .catch(() => undefined);
      }, 350);
    });
    (es as any).__refreshTimer = () => refreshTimer;

    es.onerror = () => {
      window.clearTimeout((es as any).__guard);
      const rt = (es as any).__refreshTimer?.();
      if (rt) window.clearTimeout(rt);
      es.close();
      esRef.current = null;
      attemptsRef.current += 1;
      setState((s) => ({ ...s, connection: "reconnecting" }));
      const delay = Math.min(8000, 400 * 2 ** Math.min(attemptsRef.current, 4));
      retryRef.current = window.setTimeout(async () => {
        try {
          await refresh();
          connect();
        } catch {
          retryRef.current = window.setTimeout(() => {
            refresh().finally(() => connect());
          }, delay);
        }
      }, delay);
    };
  }, [refresh]);

  useEffect(() => {
    if (!active) {
      esRef.current?.close();
      esRef.current = null;
      if (retryRef.current) window.clearTimeout(retryRef.current);
      return;
    }
    // The initial state is fetched here; the SSE snapshot only needs to catch
    // later transitions. (Under React StrictMode the effect runs twice, so the
    // SSE stream must not be the sole source of the first snapshot.)
    let disposed = false;
    let retryTimer: number | null = null;

    const boot = async () => {
      let snap: Snapshot | null = null;
      try {
        snap = (await refresh()) as Snapshot;
      } catch {
        if (!disposed) setState((s) => ({ ...s, connection: "offline" }));
      }
      if (disposed) return;
      // Refresh again shortly after to absorb events that fired during boot.
      retryTimer = window.setTimeout(async () => {
        if (disposed) return;
        try {
          const again = (await refresh()) as Snapshot;
          if (!disposed) setState((s) => ({ ...s, snapshot: again }));
        } catch {}
      }, 900);
      connect();
    };
    boot();

    return () => {
      disposed = true;
      if (retryTimer) window.clearTimeout(retryTimer);
      esRef.current?.close();
      esRef.current = null;
      if (retryRef.current) window.clearTimeout(retryRef.current);
    };
  }, [active, connect, refresh]);

  const forceRefresh = useCallback(async () => {
    try {
      return await refresh();
    } catch {
      return null;
    }
  }, [refresh]);

  return { ...state, forceRefresh, reconnect: connect };
}
