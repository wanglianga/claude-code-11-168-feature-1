import { useCallback, useEffect, useRef, useState } from "react";
import { api, fetchPageBytes, ApiError } from "./api";
import { PageStore, windowFor, type PrepStatus } from "./prep";

export interface PrepArgs {
  deckId: string | null;
  pageCount: number;
  targetPage: number | null;
  mode: "FOLLOW" | "SELF";
  enabled: boolean;
  /** Simulated 2 s material-endpoint outage (SSE share messages keep flowing). */
  paused: boolean;
}

const pausedWaiters: { resolve: () => void }[] = [];

export function usePrep(args: PrepArgs) {
  const { deckId, pageCount, targetPage, mode, enabled, paused } = args;
  const storeRef = useRef<PageStore | null>(null);
  const [version, setVersion] = useState(0);
  const [status, setStatus] = useState<PrepStatus>({
    deckId: "",
    targetPage: 0,
    mode: "FOLLOW",
    window: [],
    missing: [],
    inFlight: false,
    blockedReason: null,
    lastError: null,
    phase: "idle",
  });
  const genRef = useRef(0);
  const pauseRef = useRef(paused);
  pauseRef.current = paused;
  // Tracks the target for which loading already finished, so normal re-renders
  // (e.g. toggling the pause switch) don't restart the fetch loop.
  const settledRef = useRef<string>("");
  const bump = useCallback(() => setVersion((v) => v + 1), []);

  const waitWhilePaused = useCallback(async () => {
    while (pauseRef.current) {
      await new Promise<void>((resolve) => {
        const waiter = { resolve };
        pausedWaiters.push(waiter);
        // Safety net: a paused prop that is never cleared must not deadlock.
        window.setTimeout(() => {
          const i = pausedWaiters.indexOf(waiter);
          if (i >= 0) pausedWaiters.splice(i, 1);
          resolve();
        }, 2600);
      });
    }
  }, []);


  const ensureStore = useCallback((id: string) => {
    if (!storeRef.current || storeRef.current.deckId !== id) {
      storeRef.current?.cancelAll();
      storeRef.current?.clear();
      storeRef.current = new PageStore(id);
    }
    return storeRef.current;
  }, []);

  const run = useCallback(
    async (page: number, modeNow: "FOLLOW" | "SELF", deck: string, total: number) => {
      const store = ensureStore(deck);
      const gen = ++genRef.current;
      const win = windowFor(page, total);
      const missing = win.filter((p) => !store.has(p));
      setStatus({
        deckId: deck,
        targetPage: page,
        mode: modeNow,
        window: win,
        missing,
        inFlight: missing.length > 0,
        blockedReason: null,
        lastError: null,
        phase: missing.length ? "fetching" : "ready",
      });
      if (!missing.length) {
        settledRef.current = `${deck}:${page}`;
        return;
      }
      settledRef.current = "";
      const fetched: number[] = [];
      try {
        for (const p of missing) {
          if (gen !== genRef.current) return;
          await waitWhilePaused();
          if (gen !== genRef.current) return;
          const { blob, sha } = await fetchPageBytes(deck, p);
          if (gen !== genRef.current) return;
          store.add(p, blob, sha);
          fetched.push(p);
          // Serial link budget: each 10 KB page at 40 KB/s takes 0.25 s before
          // the next page can start. Nothing renders until the window is whole.
          if (fetched.length < missing.length) {
            await new Promise((r) => setTimeout(r, 250));
            if (gen !== genRef.current) return;
          }
          setStatus((s) => ({ ...s, missing: s.missing.filter((x) => x !== p) }));
          bump();
        }
        if (fetched.length) api.prepFetch(deck, fetched).catch(() => undefined);
        if (gen === genRef.current) {
          const stillMissing = win.filter((p) => !store.has(p));
          if (!stillMissing.length) settledRef.current = `${deck}:${page}`;
          setStatus((s) => ({
            ...s,
            missing: stillMissing,
            inFlight: false,
            phase: stillMissing.length ? "stale" : "ready",
            blockedReason: stillMissing.length
              ? `第 ${stillMissing.join("、")} 页尚未取到，暂不呈现`
              : null,
          }));
        }
      } catch (e: any) {
        if (gen !== genRef.current) return;
        const denied = e instanceof ApiError && (e.status === 403 || e.status === 401);
        settledRef.current = "";
        setStatus((s) => ({
          ...s,
          inFlight: false,
          lastError: denied ? "你已无权访问该资料（可能已被移出会议）" : e?.message || "资料加载失败",
          phase: denied ? "stale" : "error",
          blockedReason: denied ? "权限已变化，资料不可用" : "资料尚未就绪",
        }));
      }
    },
    [ensureStore, waitWhilePaused, bump],
  );

  useEffect(() => {
    if (!enabled || !deckId || targetPage === null || pageCount <= 0) return;
    const store = storeRef.current;
    const targetKey = `${deckId}:${targetPage}`;
    if (settledRef.current === targetKey) return; // already settled; nothing to do
    const winComplete =
      store && store.deckId === deckId && windowFor(targetPage, pageCount).every((p) => store.has(p));
    if (winComplete) {
      settledRef.current = targetKey;
      // Window already resident: render immediately without refetching.
      setStatus((s) => ({
        ...s,
        deckId,
        targetPage,
        mode,
        window: windowFor(targetPage, pageCount),
        missing: [],
        inFlight: false,
        blockedReason: null,
        phase: "ready",
      }));
      return;
    }
    run(targetPage, mode, deckId, pageCount);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, deckId, targetPage, mode, pageCount]);

  const loadNow = useCallback(
    (page: number, modeNow: "FOLLOW" | "SELF") => {
      if (!deckId || pageCount <= 0) return;
      run(page, modeNow, deckId, pageCount);
    },
    [deckId, pageCount, run],
  );

  const cancel = useCallback(() => {
    genRef.current += 1;
    storeRef.current?.cancelAll();
    setStatus((s) => ({
      ...s,
      inFlight: false,
      phase: "cancelled",
      blockedReason: "下载已取消；已取页面仍可查看",
    }));
    const id = storeRef.current?.deckId;
    if (id) api.prepCancel(id).catch(() => undefined);
  }, []);

  const has = useCallback((page: number) => !!storeRef.current?.pages.get(page), [version]);
  const urlFor = useCallback((page: number) => storeRef.current?.pages.get(page)?.url || null, [version]);
  const loadedPages = useCallback(() => storeRef.current?.loadedPages() ?? [], [version]);

  return { status, cancel, loadNow, has, urlFor, loadedPages, version, storeRef };
}
