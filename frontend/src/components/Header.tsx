import type { MeetingInfo, Member, ShareState } from "../types";
import { fmtClock } from "../lib/format";

export function Header({
  meeting,
  me,
  share,
  controllerName,
  connection,
  onEnd,
  onLeave,
}: {
  meeting: MeetingInfo;
  me: Member | undefined;
  share: ShareState;
  controllerName: string;
  connection: string;
  onEnd: () => void;
  onLeave: () => void;
}) {
  return (
    <header className="app-header">
      <div className="header-left">
        <span className="logo">随会</span>
        <div className="meeting-meta">
          <strong>{meeting.title}</strong>
          <span className="sub">
            邀请码 <b>{meeting.inviteCode}</b> · 服务端 {meeting.ip} · 第 {share.page} 页
          </span>
        </div>
      </div>
      <div className="header-right">
        <span className={`conn ${connection}`}>
          <span className="dot" />
          {connection === "live" ? "实时同步" : connection === "reconnecting" ? "重连中" : connection}
        </span>
        <span className="control-pill">
          控制：<b>{controllerName}</b>
        </span>
        <span className="me-pill">
          {me?.name}
          <span className="role">{me?.role === "HOST" ? "主持人" : "参会者"}</span>
        </span>
        {me?.role === "HOST" ? (
          <button className="danger small" onClick={onEnd}>
            结束会议
          </button>
        ) : (
          <button className="ghost small" onClick={onLeave}>
            离开
          </button>
        )}
      </div>
    </header>
  );
}
