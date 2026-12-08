import { useState } from "react";
import { api, ApiError } from "../../lib/api";
import type { BreakoutRoom, BreakoutState, Member } from "../../types";

interface Props {
  breakout: BreakoutState;
  members: Member[];
  me: Member;
  isHost: boolean;
  selectedRoomId: string | null;
  onSelect: (roomId: string) => void;
  notify: (kind: "ok" | "err" | "info", text: string) => void;
  onChanged: () => void;
}

function RoomCard({
  room, members, isHost, selected, onSelect, notify, onChanged,
}: {
  room: BreakoutRoom; members: Member[]; isHost: boolean; selected: boolean;
  onSelect: () => void; notify: Props["notify"]; onChanged: () => void;
}) {
  const [picked, setPicked] = useState<string[]>([]);
  const [leaderPick, setLeaderPick] = useState("");
  const nameOf = (id: string | null) => members.find((m) => m.id === id)?.name || "—";
  const admitted = members.filter((m) => m.role === "PARTICIPANT" && m.status === "ADMITTED");
  const sealable = room.status === "OPEN";

  const togglePick = (id: string) =>
    setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));

  const guard = (fn: () => Promise<any>, ok: string) => async () => {
    try {
      await fn();
      notify("ok", ok);
      onChanged();
    } catch (e: any) {
      notify("err", e instanceof ApiError ? e.message : e?.message || "操作失败");
    }
  };

  return (
    <div className={`bo-room-card ${selected ? "selected" : ""} status-${room.status.toLowerCase()}`}>
      <button className="bo-room-card-head" onClick={onSelect}>
        <strong>{room.name}</strong>
        <span className={`bo-room-badge ${room.status.toLowerCase()}`}>
          {room.status === "OPEN" ? "开放" : room.status === "REVOKED" ? "已撤销" : room.status === "SEALED" ? "封存中" : "已关房"}
        </span>
      </button>
      <div className="bo-room-meta">
        <span>负责人 {nameOf(room.leaderId)}</span>
        {room.deputyId && <span>代办 {nameOf(room.deputyId)}</span>}
        <span>在房 {room.memberCount}</span>
        {room.pendingCount > 0 && <span className="bo-pill bo-warn">待确认 {room.pendingCount}</span>}
        {room.pendingAccepted > 0 && <span className="bo-pill bo-warn">未决受理 {room.pendingAccepted}</span>}
      </div>
      <ul className="bo-room-members">
        {room.members.map((rm) => (
          <li key={rm.userId} className={`ms-${rm.status.toLowerCase()}`}>
            {rm.name}
            <span className="bo-small">
              {rm.status === "MEMBER" ? "在房" : rm.status === "PENDING" ? "待确认（保留原房）" : "已离房"}
            </span>
          </li>
        ))}
      </ul>

      {isHost && (
        <div className="bo-host-controls">
          {sealable && (
            <>
              <div className="bo-pick-row">
                {admitted.map((m) => (
                  <label key={m.id} className="bo-pick">
                    <input type="checkbox" checked={picked.includes(m.id)} onChange={() => togglePick(m.id)} />
                    {m.name}
                  </label>
                ))}
              </div>
              <div className="row">
                <button className="ghost tiny" disabled={picked.length === 0}
                  onClick={guard(() => api.inviteMembers(room.id, picked), "已发出邀请：成员确认前仍保留原房归属")}>
                  邀请选中（{picked.length}）
                </button>
              </div>
              <div className="bo-designate">
                <select value={leaderPick} onChange={(e) => setLeaderPick(e.target.value)}>
                  <option value="">选择在房成员…</option>
                  {room.members.filter((rm) => rm.status === "MEMBER").map((rm) => (
                    <option key={rm.userId} value={rm.userId}>{rm.name}</option>
                  ))}
                </select>
                <button className="ghost tiny" disabled={!leaderPick}
                  onClick={guard(() => api.designate(room.id, leaderPick, "LEADER"), "已指定组负责人（权限来源：主持人）")}>
                  设负责人
                </button>
                <button className="ghost tiny" disabled={!leaderPick}
                  onClick={guard(() => api.designate(room.id, leaderPick, "DEPUTY"), "已指定代办（仅负责人掉线时代行）")}>
                  设代办
                </button>
              </div>
            </>
          )}
          <div className="row">
            {sealable && (
              <button className="primary tiny"
                onClick={guard(() => api.sealRoom(room.id), "已封存该房并出初稿，成员即刻回主会；在途受理继续核查")}>
                结束此房（先回）
              </button>
            )}
            {room.status !== "REVOKED" && (
              <button className="danger tiny"
                onClick={guard(() => api.revokeRoom(room.id), "已撤销讨论房：成员回主会，已受理事实与材料保留")}>
                撤销房
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

export function BreakoutPanel({ breakout, members, me, isHost, selectedRoomId, onSelect, notify, onChanged }: Props) {
  const [name, setName] = useState("");
  const [leaderId, setLeaderId] = useState("");
  const admitted = members.filter((m) => m.role === "PARTICIPANT" && m.status === "ADMITTED");

  const create = async () => {
    try {
      const r = await api.createRoom(name.trim(), leaderId || null);
      notify("ok", `已建房「${r.name}」${leaderId ? "并指定负责人" : ""}`);
      setName("");
      setLeaderId("");
      // Stay on the management tab: hosts typically create several rooms first.
      onChanged();
    } catch (e: any) {
      notify("err", e instanceof ApiError ? e.message : e?.message || "建房失败");
    }
  };

  const endAll = async () => {
    try {
      await api.endAllRooms();
      notify("ok", "分组结束：各房封存出初稿，全体即刻回主会；迟到受理成功后另交差异补充稿");
      onChanged();
    } catch (e: any) {
      notify("err", e?.message || "结束分组失败");
    }
  };

  return (
    <section className="panel breakout-panel">
      <div className="panel-title">
        <h3>分组讨论</h3>
        <span className="count">{breakout.rooms.length} 个讨论房 · 模式 {breakout.returnMode}</span>
      </div>

      {breakout.myRoomId && (
        <div className="bo-myroom">你当前在讨论房内，任意时刻仅属于一个房或主会。</div>
      )}

      {isHost && (
        <div className="bo-create">
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="讨论房名称（可留空自动编号）" />
          <select value={leaderId} onChange={(e) => setLeaderId(e.target.value)}>
            <option value="">负责人稍后指定…</option>
            {admitted.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
          </select>
          <button className="primary tiny" onClick={create}>建房</button>
          {breakout.rooms.some((r) => r.status === "OPEN") && (
            <button className="danger tiny" onClick={endAll}>结束分组（全部先回）</button>
          )}
        </div>
      )}

      <div className="bo-room-list">
        {breakout.rooms.length === 0 && <p className="bo-empty">尚无讨论房。</p>}
        {breakout.rooms.map((room) => (
          <RoomCard key={room.id} room={room} members={members} isHost={isHost}
            selected={selectedRoomId === room.id} onSelect={() => onSelect(room.id)}
            notify={notify} onChanged={onChanged} />
        ))}
      </div>
    </section>
  );
}
