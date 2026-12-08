import type { MainHall, MainHallRoom, Deliverable, MyHistoryLine } from "../../types";

function StatusPill({ text, kind }: { text: string; kind: "ok" | "warn" | "err" | "mute" }) {
  return <span className={`bo-pill bo-${kind}`}>{text}</span>;
}

function DeliverableCard({ d, isHost }: { d: Deliverable; isHost: boolean }) {
  const isSupp = d.kind === "SUPPLEMENT";
  return (
    <div className={`bo-deliverable ${isSupp ? "supp" : "draft"}`}>
      <div className="bo-deliv-head">
        <strong>{isSupp ? `补充稿 #${d.seq}` : `初稿 #${d.seq}`}</strong>
        {isSupp ? (
          <StatusPill text={`差异新增 ${d.diffWriteIds.length} 条引用`} kind="warn" />
        ) : (
          <StatusPill text="封存冻结稿" kind="mute" />
        )}
      </div>
      <p className="bo-deliv-note">{d.note}</p>
      <ul className="bo-deliv-items">
        {d.items.length === 0 && <li className="bo-empty">本稿没有可公开的获准摘要（在途/失败引用不在内）</li>}
        {d.items.map((it) => (
          <li key={it.id} className={isSupp && d.diffAdded.includes(it.id) ? "is-diff" : ""}>
            <div className="bo-item-text">{it.text}</div>
            {it.citation && (
              <div className="bo-item-cite">
                引用 {it.citation.clientOpId}
                {isSupp && d.diffWriteIds.includes(it.writeId || "") && (
                  <StatusPill text="本稿新增" kind="warn" />
                )}
                {it.citation.opStatus === "FAILED" && (
                  <StatusPill text={isHost ? `引用条失败：${it.citation.failReason ?? ""}` : "引用条失败"} kind="err" />
                )}
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

function RoomResult({ room, isHost }: { room: MainHallRoom; isHost: boolean }) {
  const sealed = room.roomStatus !== "OPEN";
  return (
    <div className="bo-room-result">
      <div className="bo-room-result-head">
        <strong>{room.roomName}</strong>
        <span className="bo-room-state">{room.roomStatus === "OPEN" ? "讨论中" : room.roomStatus === "REVOKED" ? "已撤销" : "已关房"}</span>
        {room.pendingAccepted > 0 && (
          <StatusPill text={`未决受理 ${room.pendingAccepted} 条（核查中，未标记完成）`} kind="warn" />
        )}
        {room.pendingAccepted === 0 && sealed && room.deliverables.length > 0 && (
          <StatusPill text="受理已结清" kind="ok" />
        )}
      </div>

      {room.failures.length > 0 && (
        <div className="bo-failures">
          <StatusPill text={`最终失败 ${room.failedCount} 条（保留原因，不造补充内容）`} kind="err" />
          <ul>
            {room.failures.map((f) => (
              <li key={f.clientOpId}>
                操作号 {f.clientOpId}
                {f.cited && <StatusPill text="曾被负责人引用，未公开" kind="err" />}
                {isHost && f.reason ? <span className="bo-fail-reason">：{f.reason}</span> : (
                  <span className="bo-small">：失败原因仅主持人可见</span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      {room.deliverables.length === 0 ? (
        <p className="bo-empty">尚无交回成果（关房封存后才生成初稿）。</p>
      ) : (
        <div className="bo-deliv-list">
          {room.deliverables.map((d) => (
            <DeliverableCard key={d.id} d={d} isHost={isHost} />
          ))}
        </div>
      )}
    </div>
  );
}

export function MainHallResults({ hall, isHost }: { hall: MainHall; isHost: boolean }) {
  return (
    <div className="bo-main-hall">
      <div className="bo-section-title">
        <h4>主会成果查看</h4>
        <span className="bo-small">返回模式：{hall.returnMode === "EARLY_RETURN" ? "先回（封存即返主会，迟到成功另交差异补充稿）" : hall.returnMode}</span>
      </div>
      {hall.rooms.length === 0 ? (
        <p className="bo-empty">还没有讨论房。主持人建房后，获准交回的摘要会出现在这里，原私聊默认不公开。</p>
      ) : (
        hall.rooms.map((r) => <RoomResult key={r.roomId} room={r} isHost={isHost} />)
      )}
    </div>
  );
}

export function MyHistory({ history }: { history: MyHistoryLine[] }) {
  if (history.length === 0) return null;
  return (
    <div className="bo-history">
      <div className="bo-section-title">
        <h4>我的历史发言（带来源房）</h4>
        <span className="bo-small">离房后仍可查本人发言；看不到原房别人的材料</span>
      </div>
      <ul>
        {history.map((h) => (
          <li key={h.id}>
            <span className="bo-hist-room">{h.roomName}</span>
            <span className="bo-hist-op">{h.clientOpId}</span>
            <span className={`bo-write-status ${h.opStatus.toLowerCase()}`}>{h.opStatus}</span>
            <span className="bo-hist-text">{h.content}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
