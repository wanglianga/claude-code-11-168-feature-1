import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError } from "./lib/api";
import { useLiveSession } from "./lib/useSession";
import { usePrep } from "./lib/usePrep";
import { pointerApplies, windowFor } from "./lib/prep";
import type { DeckMeta, Member, Marker, Snapshot } from "./types";
import { Lobby } from "./components/Lobby";
import { WaitingRoom } from "./components/WaitingRoom";
import { Header } from "./components/Header";
import { Stage } from "./components/Stage";
import { MemberPanel } from "./components/MemberPanel";
import { MaterialsPanel } from "./components/MaterialsPanel";
import { BrowsingPanel } from "./components/BrowsingPanel";
import { TransportPanel } from "./components/TransportPanel";
import { BreakoutView } from "./components/breakout/BreakoutView";

export function App() {
  const [screen, setScreen] = useState<"lobby" | "room">("lobby");
  const [view, setView] = useState<"meeting" | "breakout">("meeting");
  const live = useLiveSession(screen === "room");
  const snap: Snapshot | null = live.snapshot;
  const me = snap?.members.find((m) => m.id === snap?.me?.id);

  const [deckMeta, setDeckMeta] = useState<DeckMeta | null>(null);
  const [markers, setMarkers] = useState<Marker[]>([]);
  const [browseDeckId, setBrowseDeckId] = useState<string | null>(null);
  const [selfPage, setSelfPage] = useState<number | null>(null);
  const [paused, setPaused] = useState(false);
  const [toast, setToast] = useState<{ kind: "ok" | "err" | "info"; text: string } | null>(null);
  const [busyMember, setBusyMember] = useState<string | null>(null);
  const toastTimer = useRef<number | null>(null);

  const notify = useCallback((kind: "ok" | "err" | "info", text: string) => {
    setToast({ kind, text });
    if (toastTimer.current) window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(null), 3800);
  }, []);

  const share = snap?.share;
  const isHost = me?.role === "HOST";
  const isAdmitted = me?.status === "ADMITTED";
  const meStatus = snap?.me?.status;
  const removed = me?.status === "REMOVED" || meStatus === "REMOVED";
  const controller = snap?.members.find((m) => m.id === share?.controllerId);
  const activeDeckSummary = snap?.decks.find((d) => d.id === share?.deckId) || null;

  const canControl = !!share && share.controllerId === me?.id && (!isHost || share.hostConnected);

  const selfModeActive = !!browseDeckId && browseDeckId === share?.deckId && selfPage !== null;
  const mode: "FOLLOW" | "SELF" = selfModeActive ? "SELF" : "FOLLOW";
  const targetDeckId = mode === "SELF" ? browseDeckId : share?.deckId ?? null;
  const targetPage = mode === "SELF" ? selfPage : share?.page ?? null;

  // Metadata is loaded only for the deck we are actually preparing (and only
  // after the server has admitted us; waiting members never request material).
  useEffect(() => {
    if (!targetDeckId || !isAdmitted) return;
    let cancelled = false;
    api
      .deckMeta(targetDeckId)
      .then((m) => !cancelled && setDeckMeta(m as DeckMeta))
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [targetDeckId, isAdmitted]);

  const prep = usePrep({
    deckId: targetDeckId,
    pageCount: deckMeta && deckMeta.deckId === targetDeckId ? deckMeta.pageCount : 0,
    targetPage,
    mode,
    enabled: isAdmitted && !!targetDeckId && targetPage !== null && !!deckMeta,
    paused,
  });

  // Tell the server this user's own view (never the shared page). This is how
  // a reconnect learns "you were browsing page 20 of deck X" without replaying
  // any page into the shared state.
  useEffect(() => {
    if (!browseDeckId || !isAdmitted) return;
    api.setView(browseDeckId, selfPage !== null ? "SELF" : "FOLLOW", selfPage ?? undefined).catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [browseDeckId, selfPage, isAdmitted]);

  // Host switched suites while I was browsing the old one: page numbers are NOT
  // remapped; fall back to following the new suite's current page.
  useEffect(() => {
    if (!share?.deckId || !browseDeckId) return;
    if (share.deckId !== browseDeckId && selfPage !== null) {
      setBrowseDeckId(null);
      setSelfPage(null);
      setDeckMeta(null);
      notify("info", "主持人已正式切换到新的资料套：旧套页码不会串到新图，已回到跟随。");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [share?.deckId]);

  useEffect(() => {
    if (!isAdmitted) return;
    api.markers().then((m) => setMarkers(m as Marker[])).catch(() => undefined);
  }, [isAdmitted, share?.deckId]);

  const imageUrl = useMemo(() => {
    if (!targetPage) return null;
    if (mode === "SELF" && targetDeckId === browseDeckId) return prep.urlFor(targetPage);
    if (mode === "FOLLOW" && targetDeckId === share?.deckId) return prep.urlFor(targetPage);
    return null;
  }, [prep, targetPage, targetDeckId, share?.deckId, browseDeckId, mode, prep.version]);

  const currentLoaded = !!targetPage && prep.has(targetPage);

  // Pointer is drawn ONLY if its own deck+page equal what is on screen, and only
  // in follow mode. This is what prevents a bottom-left pointer from page 2
  // being painted onto page 30.
  const showPointer =
    !!share &&
    mode === "FOLLOW" &&
    currentLoaded &&
    pointerApplies(share.pointer, targetDeckId, targetPage);

  const onHostMove = useCallback(
    (x: number, y: number) => {
      if (!canControl || !share) return;
      api.share(share.page, x, y).catch(() => undefined);
    },
    [canControl, share],
  );

  const onHostClear = useCallback(() => {
    if (!canControl) return;
    api.clearPointer().catch(() => undefined);
  }, [canControl]);

  const goSelf = useCallback((page: number) => {
    if (!deckMeta) return;
    setBrowseDeckId(deckMeta.deckId);
    setSelfPage(page);
  }, [deckMeta]);

  const goFollow = useCallback(() => {
    setBrowseDeckId(null);
    setSelfPage(null);
    if (share?.deckId) api.setView(share.deckId, "FOLLOW").catch(() => undefined);
  }, [share?.deckId]);

  const stepPage = useCallback(
    (delta: number) => {
      if (!share || !activeDeckSummary) return;
      const next = Math.max(1, Math.min(activeDeckSummary.pageCount, share.page + delta));
      api.share(next).catch((e: any) => notify("err", e?.message || "切页失败"));
    },
    [share, activeDeckSummary, notify],
  );

  const wrap = (fn: () => Promise<any>, okText?: string) => async () => {
    try {
      await fn();
      if (okText) notify("ok", okText);
    } catch (e: any) {
      notify("err", e instanceof ApiError ? e.message : e?.message || "操作失败");
    }
  };

  if (screen === "lobby") {
    return <Lobby onReady={() => setScreen("room")} />;
  }

  const endedEvent = live.eventLog.some((e) => e.type === "meeting_ended");

  if (snap?.meeting.ended || endedEvent) {
    return (
      <div className="ended-screen">
        <h2>会议已结束</h2>
        <p>所有会话都已失效。旧会话的请求不会再获得新资料或共享状态，共享页停在最后的位置。</p>
        <button className="primary" onClick={() => window.location.reload()}>
          返回入口
        </button>
      </div>
    );
  }

  if (live.error === "会话已失效" && snap && me?.role === "PARTICIPANT") {
    return (
      <div className="ended-screen">
        <h2>你已被移出会议</h2>
        <p>
          主持人撤回了你的入场许可或会议已结束。新的资料与共享操作已对你停止；
          已经下载到本机的材料只会作为已披露副本保留说明，远程移会无法消除本机副本。
        </p>
        <button className="primary" onClick={() => setScreen("lobby")}>
          返回入口
        </button>
      </div>
    );
  }

  if (live.error === "会话已失效" && !snap) {
    return (
      <div className="ended-screen">
        <h2>会话已失效</h2>
        <p>你已被移出会议、会议已结束，或会话已过期。请重新加入。</p>
        <button className="primary" onClick={() => setScreen("lobby")}>
          返回入口
        </button>
      </div>
    );
  }

  if (!snap || !me) {
    return (
      <div className="ended-screen">
        <span className="dot-flashing" />
        <h2>正在同步会议状态…</h2>
      </div>
    );
  }

  if (me.role === "PARTICIPANT" && (me.status === "WAITING" || removed)) {
    return (
      <WaitingRoom
        meetingTitle={snap.meeting.title}
        hostName={snap.members.find((m) => m.role === "HOST")?.name || "主持人"}
        status={me.status}
        removed={removed}
        onLeave={() => {
          api.leave().catch(() => undefined);
          setScreen("lobby");
        }}
      />
    );
  }

  const prepParams = snap.prep;
  const loadedCount = prep.loadedPages().length;
  const markerDeckId = deckMeta && deckMeta.deckId === targetDeckId ? targetDeckId : null;
  const pageCount = deckMeta?.pageCount ?? activeDeckSummary?.pageCount ?? 0;
  const bo = snap.breakout;
  const boPending = bo?.rooms.some((r) =>
    r.members.some((rm) => rm.userId === me.id && rm.status === "PENDING")) ?? false;

  return (
    <div className="room">
      <Header
        meeting={snap.meeting}
        me={me}
        share={share!}
        controllerName={controller?.name || "—"}
        connection={live.connection}
        onEnd={() => wrap(api.endMeeting, "会议已结束")()}
        onLeave={() => {
          api.leave().catch(() => undefined);
          setScreen("lobby");
        }}
      />

      {toast && <div className={`toast ${toast.kind}`}>{toast.text}</div>}

      <div className="view-switch">
        <button className={view === "meeting" ? "active" : ""} onClick={() => setView("meeting")}>
          会议演示
        </button>
        <button className={view === "breakout" ? "active" : ""} onClick={() => setView("breakout")}>
          分组讨论
          {boPending && <span className="bo-tab-dot" />}
          {bo?.myRoomId && <span className="bo-switch-hint">在房</span>}
        </button>
      </div>

      {view === "breakout" && bo ? (
        <main className="room-body breakout-main">
          <BreakoutView snap={snap} me={me} isHost={isHost} notify={notify}
            refresh={() => live.forceRefresh().then(() => undefined)} />
        </main>
      ) : (
      <main className="room-body">
        <aside className="left-rail">
          <MemberPanel
            members={snap.members}
            me={me}
            share={share!}
            isHost={isHost}
            busyId={busyMember}
            onApprove={async (m) => {
              setBusyMember(m.id);
              await wrap(() => api.approve(m.id), `已批准 ${m.name} 入场`)();
              setBusyMember(null);
            }}
            onRevoke={async (m) => {
              setBusyMember(m.id);
              await wrap(() => api.revoke(m.id), `已撤回/移出 ${m.name}`)();
              setBusyMember(null);
            }}
            onPickController={(m) => wrap(() => api.requestControl(m.id), `已向 ${m.name} 发出控制交接请求（待其接受）`)()}
            onReturnControl={() => wrap(api.returnControl, "已向主持人发出交回控制请求")()}
            onCancelHandover={() => wrap(api.cancelControl, "已撤销交接请求")()}
            onRespondHandover={(accept) => wrap(() => api.respondControl(accept), accept ? "已接受演示控制权" : "已婉拒控制交接")()}
          />
          <MaterialsPanel
            isHost={isHost}
            decks={snap.decks}
            activeDeckId={share!.deckId}
            markerDeckId={markerDeckId}
            markers={markers}
            canMark={isAdmitted}
            onUpload={async (f) => {
              await api.uploadDeck(f);
              notify("ok", "资料已作为候选上传，需正式切换后才共享");
            }}
            onSimulated={async () => {
              await api.ensureSimulated();
              notify("ok", "模拟资料已导入（40页×10KB）；若这是第一套资料将立即共享第2页");
            }}
            onActivate={async (d) => {
              await api.activateDeck(d.id);
              notify("ok", `已正式切换到「${d.title}」，共享页回到新套第1页`);
            }}
            onDiscard={async (d) => {
              await api.discardDeck(d.id);
              notify("ok", "候选资料已丢弃");
            }}
            onAddMarker={async (note) => {
              if (!markerDeckId || !targetPage) return;
              const mk = await api.addMarker(markerDeckId, targetPage, note);
              setMarkers((ms) => [...ms, mk as Marker]);
            }}
          />
        </aside>

        <section className="center">
          <div className="stage-toolbar">
            <div className="stage-title">
              <span className={`mode-pill ${mode.toLowerCase()}`}>{mode === "FOLLOW" ? "跟随" : "自由浏览"}</span>
              <span>
                第 <b>{targetPage ?? "—"}</b> / {pageCount || "—"} 页
              </span>
              {activeDeckSummary?.fromTransport && <span className="tag sim">模拟资料</span>}
              {mode === "SELF" && <span className="small">（此页仅对你可见）</span>}
            </div>
            <div className="stage-actions">
              {isHost && canControl && (
                <>
                  <button className="ghost small" onClick={() => stepPage(-1)}>
                    ← 上一页
                  </button>
                  <button className="ghost small" onClick={() => stepPage(1)}>
                    下一页 →
                  </button>
                  <button className="ghost small" onClick={onHostClear}>
                    清除指针
                  </button>
                </>
              )}
              {mode === "SELF" && (
                <button className="primary small" onClick={goFollow}>
                  回到跟随（第 {share!.page} 页）
                </button>
              )}
            </div>
          </div>

          <Stage
            imageUrl={imageUrl}
            width={deckMeta?.width || 1200}
            height={deckMeta?.height || 675}
            pointer={share!.pointer}
            pointerVisible={showPointer}
            controllerMode={canControl && mode === "FOLLOW"}
            onMove={onHostMove}
            onLeave={onHostClear}
            label={
              prep.status.phase === "fetching"
                ? `正在补取第 ${prep.status.missing.join("、")} 页…`
                : prep.status.phase === "stale"
                  ? `第 ${targetPage} 页尚未取到，等待资料`
                  : "资料页尚未加载"
            }
            overlay={
              !currentLoaded && targetPage !== null ? (
                <div className="stage-overlay">
                  {prep.status.phase === "cancelled" ? (
                    <>
                      <h4>下载已取消</h4>
                      <p>已取页面仍可查看；未取页需重新开始取页。你仍在会中。</p>
                      <button className="primary small" onClick={() => prep.loadNow(targetPage, mode)}>
                        重新取页
                      </button>
                    </>
                  ) : prep.status.phase === "stale" ? (
                    <>
                      <h4>等待资料</h4>
                      <p>目标页尚未取到，不会把旧页当作当前页呈现。</p>
                      <button className="primary small" onClick={() => prep.loadNow(targetPage, mode)}>
                        重新取页
                      </button>
                    </>
                  ) : (
                    <>
                      <span className="dot-flashing" />
                      <h4>正在准备第 {targetPage} 页</h4>
                      <p>近页窗口 {windowFor(targetPage, Math.max(pageCount, 1)).join("/")} 串行下载中…</p>
                    </>
                  )}
                </div>
              ) : null
            }
          />

          <div className="stage-status-row">
            <div className={`prep-status phase-${prep.status.phase}`}>
              {prep.status.phase === "fetching" && (
                <>
                  <span className="dot-flashing small" />
                  补取 {prep.status.missing.join("、") || "…"} · 已取 {loadedCount} 页
                </>
              )}
              {prep.status.phase === "ready" && currentLoaded && (
                <>窗口 {windowFor(targetPage!, Math.max(pageCount, 1)).join("/")} 已就绪</>
              )}
              {prep.status.phase === "stale" && <>{prep.status.blockedReason || "等待资料"}</>}
              {prep.status.phase === "cancelled" && <>下载已取消 · 你仍在会中</>}
              {prep.status.phase === "error" && <>{prep.status.lastError}</>}
            </div>
            <span className="small">
              {mode === "FOLLOW"
                ? "跟随模式：点击右侧页格可自行浏览，不会影响他人"
                : "自由浏览：只改你自己的画面，共享页不变"}
            </span>
          </div>
        </section>

        <aside className="right-rail">
          <BrowsingPanel
            deck={deckMeta}
            loadedPages={prep.loadedPages()}
            followPage={share!.page}
            mode={mode}
            onOpen={goSelf}
            onFollow={goFollow}
            followsHost={mode === "FOLLOW" && currentLoaded}
          />
          <TransportPanel
            prep={prepParams}
            loaded={loadedCount}
            targetPage={targetPage}
            phase={prep.status.inFlight ? "fetching" : prep.status.phase}
            missing={prep.status.missing}
            paused={paused}
            onTogglePause={() => {
              if (paused) return;
              setPaused(true);
              window.setTimeout(() => setPaused(false), 2000);
            }}
            onCancel={() => prep.cancel()}
          />
        </aside>
      </main>
      )}
    </div>
  );
}
