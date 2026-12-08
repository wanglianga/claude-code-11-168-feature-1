import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../../lib/api";
import type { BoardView, BreakoutRoom, Member, SummaryItem } from "../../types";

function newOpId() {
  const rand = Math.random().toString(36).slice(2, 10);
  return `op-${Date.now().toString(36)}-${rand}`;
}

function WriteStatus({ s }: { s: string }) {
  const label = s === "SUCCEEDED" ? "已成功" : s === "ACCEPTED" ? "已受理·回执在途" : "最终失败";
  return <span className={`bo-write-status ${s.toLowerCase()}`}>{label}</span>;
}

interface Props {
  room: BreakoutRoom;
  me: Member;
  members: Member[];
  notify: (kind: "ok" | "err" | "info", text: string) => void;
  onChanged: () => void;
}

export function RoomBoard({ room, me, members, notify, onChanged }: Props) {
  const [board, setBoard] = useState<BoardView | null>(null);
  const [summary, setSummary] = useState<{ canFinalize: boolean; items: SummaryItem[] } | null>(null);
  const [forbidden, setForbidden] = useState(false);
  const [text, setText] = useState("");
  const [delay, setDelay] = useState(0);
  const [failMode, setFailMode] = useState(false);
  const [lastOp, setLastOp] = useState<{ id: string; roomId: string; content: string } | null>(null);
  const [verifyResult, setVerifyResult] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const timer = useRef<number | null>(null);
  const nameOf = (id: string) => members.find((m) => m.id === id)?.name || "成员";

  const load = useCallback(async () => {
    try {
      const b = await api.board(room.id);
      setBoard(b as BoardView);
      setForbidden(false);
    } catch (e: any) {
      if (e?.status === 403) {
        setForbidden(true);
        setBoard(null);
      }
    }
    try {
      const s = await api.summary(room.id);
      setSummary(s as any);
    } catch {
      setSummary(null);
    }
  }, [room.id]);

  useEffect(() => {
    load();
    timer.current = window.setInterval(load, 2000);
    return () => {
      if (timer.current) window.clearInterval(timer.current);
    };
  }, [load, room.status, room.pendingAccepted]);

  const isMember = room.myMembership === "MEMBER";
  const isLeader = room.leaderId === me.id;
  const canFinalize = !!summary?.canFinalize;
  const sealed = room.status !== "OPEN";

  const submit = async () => {
    const content = text.trim();
    if (!content) return;
    const opId = newOpId();
    setBusy(true);
    try {
      const r = await api.boardPost(
        room.id, opId, content,
        failMode ? { failAfter: Math.max(1, delay || 5) } : { settleAfter: delay },
      );
      setLastOp({ id: opId, roomId: room.id, content });
      setVerifyResult(null);
      setText("");
      notify(r.opStatus === "SUCCEEDED" ? "ok" : "info",
        r.opStatus === "SUCCEEDED" ? "发言已成功上板" : `服务端已受理（操作号 ${opId}），回执在途，可按号核查`);
      onChanged();
      load();
    } catch (e: any) {
      notify("err", e instanceof ApiError ? e.message : e?.message || "发送失败");
    } finally {
      setBusy(false);
    }
  };

  const verify = async () => {
    if (!lastOp) return;
    try {
      const r = await api.boardVerify(lastOp.roomId, lastOp.id);
      setVerifyResult(`操作号 ${lastOp.id} → ${r.opStatus}${r.failReason ? `：${r.failReason}` : ""}`);
      notify("info", "已按稳定操作号核查，重传不会重复写一句");
      load();
    } catch (e: any) {
      setVerifyResult(`核查失败：${e?.message || ""}`);
    }
  };

  const retransmit = async () => {
    if (!lastOp) return;
    try {
      const r = await api.boardPost(room.id, lastOp.id, lastOp.content,
        failMode ? { failAfter: Math.max(1, delay || 5) } : { settleAfter: delay });
      notify(r.duplicated ? "ok" : "info", r.duplicated ? "同一操作号重传：返回原记录，未产生重复一句" : "已提交");
      load();
    } catch (e: any) {
      notify("err", e?.message || "重传失败");
    }
  };

  const cite = async (writeId: string, content: string) => {
    try {
      await api.summaryAdd(room.id, content.slice(0, 200), writeId);
      notify("ok", "已引用到摘要工作区，默认不公开，需负责人定稿");
      load();
    } catch (e: any) {
      notify("err", e?.message || "引用失败");
    }
  };

  const decide = async (itemId: string, publish: boolean) => {
    try {
      await api.summaryDecide(itemId, publish);
      notify("ok", publish ? "已批准向主会公开该摘要" : "已拒绝公开：仅保留本房受限记录");
      load();
    } catch (e: any) {
      notify("err", e?.message || "定稿失败");
    }
  };

  const addPlainSummary = async () => {
    const v = text.trim();
    if (!v) return;
    try {
      await api.summaryAdd(room.id, v);
      setText("");
      notify("ok", "已加入摘要工作区（无引用，默认不公开）");
      load();
    } catch (e: any) {
      notify("err", e?.message || "添加失败");
    }
  };

  return (
    <div className="bo-room-board">
      <div className="bo-board-head">
        <div>
          <strong>{room.name}</strong>
          <span className={`bo-room-badge ${room.status.toLowerCase()}`}>
            {room.status === "OPEN" ? "开放中" : room.status === "REVOKED" ? "已撤销" : "已封存关房"}
          </span>
          {room.pendingAccepted > 0 && (
            <span className="bo-pill bo-warn">未决受理 {room.pendingAccepted}</span>
          )}
        </div>
        <span className="bo-small">负责人：{room.leaderId ? nameOf(room.leaderId) : "未指定"}
          {room.deputyId ? `｜代办：${nameOf(room.deputyId)}` : ""}</span>
      </div>

      {room.myMembership === "PENDING" && (
        <div className="bo-invite-banner">
          <span>主持人邀请你进入「{room.name}」。确认前你仍保留原房归属。</span>
          <div className="row">
            <button className="primary tiny" onClick={() => api.respondInvite(room.id, true).then(() => { onChanged(); notify("ok", "已确认移房"); })}>
              确认进入
            </button>
            <button className="ghost tiny" onClick={() => api.respondInvite(room.id, false).then(() => { onChanged(); })}>
              婉拒
            </button>
          </div>
        </div>
      )}

      {forbidden ? (
        <div className="bo-lock-note">
          讨论板仅对当前成员及主持人可见。你已不在该房，停止取新房内内容；
          本人历史发言可在下方「我的历史发言」按来源房查看。
          {room.status === "REVOKED" && " 该房已被主持人撤销，但已受理事实与后续责任仍保留。"}
        </div>
      ) : (
        <>
          <ul className="bo-writes">
            {!board || board.writes.length === 0 ? (
              <li className="bo-empty">暂无发言。房内文本讨论板仅本房成员与主持人可见。</li>
            ) : (
              board.writes.map((w) => (
                <li key={w.id} className={`bo-write ${w.opStatus.toLowerCase()}`}>
                  <div className="bo-write-meta">
                    <b>{nameOf(w.authorId)}</b>
                    <span className="bo-op-id">{w.clientOpId}</span>
                    <WriteStatus s={w.opStatus} />
                  </div>
                  <div className="bo-write-content">{w.content}</div>
                  {w.failReason && <div className="bo-fail-reason">失败原因：{w.failReason}</div>}
                  {canFinalize && !sealed && (
                    <div className="bo-write-actions">
                      <button className="ghost tiny" onClick={() => cite(w.id, w.content)}>引用到摘要</button>
                    </div>
                  )}
                </li>
              ))
            )}
          </ul>

          {isMember && !sealed && (
            <div className="bo-composer">
              <textarea
                value={text}
                onChange={(e) => setText(e.target.value)}
                maxLength={2000}
                placeholder="写一条房内讨论（自带稳定操作号，关房后已受理的不会丢）"
                rows={2}
              />
              <div className="bo-composer-controls">
                <label className="bo-small">
                  模拟回执延迟
                  <input type="number" min={0} max={120} value={delay}
                    onChange={(e) => setDelay(Number(e.target.value) || 0)} /> 秒
                </label>
                <label className="bo-small bo-check">
                  <input type="checkbox" checked={failMode} onChange={(e) => setFailMode(e.target.checked)} />
                  模拟最终失败（保留原因）
                </label>
                <div className="row">
                  <button className="primary tiny" disabled={busy || !text.trim()} onClick={submit}>
                    提交（自动生成操作号）
                  </button>
                  {isLeader && (
                    <button className="ghost tiny" disabled={!text.trim()} onClick={addPlainSummary}>
                      加入摘要
                    </button>
                  )}
                </div>
              </div>
              {lastOp && (
                <div className="bo-retransmit">
                  <span className="bo-small">最近操作号：{lastOp.id}</span>
                  <div className="row">
                    <button className="ghost tiny" onClick={verify}>按号核查回执</button>
                    <button className="ghost tiny" onClick={retransmit}>同号重传（验证不重复）</button>
                  </div>
                  {verifyResult && <div className="bo-verify-result">{verifyResult}</div>}
                </div>
              )}
            </div>
          )}
          {sealed && <div className="bo-lock-note">讨论房已封存：拒绝一切新写入；在途受理仍按原操作号核查。</div>}
        </>
      )}

      {/* leader summary workspace */}
      {summary && !forbidden && (
        <div className="bo-summary-work">
          <div className="bo-section-title">
            <h4>组负责人摘要定稿</h4>
            {canFinalize ? (
              <span className="bo-pill bo-ok">你可定稿（权限来自主持人指定）</span>
            ) : (
              <span className="bo-small">仅主持人指定的负责人/掉线代办可定稿，成员不能夺权</span>
            )}
          </div>
          {summary.items.length === 0 ? (
            <p className="bo-empty">暂无摘要条。负责人可把房内发言「引用到摘要」，原私聊默认不公开。</p>
          ) : (
            <ul className="bo-summary-items">
              {summary.items.map((it) => (
                <li key={it.id} className={it.publish ? "publish-yes" : "publish-no"}>
                  <div className="bo-item-text">{it.text}</div>
                  <div className="bo-item-cite">
                    {it.citation ? `引用 ${it.citation.clientOpId} · ${it.citation.opStatus}` : "无引用"}
                    {it.citation?.opStatus === "ACCEPTED" && <span className="bo-pill bo-warn">在途：初稿不含，成功后补</span>}
                    {it.citation?.opStatus === "FAILED" && <span className="bo-pill bo-err">失败：永不公开</span>}
                  </div>
                  {canFinalize && !sealed && (
                    <div className="row">
                      <button className="primary tiny" onClick={() => decide(it.id, true)}>批准公开</button>
                      <button className="danger tiny" onClick={() => decide(it.id, false)}>拒绝公开</button>
                    </div>
                  )}
                  {it.decidedAt && (
                    <span className={`bo-pill ${it.publish ? "bo-ok" : "bo-err"}`}>
                      {it.publish ? "已获准向主会交" : "不公开·仅本房受限记录"}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {isMember && !sealed && (
        <button className="ghost small bo-leave" onClick={() => api.leaveRoom(room.id).then(() => { onChanged(); notify("info", "已离开讨论房回到主会"); })}>
          主动离房回主会
        </button>
      )}
    </div>
  );
}
